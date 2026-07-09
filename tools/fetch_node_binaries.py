#!/usr/bin/env python3
"""
开发者工具：预下载 Node.js 二进制 + npm 到 ~/.midscene/node_runtime/（与运行时缓存一致）。

pip 安装用户通常无需手动运行；pytest 也会在 session 开始时自动 ensure。

用法：
    python tools/fetch_node_binaries.py
    python tools/fetch_node_binaries.py --platform win32-x64
    python tools/fetch_node_binaries.py --platform win32-x64 --force-npm
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from midscene._internal import node_bootstrap  # noqa: E402


def fetch_npm_only(platform_key: str, version: str) -> None:
    node_bin = node_bootstrap.node_binary_path(
        node_bootstrap.NODE_RUNTIME_BIN, platform_key
    )
    if not node_bin.exists():
        print(f"  Node binary missing, downloading with npm: {node_bin.name}")
    node_bootstrap.install_node_runtime(
        node_bootstrap.NODE_RUNTIME_BIN,
        node_bootstrap.NODE_RUNTIME_NPM,
        platform_key,
        version,
        extract_npm=True,
    )


def fetch_node_binary(
    platform_key: str,
    version: str,
    *,
    extract_npm: bool,
    force_npm: bool,
) -> None:
    bin_dir = node_bootstrap.NODE_RUNTIME_BIN
    npm_dir = node_bootstrap.NODE_RUNTIME_NPM
    node_bin = node_bootstrap.node_binary_path(bin_dir, platform_key)
    npm_cli = node_bootstrap.npm_cli_path(npm_dir)

    if node_bin.exists() and npm_cli.exists() and not force_npm and not extract_npm:
        print(f"  ✓ Already present: {node_bin.name}")
        return

    if force_npm and npm_dir.exists():
        print("  Replacing cached npm (--force-npm)")

    node_bootstrap.install_node_runtime(
        bin_dir,
        npm_dir,
        platform_key,
        version,
        extract_npm=extract_npm or force_npm or not npm_cli.exists(),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--node-version",
        default=node_bootstrap.DEFAULT_NODE_VERSION,
    )
    parser.add_argument(
        "--platform",
        choices=list(node_bootstrap.PLATFORMS.keys()),
        default=None,
        help="Download target platform (default: current platform only)",
    )
    parser.add_argument(
        "--force-npm",
        action="store_true",
        help="Re-extract npm from Node official bundle even if already present",
    )
    parser.add_argument(
        "--npm-only",
        action="store_true",
        help="Only (re)extract npm, skip Node binary download",
    )
    args = parser.parse_args()

    platforms = (
        [args.platform]
        if args.platform
        else [node_bootstrap.detect_current_platform()]
    )
    npm_platform = args.platform or node_bootstrap.detect_current_platform()

    print(f"Node.js version : {args.node_version}")
    print(f"Cache dir       : {node_bootstrap.NODE_RUNTIME_CACHE}")
    print()

    if args.npm_only:
        print(f"[npm only via {npm_platform}]")
        fetch_npm_only(npm_platform, args.node_version)
    else:
        for platform_key in platforms:
            print(f"[{platform_key}]")
            try:
                fetch_node_binary(
                    platform_key,
                    args.node_version,
                    extract_npm=(platform_key == npm_platform),
                    force_npm=args.force_npm and platform_key == npm_platform,
                )
            except Exception as e:
                print(f"  ✗ Failed: {e}", file=sys.stderr)
                sys.exit(1)
            print()

        if args.force_npm and npm_platform not in platforms:
            print(f"[npm via {npm_platform}]")
            fetch_npm_only(npm_platform, args.node_version)

    node_file = node_bootstrap.node_binary_path(
        node_bootstrap.NODE_RUNTIME_BIN, npm_platform
    )
    if node_file.exists():
        print("[verify]")
        node_bootstrap.verify_npm(node_file, node_bootstrap.NODE_RUNTIME_NPM)
        print("  ✓ npm verification OK")

    print("\nDone.")


if __name__ == "__main__":
    main()
