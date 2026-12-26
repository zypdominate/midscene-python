"""
Node 运行时与平台 Node 服务的安装 / 缓存管理。

三件事，按顺序：

1. 首次使用时从 nodejs.org 下载 Node 二进制与 npm，缓存到 ``<工程根>/midscene/node_runtime/``
   （android / web 共享这一份）。
2. 把包内 ``node_services/`` 的源码（各平台 ``package.json`` + ``service.js``，以及两端共用的
   ``common.js``）同步到 ``<工程根>/midscene/<platform>/node_service/``。
3. 缓存过期时在该目录执行 ``npm install``。
4. Web 平台按需把浏览器安装到 ``<工程根>/midscene/browsers/``（见 :func:`ensure_browser_installed`）。

PyPI 包不携带 Node/npm 大文件；pip install 后由 :func:`ensure_node_service` 懒触发。

所有 Node 相关子进程（npm install、Node 微服务本身）都必须使用内置的 Node 二进制，
不依赖系统 PATH 中的 node。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import platform
import shutil
import stat
import subprocess
import tarfile
import tempfile
import threading
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

from .exceptions import MidsceneSetupError

logger = logging.getLogger("midscene.runtime")

# ─── 路径常量 ────────────────────────────────────────────────────────────────

DEFAULT_NODE_VERSION = "22.12.0"

def _project_root() -> Path:
    """向上查找 ``pyproject.toml`` 定位工程根目录，找不到则退回当前工作目录。

    """
    cwd = Path.cwd()
    for candidate in (cwd, *cwd.parents):
        if (candidate / "pyproject.toml").is_file():
            return candidate
    return cwd


#: 缓存根目录：android / web 共享 node_runtime，各平台 node_service 分目录存放
CACHE_DIR = _project_root() / "midscene"
NODE_RUNTIME_CACHE = CACHE_DIR / "node_runtime"
NODE_RUNTIME_BIN = NODE_RUNTIME_CACHE / "bin"
NODE_RUNTIME_NPM = NODE_RUNTIME_CACHE / "npm"
NODE_VERSION_FILE = NODE_RUNTIME_CACHE / ".node_version"

NPM_INSTALL_TIMEOUT = 300  # 秒

#: 浏览器安装超时（Chromium 约 150–200 MB）
BROWSER_INSTALL_TIMEOUT = 900  # 秒

#: 覆盖浏览器安装根目录的环境变量（默认 ``<工程根>/midscene/browsers``）
BROWSERS_DIR_ENV = "MIDSCENE_BROWSERS_DIR"

#: 覆盖运行产物根目录的环境变量（默认 ``<工程根>/midscene/run``，决定 log/ 与 report/ 落位）
RUN_DIR_ENV = "MIDSCENE_RUN_DIR"


def run_dir() -> Path:
    """运行产物根目录：``MIDSCENE_RUN_DIR`` 或 ``<工程根>/midscene/run``。

    Node 服务（注入环境变量）、报告索引与用量统计共用这一份解析，避免各写各的。
    """
    override = os.environ.get(RUN_DIR_ENV)
    return Path(override) if override else CACHE_DIR / "run"

#: 随 wheel 分发的 Node 服务源码（package.json 变更需重新 npm install）
SERVICE_SOURCE_FILES = ("package.json", "service.js")

#: android / web 两个服务共用的源码：位于 ``node_services/`` 根目录，同步到各平台缓存目录
SHARED_SERVICE_SOURCE = "common.js"

#: Node 官方压缩包模板：``slug`` 平台段、``ext`` 压缩格式、``node`` / ``npm`` 包内相对路径。
#: 其余字段（url / archive / bin_in_archive / npm_prefix）由 :func:`platform_paths` 按版本派生。
PLATFORMS: dict[str, dict[str, str]] = {
    "linux-x64": {"slug": "linux-x64", "ext": "tar.gz", "node": "bin/node", "npm": "lib/node_modules/npm/",
                  "output": "node-linux-x64"},
    "linux-arm64": {"slug": "linux-arm64", "ext": "tar.gz", "node": "bin/node", "npm": "lib/node_modules/npm/",
                    "output": "node-linux-arm64"},
    "darwin-x64": {"slug": "darwin-x64", "ext": "tar.gz", "node": "bin/node", "npm": "lib/node_modules/npm/",
                   "output": "node-darwin-x64"},
    "darwin-arm64": {"slug": "darwin-arm64", "ext": "tar.gz", "node": "bin/node", "npm": "lib/node_modules/npm/",
                     "output": "node-darwin-arm64"},
    "win32-x64": {"slug": "win-x64", "ext": "zip", "node": "node.exe", "npm": "node_modules/npm/",
                  "output": "node-win32-x64.exe"},
}


def platform_paths(platform_key: str, version: str) -> dict[str, str]:
    """返回该平台指定版本的 ``{url, archive, bin_in_archive, npm_prefix}``。"""
    entry = PLATFORMS[platform_key]
    root = f"node-v{version}-{entry['slug']}"
    archive = f"{root}.{entry['ext']}"
    return {
        "url": f"https://nodejs.org/dist/v{version}/{archive}",
        "archive": archive,
        "bin_in_archive": f"{root}/{entry['node']}",
        "npm_prefix": f"{root}/{entry['npm']}",
    }


@dataclass(frozen=True)
class ServiceSpec:
    """描述某个平台的 Node 服务：源目录 + 缓存命名空间。

    Attributes:
        name: 缓存命名空间，如 ``"android"`` / ``"web"``。决定缓存目录
            ``<工程根>/midscene/<name>/node_service/``。
        source_dir: 包内 ``node_services/<platform>`` 目录（bundled package.json + service.js）。
        label: 人类可读标签，仅用于日志/横幅，如 ``"@midscene/android"``。
    """

    name: str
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


# ─── 平台检测与路径 ──────────────────────────────────────────────────────────


def detect_current_platform() -> str:
    system = platform.system().lower()
    machine = platform.machine().lower()
    if system == "windows":
        return "win32-x64"
    if system == "darwin":
        return "darwin-arm64" if machine in ("arm64", "aarch64") else "darwin-x64"
    return "linux-arm64" if machine in ("arm64", "aarch64") else "linux-x64"


def get_node_version() -> str:
    return os.environ.get("MIDSCENE_NODE_VERSION", DEFAULT_NODE_VERSION)


def node_binary_path(bin_dir: Path, platform_key: str | None = None) -> Path:
    key = platform_key or detect_current_platform()
    return bin_dir / PLATFORMS[key]["output"]


def npm_cli_path(npm_dir: Path) -> Path:
    return npm_dir / "bin" / "npm-cli.js"


def get_cached_npm_cli() -> Path:
    """返回缓存中的 npm-cli.js 路径（不触发下载）。"""
    return npm_cli_path(NODE_RUNTIME_NPM)


def is_node_runtime_ready(*, version: str | None = None, platform_key: str | None = None) -> bool:
    version = version or get_node_version()
    platform_key = platform_key or detect_current_platform()
    node_bin = node_binary_path(NODE_RUNTIME_BIN, platform_key)
    npm_cli = npm_cli_path(NODE_RUNTIME_NPM)
    if not node_bin.is_file() or not npm_cli.is_file():
        return False
    if not NODE_VERSION_FILE.is_file():
        return False
    return NODE_VERSION_FILE.read_text(encoding="utf-8").strip() == version


# ─── Node / npm 下载与解压 ────────────────────────────────────────────────────


def print_banner(*lines: str) -> None:
    sep = "=" * 60
    print(f"\n{sep}", flush=True)
    for line in lines:
        print(f"[midscene] {line}", flush=True)
    print(f"{sep}\n", flush=True)


def download_file(url: str, dest: Path, desc: str) -> None:
    print(f"  Downloading {desc}...", flush=True)
    print(f"  URL: {url}", flush=True)
    dest.parent.mkdir(parents=True, exist_ok=True)

    with requests.get(url, stream=True, timeout=120) as resp:
        resp.raise_for_status()
        total_size = int(resp.headers.get("content-length", 0))
        downloaded = 0
        with open(dest, "wb") as f:
            for chunk in resp.iter_content(chunk_size=8192):
                if chunk:
                    f.write(chunk)
                    downloaded += len(chunk)
                    if total_size > 0:
                        pct = downloaded / total_size * 100
                        print(f"\r  Progress: {pct:.1f}%", end="", flush=True)
    print(flush=True)


def chmod_executable(path: Path) -> None:
    if not str(path).endswith(".exe"):
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def extract_node_binary(
        archive_path: Path,
        bin_path_in_archive: str,
        output_path: Path,
) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if str(archive_path).endswith(".tar.gz"):
        with tarfile.open(archive_path, "r:gz") as tar:
            member = tar.getmember(bin_path_in_archive)
            src = tar.extractfile(member)
            assert src is not None
            output_path.write_bytes(src.read())
    else:
        with zipfile.ZipFile(archive_path) as zf:
            output_path.write_bytes(zf.read(bin_path_in_archive))

    chmod_executable(output_path)
    size_mb = output_path.stat().st_size // 1024 // 1024
    print(f"  ✓ Node binary: {output_path.name} ({size_mb} MB)", flush=True)


def clear_dir(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)


def extract_npm_from_tar(archive_path: Path, npm_prefix: str, dest: Path) -> None:
    clear_dir(dest)
    count = 0
    with tarfile.open(archive_path, "r:gz") as tar:
        for member in tar.getmembers():
            if not member.name.startswith(npm_prefix) or member.isdir():
                continue
            rel = member.name[len(npm_prefix):]
            if not rel:
                continue
            out = dest / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            src = tar.extractfile(member)
            assert src is not None
            out.write_bytes(src.read())
            count += 1
    print(f"  ✓ npm extracted ({count} files)", flush=True)


def extract_npm_from_zip(archive_path: Path, npm_prefix: str, dest: Path) -> None:
    clear_dir(dest)
    count = 0
    with zipfile.ZipFile(archive_path) as zf:
        for name in zf.namelist():
            if not name.startswith(npm_prefix) or name.endswith("/"):
                continue
            rel = name[len(npm_prefix):]
            if not rel:
                continue
            out = dest / Path(rel.replace("\\", "/"))
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(zf.read(name))
            count += 1
    print(f"  ✓ npm extracted ({count} files)", flush=True)


def install_node_runtime(
        bin_dir: Path,
        npm_dir: Path,
        platform_key: str,
        version: str,
        *,
        extract_npm: bool = True,
) -> Path:
    """下载并解压 Node + npm 到指定目录，返回 node 可执行文件路径。"""
    paths = platform_paths(platform_key, version)
    url, archive_name = paths["url"], paths["archive"]
    bin_in_archive, npm_prefix = paths["bin_in_archive"], paths["npm_prefix"]
    output = bin_dir / PLATFORMS[platform_key]["output"]

    bin_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp:
        archive_path = Path(tmp) / archive_name
        download_file(url, archive_path, f"Node.js {version} ({platform_key})")

        if not output.exists():
            extract_node_binary(archive_path, bin_in_archive, output)

        if extract_npm:
            if str(archive_path).endswith(".tar.gz"):
                extract_npm_from_tar(archive_path, npm_prefix, npm_dir)
            else:
                extract_npm_from_zip(archive_path, npm_prefix, npm_dir)

    npm_cli = npm_cli_path(npm_dir)
    if not npm_cli.is_file():
        raise MidsceneSetupError(f"npm extraction failed: {npm_cli} not found")

    return output


def verify_npm(node_bin: Path, npm_dir: Path) -> None:
    npm_cli = npm_cli_path(npm_dir)
    result = subprocess.run([str(node_bin), str(npm_cli), "--version"], capture_output=True, text=True, timeout=30)
    if result.returncode != 0:
        raise MidsceneSetupError(
            f"npm verification failed (exit={result.returncode})\nstdout: {result.stdout}\nstderr: {result.stderr}")
    logger.debug("npm verification OK: v%s", result.stdout.strip())


def ensure_node_runtime() -> Path:
    """
    确保当前平台的 Node + npm 已缓存到 ``<工程根>/midscene/node_runtime/``。

    Returns:
        Node 可执行文件路径。
    """
    version = get_node_version()
    platform_key = detect_current_platform()

    if is_node_runtime_ready(version=version, platform_key=platform_key):
        node_bin = node_binary_path(NODE_RUNTIME_BIN, platform_key)
        logger.debug("Node runtime cache hit: %s", node_bin)
        return node_bin

    print_banner(
        "Downloading Node.js runtime (first use)",
        f"Node version    : {version}",
        f"Platform        : {platform_key}",
        f"Cache directory : {NODE_RUNTIME_CACHE}",
        "Requires network access to nodejs.org.",
    )

    try:
        node_bin = install_node_runtime(NODE_RUNTIME_BIN, NODE_RUNTIME_NPM, platform_key, version)
        verify_npm(node_bin, NODE_RUNTIME_NPM)
    except requests.RequestException as exc:
        raise MidsceneSetupError(
            f"Failed to download Node.js from nodejs.org: {exc}\nCheck network connectivity or set MIDSCENE_NODE_VERSION.") from exc

    NODE_VERSION_FILE.write_text(version, encoding="utf-8")
    print(f"[midscene] Node runtime ready (v{version}, {platform_key}).", flush=True)
    return node_bin


# ─── Node 可执行文件与环境变量 ────────────────────────────────────────────────


def get_node_bin() -> Path:
    """返回 Node 可执行文件路径（首次使用自动下载到 <工程根>/midscene/node_runtime/）。"""
    path = ensure_node_runtime()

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
    ensure_node_runtime()
    npm_cli = get_cached_npm_cli()
    if not npm_cli.is_file():
        raise MidsceneSetupError(
            f"Bundled npm-cli.js not found: {npm_cli}\nFirst use requires network access to nodejs.org.")
    return npm_cli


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
            logger.debug("Created node symlink: %s", symlink)


# ─── npm install 与缓存失效 ───────────────────────────────────────────────────


def get_current_version() -> str:
    """返回本发行包（midscene）当前已安装的版本号。"""
    try:
        from importlib.metadata import version

        return version("midscene")
    except Exception:
        return "unknown"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def bundled_package_json_hash(spec: ServiceSpec) -> str:
    return sha256_file(spec.source_dir / "package.json")


def service_source_pairs(spec: ServiceSpec) -> list[tuple[Path, Path]]:
    """返回 ``(包内源文件, 缓存目标文件)`` 列表：平台自有文件 + 两端共用的 common.js。"""
    pairs = [(spec.source_dir / name, spec.cache_dir / name) for name in SERVICE_SOURCE_FILES]
    pairs.append((spec.source_dir.parent / SHARED_SERVICE_SOURCE, spec.cache_dir / SHARED_SERVICE_SOURCE))
    return pairs


def is_bundled_source_newer_than_cache(spec: ServiceSpec) -> bool:
    """检查包内 Node 服务源码（平台文件 + 共用 common.js）是否与缓存不一致。"""
    for src, dst in service_source_pairs(spec):
        if not src.is_file():
            raise MidsceneSetupError(f"Missing Node service source: {src}\nReinstall midscene from PyPI.")
        if not dst.is_file() or src.read_bytes() != dst.read_bytes():
            return True
    return False


def package_json_changed_since_install(spec: ServiceSpec) -> bool:
    """package.json 相对上次 npm install 是否有变化。"""
    current = bundled_package_json_hash(spec)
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
    if package_json_changed_since_install(spec):
        return True
    try:
        cached_ver = spec.version_file.read_text(encoding="utf-8").strip()
        return cached_ver != get_current_version()
    except OSError:
        return True


def sync_node_service_sources(spec: ServiceSpec) -> None:
    """将包内 Node 服务源码同步到缓存目录（不触发 npm install）。"""
    spec.cache_dir.mkdir(parents=True, exist_ok=True)
    for src, dst in service_source_pairs(spec):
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

    删除：SERVICE_SOURCE_FILES 列出的源码、done flag、version file、package.json hash。
    保留：node_modules/（npm install 速度快很多）。
    """
    for name in (
            *SERVICE_SOURCE_FILES,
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


def run_subprocess(
        cmd: list[str],
        cwd: Path,
        timeout: int,
        error_prefix: str,
        env: dict[str, str] | None = None,
) -> None:
    """执行子进程，实时回显输出，超时/失败时抛异常。"""
    # env=None 表示继承当前进程环境（内部调用不传 env 时）
    proc = subprocess.Popen(cmd, cwd=str(cwd), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace", bufsize=1)
    assert proc.stdout is not None
    stdout = proc.stdout
    lines: list[str] = []

    def reader() -> None:
        for raw in stdout:
            line = raw.rstrip()
            lines.append(line)
            logger.debug("[subprocess] %s", line)
            print(line, flush=True)

    t = threading.Thread(target=reader, daemon=True)
    t.start()

    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        proc.kill()
        raise MidsceneSetupError(f"{error_prefix}: timed out after {timeout}s") from exc

    t.join(timeout=5)

    if proc.returncode != 0:
        tail = "\n".join(lines[-30:])
        raise MidsceneSetupError(f"{error_prefix} (exit={proc.returncode}):\n{tail}")


def ensure_node_service(spec: ServiceSpec, node_bin: Path) -> None:
    """
    确保某平台的 Node 服务依赖已安装到缓存目录，并与当前包版本一致。

    - 缓存过期：invalidate 后重新同步源码并执行 npm install
    - 无变化：仅按需同步源码，跳过 install
    """
    ensure_node_shim(node_bin)
    stale = is_cache_stale(spec)
    if stale:
        invalidate_cache(spec)
    sync_node_service_sources_if_needed(spec)

    if not stale:
        logger.debug("Node service cache is up-to-date (v%s), skipping install. cache=%s", get_current_version(),
                     spec.cache_dir)
        return

    current_version = get_current_version()

    print_banner(
        f"Setting up {spec.label or spec.name} Node service",
        f"Package version : {current_version}",
        f"Target          : {spec.cache_dir}",
        f"Node            : {node_bin}",
        "This may take a few minutes (requires npm registry access).",
    )

    npm_cli = get_npm_cli()
    cmd = [str(node_bin), str(npm_cli), "install", "--omit=dev"]
    # 浏览器不由 npm install 顺手下载到厂商默认目录，统一交给 ensure_browser 装到指定目录。
    env = make_node_env(node_bin, extra={"PUPPETEER_SKIP_DOWNLOAD": "true", "PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD": "1"})

    logger.debug("npm install: %s", " ".join(cmd))

    run_subprocess(cmd, cwd=spec.cache_dir, timeout=NPM_INSTALL_TIMEOUT, error_prefix="npm install failed", env=env)

    spec.npm_done_flag.touch()
    spec.version_file.write_text(current_version, encoding="utf-8")
    spec.package_json_hash_file.write_text(bundled_package_json_hash(spec), encoding="utf-8")
    print(f"[midscene] npm install completed for {spec.name} (v{current_version}).", flush=True)


# ─── 浏览器：探测与按需安装 ──────────────────────────────────────────────────

#: 探测浏览器是否已安装；输出 JSON，``missing`` 非空即需要安装。
#: 参数：driver（puppeteer / playwright）、browserType、headless。
BROWSER_PROBE_SCRIPT = """
const fs = require('fs');
const path = require('path');
const [driver, browserType = 'chromium', headless = 'true'] = process.argv.slice(1);
const result = {driver, paths: [], missing: []};
try {
    if (driver === 'puppeteer') {
        const exe = require('puppeteer').executablePath();
        result.paths.push(exe);
        if (!fs.existsSync(exe)) result.missing.push(exe);
    } else {
        const engine = require('playwright')[browserType];
        if (!engine) throw new Error(`Unknown Playwright browserType: ${browserType}`);
        const exe = engine.executablePath();
        result.paths.push(exe);
        if (!fs.existsSync(exe)) result.missing.push(exe);
        if (browserType === 'chromium' && headless !== 'false') {
            // headless 启动用的是 chromium-headless-shell，与完整 Chromium 分开存放
            const root = process.env.PLAYWRIGHT_BROWSERS_PATH || '';
            const hasShell = root && fs.existsSync(root)
                && fs.readdirSync(root).some((n) => n.startsWith('chromium_headless_shell'));
            if (!hasShell) result.missing.push(path.join(root, 'chromium_headless_shell-*'));
        }
    }
} catch (e) {
    result.error = e && e.message ? e.message : String(e);
}
console.log(JSON.stringify(result));
"""


def get_browsers_dir() -> Path:
    """浏览器安装根目录：``MIDSCENE_BROWSERS_DIR`` 或 ``<工程根>/midscene/browsers``。"""
    override = os.environ.get(BROWSERS_DIR_ENV)
    if override:
        return Path(override).expanduser()
    return CACHE_DIR / "browsers"


def browser_cache_env(driver: str) -> dict[str, str]:
    """把指定驱动的浏览器目录指向 :func:`get_browsers_dir`。

    用户已显式设置厂商环境变量（``PUPPETEER_CACHE_DIR`` / ``PLAYWRIGHT_BROWSERS_PATH``）
    时原样保留，不覆盖。
    """
    root = get_browsers_dir()
    if driver == "puppeteer":
        key, value = "PUPPETEER_CACHE_DIR", root / "puppeteer"
    else:
        key, value = "PLAYWRIGHT_BROWSERS_PATH", root / "playwright"
    if os.environ.get(key):
        return {}
    return {key: str(value)}


def probe_browser(
        spec: ServiceSpec,
        node_bin: Path,
        driver: str,
        *,
        browser_type: str = "chromium",
        headless: bool = True,
) -> dict[str, Any]:
    """返回 ``{driver, paths, missing, error?}``；``missing`` 非空表示需要安装。"""
    env = make_node_env(node_bin,
                        extra={**browser_cache_env(driver), "NODE_PATH": str(spec.cache_dir / "node_modules")})
    result = subprocess.run(
        [str(node_bin), "-e", BROWSER_PROBE_SCRIPT, driver, browser_type, "true" if headless else "false"],
        cwd=str(spec.cache_dir), env=env, capture_output=True, text=True, encoding="utf-8", timeout=60)
    if result.returncode != 0:
        raise MidsceneSetupError(f"浏览器探测失败 (exit={result.returncode}):\n{result.stderr.strip()}")
    try:
        return json.loads(result.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError) as exc:
        raise MidsceneSetupError(f"无法解析浏览器探测结果: {result.stdout!r}") from exc


def install_browser(
        spec: ServiceSpec,
        node_bin: Path,
        driver: str,
        *,
        browser_type: str = "chromium",
) -> None:
    """用 node_modules 里自带的 CLI 把浏览器安装到指定目录。"""
    package = "puppeteer" if driver == "puppeteer" else "playwright"
    package_dir = spec.cache_dir / "node_modules" / package
    manifest_path = package_dir / "package.json"
    if not manifest_path.is_file():
        raise MidsceneSetupError(f"未找到 {package}：{manifest_path}")

    bin_entry = json.loads(manifest_path.read_text(encoding="utf-8")).get("bin")
    relative = bin_entry.get(package) if isinstance(bin_entry, dict) else bin_entry
    if not relative:
        raise MidsceneSetupError(f"{package} 未声明 CLI 入口：{manifest_path}")
    cli = package_dir / relative
    if not cli.is_file():
        raise MidsceneSetupError(f"{package} CLI 不存在：{cli}")

    args = ["browsers", "install", "chrome"] if driver == "puppeteer" else ["install", browser_type]
    run_subprocess([str(node_bin), str(cli), *args], cwd=spec.cache_dir, timeout=BROWSER_INSTALL_TIMEOUT,
                   error_prefix=f"{package} 浏览器安装失败",
                   env=make_node_env(node_bin, extra=browser_cache_env(driver)))


def ensure_browser(
        spec: ServiceSpec,
        node_bin: Path,
        driver: str,
        *,
        browser_type: str = "chromium",
        headless: bool = True,
) -> None:
    """确保驱动所需的浏览器已安装在 :func:`get_browsers_dir` 下，缺失则安装。

    未知驱动直接跳过（交由 Node 服务报错）。
    """
    if driver not in ("puppeteer", "playwright"):
        logger.debug("跳过浏览器检查：未知驱动 %r", driver)
        return

    probe = probe_browser(spec, node_bin, driver, browser_type=browser_type, headless=headless)
    if probe.get("error"):
        raise MidsceneSetupError(f"浏览器探测出错：{probe['error']}")
    missing = [str(p) for p in probe.get("missing", [])]
    if not missing:
        logger.debug("浏览器已就绪（%s）：%s", driver, probe.get("paths"))
        return

    print_banner(
        f"Downloading browser for {driver}",
        f"Target directory : {get_browsers_dir()}",
        f"Missing          : {', '.join(missing)}",
        "This may take a few minutes (requires network access).",
    )
    install_browser(spec, node_bin, driver, browser_type=browser_type)

    probe = probe_browser(spec, node_bin, driver, browser_type=browser_type, headless=headless)
    still_missing = [str(p) for p in probe.get("missing", [])]
    if still_missing:
        raise MidsceneSetupError("浏览器安装后仍缺失：\n  " + "\n  ".join(still_missing))
    print(f"[midscene] browser ready for {driver}.", flush=True)


def ensure_browser_installed(spec: ServiceSpec, create_params: dict[str, Any]) -> None:
    """按驱动创建参数确保本地浏览器就绪，缺失则安装到 :func:`get_browsers_dir`。

    连接已有浏览器（``cdpEndpoint``）或显式指定 ``executablePath`` 时不处理。
    """
    if create_params.get("cdpEndpoint") or create_params.get("executablePath"):
        return

    node_bin = get_node_bin()
    ensure_node_service(spec, node_bin)
    ensure_browser(spec, node_bin, str(create_params.get("driver", "")),
                   browser_type=str(create_params.get("browserType") or "chromium"),
                   headless=create_params.get("headless") is not False)
