"""
Node 运行时与平台 Node 服务的安装/缓存管理。

与单包时代的区别：所有路径都按 :class:`ServiceSpec` 参数化，
android / web 各自传入自己的 service 源目录与缓存命名空间，
从而在 ``~/.midscene/<name>/node_service/`` 下并存多套 node_modules。
"""

from __future__ import annotations

import hashlib
import logging
import os
import platform
import shutil
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

from ..exceptions import MidsceneSetupError
from . import node_bootstrap

logger = logging.getLogger("midscene.runtime")

# ─── 共享路径常量 ──────────────────────────────────────────────────────────────

CACHE_DIR = node_bootstrap.CACHE_DIR
NODE_RUNTIME_BIN = node_bootstrap.NODE_RUNTIME_BIN
NODE_RUNTIME_NPM = node_bootstrap.NODE_RUNTIME_NPM

NPM_INSTALL_TIMEOUT = 300  # 秒

# 随 wheel 分发的 Node 服务源码（package.json 变更需重新 npm install）
SERVICE_SOURCE_FILES = ("package.json", "service.js")


@dataclass(frozen=True)
class ServiceSpec:
    """描述某个平台包的 Node 服务：源目录 + 缓存命名空间 + 版本来源。

    Attributes:
        name: 缓存命名空间，如 ``"android"`` / ``"web"``。决定缓存目录
            ``~/.midscene/<name>/node_service/``。
        dist_name: PyPI 发行包名（用于读取版本号做缓存失效判定）。
        source_dir: 包内 ``_node_driver/<platform>`` 目录（bundled package.json + service.js）。
        label: 人类可读标签，仅用于日志/横幅，如 ``"@midscene/android"``。
    """

    name: str
    dist_name: str
    source_dir: Path
    label: str = ""

    @property
    def cache_dir(self) -> Path:
        return CACHE_DIR / self.name / "node_service"

    @property
    def npm_done_flag(self) -> Path:
        return self.cache_dir / ".npm_install_done"

    @property
    def version_file(self) -> Path:
        return self.cache_dir / ".package_version"

    @property
    def package_json_hash_file(self) -> Path:
        return self.cache_dir / ".package_json.sha256"


# ─── 平台检测 ──────────────────────────────────────────────────────────────────

def get_node_bin() -> Path:
    """返回 Node 可执行文件路径（首次使用自动下载到 ~/.midscene/node_runtime/）。"""
    path = node_bootstrap.ensure_node_runtime()

    if platform.system().lower() != "windows":
        if not os.access(path, os.X_OK):
            try:
                path.chmod(0o755)
                logger.debug("Added executable permission to %s", path)
            except OSError as e:
                logger.warning("Failed to add executable permission to %s: %s", path, e)

    return path


def get_npm_cli() -> Path:
    """返回 npm-cli.js 路径（首次使用自动下载）。"""
    node_bootstrap.ensure_node_runtime()
    npm_cli = node_bootstrap.get_cached_npm_cli()
    if not npm_cli.is_file():
        raise MidsceneSetupError(
            f"Bundled npm-cli.js not found: {npm_cli}\n"
            "First use requires network access to nodejs.org."
        )
    return npm_cli


# ─── 环境变量构造 ──────────────────────────────────────────────────────────────

