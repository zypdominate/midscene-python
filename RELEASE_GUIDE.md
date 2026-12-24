# 发布指南

本文档说明如何将 **midscene** 发布到 PyPI。

## 前置条件

- Python 3.13+
- 已安装开发依赖（含 `build` / `twine`）：
  ```bash
  uv pip install -e ".[dev]"      # 或 pip install -e ".[dev]"
  ```
  `build` / `twine` 声明在 `[project.optional-dependencies].dev`，**声明不等于安装**，必须显式装进当前环境。
  uv 创建的 venv 默认不带 pip，所以用 uv 装。
- 拥有 PyPI 账号与 API Token（上传用）

## 版本号

在 `pyproject.toml` 中更新 `project.version`。版本号只在这里维护。

## 构建

```bash
# 清空 dist/ 并构建 wheel + sdist
python tools/build_wheel.py --clean
```

产物位于 `dist/`：

| 文件 | 说明 |
|------|------|
| `midscene-<version>-py3-none-any.whl` | 纯 Python，与平台无关 |
| `midscene-<version>.tar.gz` | 源码分发 |

wheel **不内置** Node.js，用户首次运行时下载到 `<工程根>/midscene/node_runtime/`；
wheel 只携带两个平台的 Node 服务源码（`package.json` + `service.js`），`npm install` 按需懒触发。

## 校验产物

```bash
twine check dist/*
```

想确认 wheel 里装了什么：

```bash
python -c "import zipfile;print('\n'.join(zipfile.ZipFile('dist/midscene-<version>-py3-none-any.whl').namelist()))"
```

应包含 `midscene/*.py`、`midscene/node_services/{android,web}/{package.json,service.js}`、`dist-info/entry_points.txt`（pytest11 插件入口）。

## 上传前检查（dry-run）

```bash
python tools/upload_pypi.py --dry-run
```

只检查并列出 `dist/` 中的产物，不上传，也不需要 twine 与 PyPI 凭据。
脚本只接受与 `pyproject.toml` 的 `project.version` 匹配的产物，dist/ 里没有该版本会直接报错，不会误传旧版本。

## 正式发布

```bash
python tools/upload_pypi.py --require-all --yes
```

`--require-all` 要求同时存在 sdist 与**恰好一个** `py3-none-any` wheel。按脚本提示确认版本与产物。
上传后可在 [PyPI midscene](https://pypi.org/project/midscene/) 验证。

## 发布后检查

- [ ] PyPI 页面版本与 `pyproject.toml` 一致
- [ ] `pip install midscene==<version>` 后可正常导入 `MidsceneAndroidAgent` / `MidsceneWebAgent`
- [ ] README 中安装说明与系统要求仍准确

## 常见问题

| 现象 | 原因与处理 |
|------|-----------|
| `No module named build` / `No module named pip` | 未安装 dev 依赖。执行 `uv pip install -e ".[dev]"` |
| `twine 未安装` | 同上；`uv.lock` 里有记录不代表已装进 `.venv` |
| `dist/ 中没有匹配当前版本的 .whl 或 .tar.gz` | 改了 `project.version` 但没重新构建，重新执行 `python tools/build_wheel.py --clean` |
