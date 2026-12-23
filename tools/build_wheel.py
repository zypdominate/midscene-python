#!/usr/bin/env python3
"""
构建 `midscene` 发行包（py3-none-any wheel + sdist）。

Node 二进制与 npm 不打入包内；用户 pip install 后首次运行自动下载到 ~/.midscene/。
wheel 仅携带两个平台的 Node 服务源码（package.json + service.js），npm install 按需懒触发。

前置条件：已安装开发依赖（含 build / twine）
    uv pip install -e ".[dev]"      # 或 pip install -e ".[dev]"
    缺少 build 时本脚本会依次尝试 `uv pip install build`、`python -m pip install build`；
    uv 创建的 venv 默认不带 pip，所以推荐先装好 dev 依赖。

用法：
    python tools/build_wheel.py                 # 构建 wheel + sdist
    python tools/build_wheel.py --clean         # 构建前清空 dist/
    python tools/build_wheel.py --wheel-only
    python tools/build_wheel.py --sdist-only

产物（dist/）：
    midscene-<version>-py3-none-any.whl        # 纯 Python，与平台无关
    midscene-<version>.tar.gz                  # 源码分发

构建后建议校验（CI 的 build job 同样执行）：
    twine check dist/*
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent
DIST_DIR = REPO_ROOT / "dist"


def _run(cmd: list[str]) -> None:
    print(f"  $ {' '.join(cmd)}")
    subprocess.run(cmd, cwd=str(REPO_ROOT), check=True)


def _cleanup_temp_artifacts() -> None:
    """删除构建产生的临时目录。"""
    build_dir = REPO_ROOT / "build"
    if build_dir.exists():
        shutil.rmtree(build_dir, ignore_errors=True)
        print(f"  Cleaned: {build_dir}")
    for egg_info in (REPO_ROOT / "src").glob("*.egg-info"):
        shutil.rmtree(egg_info, ignore_errors=True)
        print(f"  Cleaned: {egg_info}")


def _ensure_build() -> None:
    """确保 build 可用；优先 uv（uv 创建的 venv 默认没有 pip）。"""
    try:
        import build  # noqa: F401
    except ImportError:
        pass
    else:
        return

    for cmd in (
        ["uv", "pip", "install", "build"],
        [sys.executable, "-m", "pip", "install", "build"],
    ):
        if shutil.which(cmd[0]) is None:
            continue
        print(f"Installing build via {' '.join(cmd[:2])}...")
        if subprocess.run(cmd, cwd=str(REPO_ROOT), check=False).returncode == 0:
            return

    sys.exit(
        "缺少构建依赖 build。请先安装开发依赖：\n"
        '  uv pip install -e ".[dev]"    # 或 pip install -e ".[dev]"'
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--clean", action="store_true", help="构建前清空 dist/")
    parser.add_argument("--wheel-only", action="store_true", help="只构建 wheel")
    parser.add_argument("--sdist-only", action="store_true", help="只构建 sdist")
    args = parser.parse_args()

    if args.clean and DIST_DIR.exists():
        shutil.rmtree(DIST_DIR)
        print(f"  Cleaned: {DIST_DIR}")
    DIST_DIR.mkdir(parents=True, exist_ok=True)

    _ensure_build()

    try:
        if not args.sdist_only:
            _run([sys.executable, "-m", "build", "--wheel", str(REPO_ROOT), "--outdir", str(DIST_DIR)])
        if not args.wheel_only:
            _run([sys.executable, "-m", "build", "--sdist", str(REPO_ROOT), "--outdir", str(DIST_DIR)])
    finally:
        _cleanup_temp_artifacts()

    print(f"\n{'=' * 60}")
    print(f"  Build Summary  →  {DIST_DIR}")
    print(f"{'=' * 60}")
    for artifact in sorted(DIST_DIR.iterdir()):
        size = artifact.stat().st_size
        label = (
            f"{size / 1024 / 1024:.1f} MB"
            if size > 1024 * 1024
            else f"{size / 1024:.0f} KB"
        )
        print(f"  ✓ {artifact.name:<55} {label}")


if __name__ == "__main__":
    main()