def make_node_env(node_bin: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    """
    构造子进程环境变量，确保所有层级都使用内置 Node，不依赖系统 node。

    关键：把内置 Node bin 目录置顶 PATH。
    npm install 期间 npm 自己会 fork 子进程并调用 "node"，
    置顶 PATH 后这些 fork 出的子进程也会优先找到内置 Node，
    而不是系统 PATH 里的任何其他 node。
    """
    node_dir = str(node_bin.parent)
    old_path = os.environ.get("PATH", "")
    sep = ";" if platform.system().lower() == "windows" else ":"
    new_path = node_dir + sep + old_path

    env: dict[str, str] = {**os.environ, "PATH": new_path}
    if extra:
        env.update(extra)
    return env


def ensure_node_shim(node_bin: Path) -> None:
    """
    在内置 Node bin 目录创建裸名称的 shim，
    使 npm 内部 fork 调用 "node"（无后缀/无平台名）时能正确找到内置二进制。

    Windows：node.cmd + node.exe（cmd.exe 生命周期脚本优先找 node.exe）
    Linux/macOS：node 符号链接
    """
    system = platform.system().lower()
    bin_dir = node_bin.parent

    if system == "windows":
        shim = bin_dir / "node.cmd"
        expected_shim = f'@echo off\n"{node_bin.resolve()}" %*\n'
        if not shim.exists() or shim.read_text(encoding="utf-8") != expected_shim:
            shim.write_text(expected_shim, encoding="utf-8")
            logger.debug("Created/updated node.cmd shim: %s", shim)

        node_exe = bin_dir / "node.exe"
        if not node_exe.exists() or node_exe.stat().st_size != node_bin.stat().st_size:
            shutil.copy2(node_bin, node_exe)
            logger.debug("Created/updated node.exe copy: %s", node_exe)
    else:
        symlink = bin_dir / "node"
        if symlink.is_symlink():
            if symlink.resolve() != node_bin.resolve():
                symlink.unlink()
                symlink.symlink_to(node_bin.name)
                logger.debug("Updated node symlink: %s → %s", symlink, node_bin.name)
        elif not symlink.exists():
            symlink.symlink_to(node_bin.name)
            logger.debug("Created node symlink: %s → %s", symlink, node_bin.name)


# ─── npm install ───────────────────────────────────────────────────────────────

def get_current_version(dist_name: str) -> str:
    """返回指定发行包当前已安装的版本号。"""
    try:
        from importlib.metadata import version
        return version(dist_name)
    except Exception:
        return "unknown"


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _bundled_package_json_hash(spec: ServiceSpec) -> str:
    return _sha256_file(spec.source_dir / "package.json")


def is_bundled_source_newer_than_cache(spec: ServiceSpec) -> bool:
    """检查 _node_driver/<platform> 中的 package.json / service.js 是否与缓存不一致。"""
    for name in SERVICE_SOURCE_FILES:
        src = spec.source_dir / name
        dst = spec.cache_dir / name
        if not src.is_file():
            raise MidsceneSetupError(
                f"Missing Node service source: {src}\n"
                f"Reinstall {spec.dist_name} from PyPI."
            )
        if not dst.is_file():
            return True
        if src.read_bytes() != dst.read_bytes():
            return True
    return False


def _package_json_changed_since_install(spec: ServiceSpec) -> bool:
    """package.json 相对上次 npm install 是否有变化。"""
    current = _bundled_package_json_hash(spec)
    if not spec.package_json_hash_file.exists():
        return True
    return spec.package_json_hash_file.read_text(encoding="utf-8").strip() != current


def is_cache_stale(spec: ServiceSpec) -> bool:
    """
    检查缓存是否需要刷新。

    当以下任一条件成立时认为缓存已过期：
    - npm 安装 flag 不存在（从未安装）
    - 版本文件不存在（旧版缓存，无版本记录）
    - 版本文件中记录的版本与当前包版本不一致（pip upgrade 后）
    - 内置 package.json 相对上次 install 有变化
    """
    if not spec.npm_done_flag.exists():
        return True
    if not spec.version_file.exists():
        return True
    if _package_json_changed_since_install(spec):
        return True
    try:
        cached_ver = spec.version_file.read_text(encoding="utf-8").strip()
        return cached_ver != get_current_version(spec.dist_name)
    except OSError:
        return True


def sync_node_service_sources(spec: ServiceSpec) -> None:
    """将 _node_driver/<platform> 源码同步到缓存目录（不触发 npm install）。"""
    spec.cache_dir.mkdir(parents=True, exist_ok=True)
    for name in SERVICE_SOURCE_FILES:
        src = spec.source_dir / name
        dst = spec.cache_dir / name
        try:
            shutil.copy2(src, dst)
        except PermissionError:
            # Windows 上如果旧文件是只读/被占用，先尝试移除后再写入。
            dst.unlink(missing_ok=True)
            shutil.copy2(src, dst)
        logger.debug("Synced %s → %s", src.name, dst)


def sync_node_service_sources_if_needed(spec: ServiceSpec) -> bool:
    """
    若 bundled 源码比缓存新或内容不同，则同步。

    Returns:
        True 表示发生了同步。
    """
    if not is_bundled_source_newer_than_cache(spec):
        return False
    sync_node_service_sources(spec)
    return True


def invalidate_cache(spec: ServiceSpec) -> None:
    """
    清除缓存中的 Node 服务文件（保留 node_modules 以加速重装）。

    删除：service.js、package.json、done flag、version file、package.json hash。
    保留：node_modules/（npm install 速度快很多）。
    """
    for name in (
        "service.js",
        "package.json",
        spec.npm_done_flag.name,
        spec.version_file.name,
        spec.package_json_hash_file.name,
    ):
        target = spec.cache_dir / name
        try:
            target.unlink(missing_ok=True)
            logger.debug("Cache invalidated: removed %s", name)
        except OSError as e:
            logger.warning("Failed to remove cache file %s: %s", name, e)


def ensure_node_service(spec: ServiceSpec, node_bin: Path) -> None:
    """
    确保某平台的 Node 服务依赖已安装到缓存目录，并与当前包版本一致。

    - 每次运行先检查 bundled package.json / service.js 是否最新并同步
    - 首次运行：执行完整的 npm install
    - pip upgrade 或 package.json 变更后：重新 npm install
    - 无变化：跳过 install
    """
    ensure_node_shim(node_bin)
    sync_node_service_sources_if_needed(spec)

    if not is_cache_stale(spec):
        logger.debug(
            "Node service cache is up-to-date (v%s), skipping install. cache=%s",
            get_current_version(spec.dist_name),
            spec.cache_dir,
        )
        return

    current_version = get_current_version(spec.dist_name)
    invalidate_cache(spec)
    sync_node_service_sources(spec)

    print_banner(
        f"Setting up {spec.label or spec.dist_name} Node service",
        f"Package version : {current_version}",
        f"Target          : {spec.cache_dir}",
        f"Node            : {node_bin}",
        "This may take a few minutes (requires npm registry access).",
    )

    npm_cli = get_npm_cli()
    cmd = [str(node_bin), str(npm_cli), "install", "--omit=dev"]
    env = make_node_env(node_bin)

    logger.debug("npm install: %s", " ".join(cmd))

    run_subprocess(
        cmd,
        cwd=spec.cache_dir,
        timeout=NPM_INSTALL_TIMEOUT,
        error_prefix="npm install failed",
        env=env,
    )

    spec.npm_done_flag.touch()
    spec.version_file.write_text(current_version, encoding="utf-8")
    spec.package_json_hash_file.write_text(_bundled_package_json_hash(spec), encoding="utf-8")
    print(f"[midscene] npm install completed for {spec.name} (v{current_version}).", flush=True)


def run_subprocess(
        cmd: list[str],
        cwd: Path,
        timeout: int,
        error_prefix: str,
        env: dict[str, str] | None = None,
) -> None:
    """执行子进程，实时回显输出，超时/失败时抛异常。"""
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        env=env,  # None 表示继承当前进程环境（内部调用不传 env 时）
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    assert proc.stdout is not None
    lines: list[str] = []

    def _reader():
        for raw in proc.stdout:
            line = raw.rstrip()
            lines.append(line)
            logger.debug("[subprocess] %s", line)
            print(line, flush=True)

    t = threading.Thread(target=_reader, daemon=True)
    t.start()

    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        proc.kill()
        raise MidsceneSetupError(
            f"{error_prefix}: timed out after {timeout}s"
        ) from exc

    t.join(timeout=5)

    if proc.returncode != 0:
        tail = "\n".join(lines[-30:])
        raise MidsceneSetupError(f"{error_prefix} (exit={proc.returncode}):\n{tail}")


def print_banner(*lines: str) -> None:
    sep = "=" * 60
    print(f"\n{sep}", flush=True)
    for line in lines:
        print(f"[midscene] {line}", flush=True)
    print(f"{sep}\n", flush=True)
