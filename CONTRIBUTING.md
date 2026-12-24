# 贡献指南

感谢你愿意为 **midscene** 做出贡献！本文档说明如何参与开发。

## 开发环境

```bash
git clone https://github.com/zypdominate/midscene-python.git
cd midscene-python

# 以可编辑方式安装（含 pytest / ruff / mypy / build / twine 等）
uv pip install -e ".[dev]"      # 或 pip install -e ".[dev]"
```

`[dev]` 是可选依赖组，**声明不等于安装**：不执行上面这条就没有 `build` / `twine` / `ruff` / `mypy`。
uv 创建的 venv 默认不带 pip，所以推荐用 uv 安装。

首次运行测试会自动从 nodejs.org 下载 Node 运行时到 `<工程根>/midscene/node_runtime/`，
并按需对使用的平台执行 `npm install`（Android：`@midscene/android`；Web：`@midscene/web` + puppeteer）。
需要联网，约 1～2 分钟。

仅使用库、不跑测试时：`pip install midscene` 即可（不含 pytest）。
需要内置 fixture 时：`pip install midscene[pytest]`。

可选：提前下载 Node 运行时（与正式运行共用同一缓存目录）：

```bash
python tools/fetch_node_binaries.py
```

## 代码规范

提交前请确保通过以下检查：

```bash
# 代码风格
ruff check .
ruff format --check .

# 类型检查
mypy

# 测试（无需 Android 设备 / 浏览器；首次需联网）
pytest tests/ -m "not device and not web" -v
```

- 代码风格遵循 `ruff`（配置见 `pyproject.toml`），行宽 88。
- 公共 API 请补充类型标注；本包已声明 `py.typed`。
- 注释解释「为什么」，避免复述代码本身。

## 测试说明

测试分多个层次（详见各 `tests/test_*.py` 文件顶部说明）：

| 层级 | 标记 | 依赖 |
|------|------|------|
| Node 服务 / 缓存 | 默认 | 联网（首次下载 Node/npm） |
| Android 真机 AI | `@pytest.mark.device` | ADB 设备 + AI Key |
| Web 浏览器 | `@pytest.mark.web` | Chromium + AI Key（部分 Level 2 仅需浏览器） |

```bash
# 默认 CI 子集（跳过 device / web）
pytest tests/ -m "not device and not web" -v

# Android 真机
pytest tests/ -m device -v -s

# Web 浏览器
pytest tests/ -m web -v -s
```

## 提交信息

采用 [Conventional Commits](https://www.conventionalcommits.org/zh-hans/) 风格，例如：

```
fix(node-service): 配置冲突时 fail-loud 而非静默忽略
feat(web): 增加 wait_for_selector / run_script
docs(readme): 纠正 Node 运行时说明
```

## 提交 Pull Request

1. 从 `master` 创建特性分支。
2. 保证 lint / 类型检查 / 非 device、非 web 测试通过。
3. 提交 PR，在描述中写清改动动机、影响范围与验证方式；涉及 RPC 协议、Node 服务缓存失效条件、依赖版本或 Python 版本要求时，请明确标注。

## 发布流程

发布到 PyPI 的完整步骤见 [RELEASE_GUIDE.md](RELEASE_GUIDE.md)。
