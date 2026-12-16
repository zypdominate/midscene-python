# 发布指南

本文档说明如何将 **midscene** 发布到 PyPI。

## 前置条件

- Python 3.13+
- 已安装开发依赖：`pip install -e ".[dev]"`（含 pytest / build / twine 等）
- 拥有 PyPI 账号与 API Token（上传用）

## 版本号

1. 在 `pyproject.toml` 中更新 `project.version`。
2. 在 `CHANGELOG.md` 中将 `[Unreleased]` 内容移至新版本区块（含日期）。

## 构建

```bash
# 清空 dist/ 并构建 wheel + sdist
python tools/build_wheel.py --clean
```

产物位于 `dist/`。wheel **不内置** Node.js；用户首次运行时会下载到 `~/.midscene/node_runtime/`。

## 上传（dry-run）

```bash
python tools/upload_pypi.py --dry-run
```

## 正式发布

```bash
python tools/upload_pypi.py --require-all --yes
```

按脚本提示确认版本与产物。上传后可在 [PyPI midscene](https://pypi.org/project/midscene/) 验证。

## 发布后检查

- [ ] PyPI 页面版本与 `CHANGELOG` 一致
- [ ] `pip install midscene==<version>` 可正常导入 `MidsceneAndroidAgent` / `MidsceneWebAgent`
- [ ] README 中安装说明与系统要求仍准确

## 设计说明（运行时）

- **Node 运行时**：懒下载到 `~/.midscene/node_runtime/`，android / web 共享。
- **平台 npm 依赖**：按 `ServiceSpec` 缓存到 `~/.midscene/<android|web>/node_service/`。
- **Python 包内仅携带**：`_node_driver/<platform>/package.json` + `service.js` 源码。
