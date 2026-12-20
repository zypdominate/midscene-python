# 发布指南

本文档说明如何将 **midscene** 发布到 PyPI。

## 前置条件

- Python 3.13+
- 已安装开发依赖：`pip install -e ".[dev]"`（含 build / twine 等）
- 拥有 PyPI 账号与 API Token（上传用）

## 版本号

在 `pyproject.toml` 中更新 `project.version`。版本号只在这里维护。

## 构建

```bash
# 清空 dist/ 并构建 wheel + sdist
python tools/build_wheel.py --clean
```

产物位于 `dist/`。wheel **不内置** Node.js，用户首次运行时下载到 `~/.midscene/node_runtime/`。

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

- [ ] PyPI 页面版本与 `pyproject.toml` 一致
- [ ] `pip install midscene==<version>` 后可正常导入 `MidsceneAndroidAgent` / `MidsceneWebAgent`
- [ ] README 中安装说明与系统要求仍准确
