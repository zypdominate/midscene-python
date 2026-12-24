# Midscene Python

[![PyPI version](https://img.shields.io/pypi/v/midscene.svg)](https://pypi.org/project/midscene/)
[![Python](https://img.shields.io/pypi/pyversions/midscene.svg)](https://pypi.org/project/midscene/)
[![CI](https://github.com/zypdominate/midscene-python/actions/workflows/ci.yml/badge.svg)](https://github.com/zypdominate/midscene-python/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

将 [Midscene.js](https://github.com/web-infra-dev/midscene) AI 驱动的 UI 自动化能力桥接到 Python 测试框架。

无需自行安装 Node.js；无需维护 UI 选择器——用自然语言描述操作，AI 负责定位和执行。

单一 `midscene` 包，工程代码按模块划分，同时支持：

| 模块 | 能力 | 入口 |
|------|------|------|
| `agent_android` | Android 自动化（ADB + `@midscene/android`） | `from midscene import MidsceneAndroidAgent` |
| `agent_web` / `drivers` | 网页自动化（Puppeteer / Playwright + `@midscene/web`） | `from midscene import MidsceneWebAgent, PuppeteerDriver, PlaywrightDriver` |
| 共享 | 配置与异常 | `from midscene import MidsceneConfig, MidsceneError` |

> 本 README 以 Android 为主线说明；网页用法见 [网页自动化](#网页自动化)。

---

## 目录

- [架构](#架构)
- [安装](#安装)
- [快速开始](#快速开始)
- [网页自动化](#网页自动化)
- [pytest 插件](#pytest-插件)
- [配置](#配置)
- [API 参考](#api-参考)
- [异常处理](#异常处理)
- [开发者指南](#开发者指南)

---

## 架构

```
Python 测试代码
└── agent.ai_action("点击登录按钮")
    │
    │  JSON-RPC 2.0（本地回环，无网络开销）
    ▼
midscene（共享底层）
├── Node 运行时（首次使用自动下载到 <工程根>/midscene/node_runtime/，android/web 共享）
├── NodeService（按平台 ServiceSpec 多实例：android / web 各一个 Node 进程）
└── BaseAgent（跨平台 ai_action / ai_tap / ai_query / ai_assert …）
        │
        ├── MidsceneAndroidAgent → @midscene/android → ADB → Android 设备 / 模拟器
        └── MidsceneWebAgent  → @midscene/web → Puppeteer → Chromium 浏览器
```

**关键特性：**

- 每个平台的 Python 进程与其 Node 进程 1:1；同平台多个 Agent 共享一个 Node 进程（通过 sessionId 隔离）
- android 与 web 各自拥有独立的 Node 服务与缓存命名空间，可并存
- Python 进程退出时 Node 子进程自动清理
- 无需系统已安装 `node` 或 `npm`

---

## 安装

```bash
pip install midscene

# 若要使用内置 pytest fixture（midscene_android_agent / midscene_web_agent）
pip install midscene[pytest]
```

> **首次使用**：会按需自动执行 `npm install`（Android 用 `@midscene/android`，Web 用 `@midscene/web` + puppeteer），需要访问 npm registry。只有实际使用的平台才会触发对应安装。

**系统要求：**

| 条件 | 说明 |
|------|------|
| Python | 3.13 及以上 |
| ADB | 已安装并在 PATH 中（`adb devices` 能看到目标设备） |
| AI API | 支持 OpenAI 兼容接口的视觉模型（如 qwen-vl-max、GPT-4o） |
| Node.js | **无需预装**；首次使用自动下载到 `<工程根>/midscene/node_runtime/`（wheel 不内置 Node） |
| 浏览器（仅 Web） | **无需预装**；首次使用按驱动自动下载到 `<工程根>/midscene/browsers/`，可用 `MIDSCENE_BROWSERS_DIR` 指定其他目录 |

---

## 快速开始

### 1. 配置 AI 模型

推荐使用 `.env` 文件（放在项目根目录，自动加载）。仓库只提交模板 `.env.example`。

```ini
# .env
MIDSCENE_MODEL_BASE_URL=https://ark.cn-beijing.volces.com/api/v3/
MIDSCENE_MODEL_API_KEY=ark-your-api-key
MIDSCENE_MODEL_NAME=doubao-seed-1-6-vision-250815
MIDSCENE_MODEL_FAMILY=doubao-seed
```

> 真实环境变量优先于 `.env`（`override=False`）；CI 用 workflow `env` / secrets 注入，不读 `.env`。

> **首次使用**：还会自动下载 Node.js / npm 到 `<工程根>/midscene/node_runtime/`（需访问 nodejs.org；与系统是否已安装 Node 无关）。
> Web 平台另会按驱动自动下载浏览器到 `<工程根>/midscene/browsers/`（Puppeteer 的 Chrome / Playwright 的 Chromium，含 headless shell）。
>
> `<工程根>` = 从当前目录向上找到的第一个含 `pyproject.toml` 的目录，找不到则用当前目录。缓存整体约 580MB，全部落在工程内的 `midscene/`（已被 `.gitignore` 忽略），删掉即重新下载。

### 2. 编写测试

```python
from midscene import MidsceneAndroidAgent

# 从 .env 或环境变量自动读取配置
agent = MidsceneAndroidAgent("emulator-5556")

with MidsceneAndroidAgent("emulator-5556") as agent:
    agent.ai_action("等待应用首页加载完成")
    agent.ai_tap("登录按钮")
    agent.ai_input("用户名输入框", "testuser")
    agent.ai_input("密码输入框", "Test@123456")
    agent.ai_tap("确认登录")
    agent.ai_wait_for("登录成功，显示用户首页", timeout_ms=10000)
    agent.ai_assert("当前页面是用户首页")
```

### 3. 在 pytest 中使用

```python
# conftest.py
import pytest
from midscene import MidsceneAndroidAgent

@pytest.fixture
def agent():
    ag = MidsceneAndroidAgent("emulator-5556")
    yield ag
    ag.destroy()


# test_login.py
def test_login(agent: MidsceneAndroidAgent):
    agent.ai_action("打开登录页面")
    agent.ai_input("用户名", "testuser")
    agent.ai_input("密码", "password")
    agent.ai_tap("登录")
    agent.ai_assert("登录成功，显示用户名 testuser")
```

---

## 网页自动化

网页自动化由 `MidsceneWebAgent` 提供，默认使用 Puppeteer 驱动（首次使用会自动安装 `@midscene/web` 与 puppeteer，并下载 Chromium）。

```python
from midscene import MidsceneWebAgent

agent = MidsceneWebAgent("https://example.com")
agent.ai_action("在搜索框输入 midscene 并回车")
agent.ai_assert("搜索结果已展示")
agent.destroy()
```

选择 / 配置驱动（`PuppeteerDriver` 默认，`PlaywrightDriver` 功能对等，二选一）：

```python
from midscene import MidsceneWebAgent, PuppeteerDriver, PlaywrightDriver

# 有头模式 + 指定视口（Puppeteer）
agent = MidsceneWebAgent(
    "https://example.com",
    driver=PuppeteerDriver(headless=False, viewport={"width": 1440, "height": 900}),
)

# 连接已运行的 Chrome（chrome --remote-debugging-port=9222）
agent = MidsceneWebAgent(driver=PuppeteerDriver(cdp_endpoint="http://127.0.0.1:9222"))

# 改用 Playwright 驱动（首次使用自动安装 playwright + 下载 Chromium，用法与 Puppeteer 对等）
agent = MidsceneWebAgent(
    "https://example.com",
    driver=PlaywrightDriver(headless=False, viewport={"width": 1440, "height": 900}),
)
```

网页专有方法：`goto` / `back` / `forward` / `reload` / `current_url` / `current_title`、多标签（`new_tab` / `list_tabs` / `switch_tab` / `close_tab`）、`set_viewport`、`wait_for_selector` / `wait_for_navigation`、`run_script`、Cookie（`set_cookies` / `get_cookies` / `clear_cookies`）、`set_input_files`、`get_screenshot(full_page=...)`、`ai_hover` / `ai_right_click`，以及全部跨平台 `ai_*` 方法。

`PuppeteerDriver` / `PlaywrightDriver` 均可用 `dialog_action="accept"|"dismiss"` 配置原生对话框处理（默认 accept）。`PlaywrightDriver` 额外支持 `browser_type="chromium"|"firefox"|"webkit"`（默认 `chromium`），所需浏览器在首次使用时自动下载到 `<工程根>/midscene/browsers/`。

---

## pytest 插件

核心自动化不依赖 pytest。若要使用内置 fixture，请安装可选依赖：

```bash
pip install midscene[pytest]
```

安装后 pytest 会通过 entry-point **自动加载**本插件，无需额外配置。提供：

- `midscene_android_agent`（Android）
- `midscene_web_agent`（Web）

### 内置 fixture：`midscene_android_agent`

无需在 `conftest.py` 中自行声明 fixture，直接在测试函数参数中使用即可：

```python
# test_my_app.py
import pytest

@pytest.mark.device
def test_login(midscene_android_agent):
    midscene_android_agent.ai_action("点击登录按钮")
    midscene_android_agent.ai_input("用户名", "testuser")
    midscene_android_agent.ai_input("密码", "Test@123456")
    midscene_android_agent.ai_assert("登录成功，显示用户首页")
```

设备 ID 解析顺序：

| 优先级 | 来源 |
|--------|------|
| 1 | `--midscene-device` CLI 参数 |
| 2 | `MIDSCENE_DEVICE_ID` 环境变量 |
| 3 | `ANDROID_DEVICE_ID` 环境变量 |
| 4 | 自动选取第一台已连接设备 |

### 失败自动截图与报告

使用 `midscene_android_agent` / `midscene_web_agent` 的测试用例失败时，插件会自动：

1. 调用 `get_screenshot()` 将当前屏幕保存为 PNG。
2. 调用 `get_report_file()` 获取 Midscene HTML 报告路径。
3. 将上述路径附加到 pytest 报告的 sections（终端 `-v` 输出和 pytest-html 均可见）。

截图保存路径示例：

```
midscene/artifacts/tests__test_login__test_login.png
```

### 日志与报告位置

Midscene 的运行产物默认写在 `<工程根>/midscene/run/`（与缓存同处一个根目录）：

```
midscene/run/
├── log/                     # SDK 日志（ai-call.log / planning.log / task-runner.log …）
│   └── midscene_service.log # Node 服务自身日志（web 为 midscene_web_service.log）
└── report/                  # 每次会话一份 HTML 报告
```

Node 子进程的工作目录是缓存目录 `<工程根>/midscene/<platform>/node_service/`，因此库在启动服务时会默认注入 `MIDSCENE_RUN_DIR=<工程根>/midscene/run`。想换位置就设置该环境变量（绝对路径），例如：

```bash
MIDSCENE_RUN_DIR=D:/ci_output/midscene_run pytest -m device
```

报告也可以在代码里直接取：`agent.get_report_file()` 拿路径，`agent.get_report_html()` 拿 HTML 字符串（不落盘）。

### CLI 选项

```bash
# 指定设备
pytest --midscene-device emulator-5556 tests/ -m device

# 自定义截图保存目录
pytest --midscene-artifact-dir /tmp/ci_artifacts tests/ -m device
```

| 选项 | 默认值 | 说明 |
|------|--------|------|
| `--midscene-device` | 自动检测 | `midscene_android_agent` 使用的 Android 设备 ID |
| `--midscene-url` | 无 | `midscene_web_agent` 的起始页面 URL（或 `MIDSCENE_WEB_URL`） |
| `--midscene-headed` | 关闭 | `midscene_web_agent` 以有头模式启动浏览器 |
| `--midscene-artifact-dir` | `<工程根>/midscene/artifacts/` | 失败截图与报告的保存目录 |

`midscene_web_agent` 用法：

```python
def test_search(midscene_web_agent):
    midscene_web_agent.goto("https://example.com")
    midscene_web_agent.ai_action("点击更多信息链接")
    midscene_web_agent.ai_assert("页面已跳转")
```

---

## 配置

### MidsceneConfig

可以通过环境变量、`.env` 文件或代码直接传入配置：

```python
from midscene import MidsceneAndroidAgent, MidsceneConfig

# 方式一：从 .env / 环境变量自动读取（推荐）
agent = MidsceneAndroidAgent("emulator-5556")

# 方式二：代码直接传入
config = MidsceneConfig(
    base_url="https://ark.cn-beijing.volces.com/api/v3/",
    api_key="ark-your-api-key",
    model_name="doubao-seed-1-6-vision-250815",
    model_family="doubao-seed",
)
agent = MidsceneAndroidAgent("emulator-5556", config)
```

### 支持的模型家族

| `model_family` | 适用模型 | 示例 `model_name` |
|---|---|---|
| `openai` | OpenAI GPT 系列 | `gpt-4o` |
| `qwen` | 阿里通义千问 | `qwen-vl-max` |
| `doubao` | 字节豆包 | `doubao-vision-pro-32k` |
| `gemini` | Google Gemini | `gemini-2.0-flash` |
| `claude` | Anthropic Claude | `claude-opus-4-5` |

### 环境变量说明

| 变量 | 必填 | 说明 |
|------|------|------|
| `MIDSCENE_MODEL_BASE_URL` | ✅ | AI API 的 base URL |
| `MIDSCENE_MODEL_API_KEY` | ✅ | API Key |
| `MIDSCENE_MODEL_NAME` | ✅ | 模型名称 |
| `MIDSCENE_MODEL_FAMILY` | ❌ | 模型家族 |
| `MIDSCENE_BROWSERS_DIR` | ❌ | Web 浏览器安装目录，默认 `<工程根>/midscene/browsers` |

### 缓存配置（Cache）

Android / Web 均支持 Midscene 的规划与定位缓存，命中时可跳过重复的 AI 调用：

```python
from midscene import MidsceneAndroidAgent, MidsceneWebAgent

# Android：作为额外选项传入（snake_case 会自动透传给底层 AndroidAgent）
android_agent = MidsceneAndroidAgent(
    "emulator-5556",
    cache={"id": "my-android-cache", "strategy": "read-write"},
)

# Web：构造函数显式参数
web_agent = MidsceneWebAgent(
    "https://example.com",
    cache={"id": "my-web-cache", "strategy": "read-write"},
)

# read-only 策略下缓存不会自动落盘，需要显式调用
web_agent.flush_cache()
```

`cache.strategy` 支持 `"read-write"`（默认）、`"read-only"`、`"write-only"`；`cache.cacheDir` 可自定义缓存文件存放目录。未配置 `cache` 时调用 `flush_cache()` 是安全的空操作。

---

## API 参考

所有方法均为同步调用，内部通过 JSON-RPC 与 Node.js 微服务通信。

### 初始化与销毁

```python
agent = MidsceneAndroidAgent(device_id, config=None)
# device_id : ADB 设备 ID，如 "emulator-5556" 或 "192.168.1.100:5555"
# config    : MidsceneConfig 实例，可选，默认从环境变量读取

agent.destroy()        # 释放 session，进程退出时自动调用
agent.is_closed()      # 返回 True/False
```

### Auto Planning

```python
agent.ai_action(prompt: str) -> None
```

AI 自动规划并执行多步操作。适合描述复合目标：

```python
agent.ai_action("打开设置，找到蓝牙选项并开启")
agent.ai_action("滑动到页面底部，点击'加载更多'")
```

### Instant Actions — 精确单步操作

比 `ai_action` 更快、更稳定，适合已知元素的直接操作：

```python
agent.ai_tap(locate: str) -> None
# 点击元素
agent.ai_tap("屏幕右上角的关闭按钮")
agent.ai_tap("文字为'立即购买'的按钮")

agent.ai_input(locate: str, value: str) -> None
# 在指定输入框中输入文本（先清空再输入）
agent.ai_input("搜索框", "midscene python")

agent.ai_clear_input(locate: str) -> None
# 清空输入框内容
agent.ai_clear_input("用户名输入框")

agent.ai_scroll(
    locate: str = None,
    direction: str = "down",        # "up" | "down" | "left" | "right"
    scroll_type: str = None,
    distance: int = None,
) -> None
# 滚动操作
agent.ai_scroll("商品列表", direction="down", distance=3)

agent.ai_long_press(locate: str, duration: int = None) -> None
# 长按，duration 单位毫秒
agent.ai_long_press("消息列表第一条")

agent.ai_double_click(locate: str) -> None
# 双击
agent.ai_double_click("图片预览区域")

agent.ai_keyboard_press(key_name: str, locate: str = None) -> None
# 模拟按键，如 "Enter"、"Back"、"Home"
agent.ai_keyboard_press("Enter")
agent.ai_keyboard_press("Back")

agent.ai_pinch(
    direction: str,                 # "in"（缩小）| "out"（放大）
    locate: str = None,
    distance: int = None,
    duration: int = None,
) -> None
# 捏合/张开手势
agent.ai_pinch("out", locate="地图区域")
```

### Utility — 断言与数据提取

```python
agent.ai_assert(assertion: str) -> None
# AI 视觉断言，失败时抛出 AssertionError
agent.ai_assert("当前页面显示用户名 testuser")
agent.ai_assert("购物车商品数量为 3")

agent.ai_wait_for(assertion: str, timeout_ms: int = 15000) -> None
# 等待条件满足，超时抛出异常
agent.ai_wait_for("加载动画消失", timeout_ms=10000)
agent.ai_wait_for("弹窗出现", timeout_ms=5000)

agent.ai_query(data_demand) -> Any
# 从当前屏幕提取结构化数据
products = agent.ai_query({"name": "string", "price": "number", "in_stock": "boolean"})
title = agent.ai_query("页面标题文字")

agent.ai_ask(prompt: str) -> Any
# 自由问答，返回 AI 对当前屏幕的理解
answer = agent.ai_ask("当前页面的主要功能是什么？")

agent.ai_boolean(prompt: str) -> bool
# 返回布尔值
is_logged_in = agent.ai_boolean("用户是否已登录？")

agent.ai_number(prompt: str) -> Any
# 返回数字
count = agent.ai_number("购物车中的商品数量")

agent.ai_string(prompt: str) -> str
# 返回字符串
username = agent.ai_string("当前登录的用户名")

agent.ai_locate(locate_prompt: str) -> Any
# 定位元素，返回位置信息（坐标等）
pos = agent.ai_locate("确认按钮")
```

### 原生 ADB

```python
agent.run_adb_shell(command: str, timeout_ms: int = None) -> str
# 执行 adb shell 命令，返回输出文本；timeout_ms 单位为毫秒
output = agent.run_adb_shell("dumpsys activity top | grep 'ACTIVITY'")
output = agent.run_adb_shell("pm list packages | grep com.example", timeout_ms=5000)
```

### 可观测性

```python
# ai_action 返回 aiAct 的执行结果说明（SDK 未返回时为 None）
result = agent.ai_action("点击登录按钮")

agent.get_metrics()        # LLM 用量：token 数、调用次数、耗时，含 byIntent / byModel
agent.get_report_html()    # 报告 HTML 字符串（inline_screenshots=True 时内嵌截图）
agent.get_report_file()    # 报告文件路径
agent.get_action_space()   # 当前平台支持的动作清单

# 最近一次 ai_action 的逐步过程（规划 / 每个动作），失败时同样可取
for event in agent.get_progress_events():
    print(event["phase"], event["data"])
```

pytest 插件在用例失败时会把截图与报告 HTML 一并写入 `--midscene-artifact-dir`（默认 `<工程根>/midscene/artifacts/`）。

### 设备确定性信息（Android，不消耗 AI）

```python
agent.get_ui_tree()        # 当前界面 UI 树快照
agent.get_elements_info()  # 元素信息列表
agent.get_screen_info()    # 屏幕尺寸 / 密度 / 方向
```

---

## 异常处理

```python
from midscene import MidsceneRPCError

try:
    agent.ai_assert("某个不存在的条件")
except AssertionError as e:
    # AI 断言失败（pass=False），包含失败原因
    print(f"断言失败: {e}")

try:
    agent.ai_action("点击某个按钮")
except MidsceneRPCError as e:
    # Node.js 侧报错（如设备断开、ADB 错误）
    print(f"RPC 错误 [code={e.code}]: {e}")
```

| 异常 | 触发场景 |
|------|---------|
| `AssertionError` | `ai_assert()` 条件不满足 |
| `MidsceneRPCError` | Node.js 侧业务错误（ADB 断开、元素找不到等） |
| `MidsceneConfigError` | 必填配置缺失，或同一平台复用 Node 服务时传入了不同的 `MidsceneConfig` |
| `MidsceneSetupError` | Node 二进制缺失、npm install 失败等初始化问题 |
| `MidsceneNodeServiceError` | Node.js 服务启动失败或意外退出 |
| `MidsceneError` | 使用已 `destroy()` 的 Agent |

---

## 开发者指南

### 本地开发

```bash
git clone https://github.com/zypdominate/midscene-python
cd midscene_python

# 以可编辑方式安装（含 pytest 与开发工具）
pip install -e ".[dev]"

# 首次运行测试会自动下载 Node 到 <工程根>/midscene/node_runtime/
```

仅使用库：`pip install midscene`。需要内置 pytest fixture：`pip install midscene[pytest]`。

根目录 `pyproject.toml` 同时承载打包元数据与 ruff / pytest / mypy 配置，并把 `src` 加入 `pythonpath`，因此在根目录直接执行 `pytest` / `ruff check .` / `mypy` 即可。

### 运行测试

```bash
# 全部非真机/非浏览器测试（首次需联网下载 Node + npm 依赖）
pytest -m "not device and not web" -v

# 需要真实 Android 设备的测试（需配置好 .env 并连接设备）
pytest tests/ -m device -v -s

# 需要真实浏览器 + AI Key 的网页测试
pytest tests/ -m web -v -s
```

### 构建与发布

```bash
# 一次性准备：安装开发依赖（build / twine 声明在 [dev] extra 里，不装就没有）
uv pip install -e ".[dev]"          # 或 pip install -e ".[dev]"

# 构建 py3-none-any wheel + sdist（产物在 dist/）
python tools/build_wheel.py --clean
twine check dist/*                   # 校验元数据

# 上传前检查：只检查并列出 dist/ 产物，不上传
python tools/upload_pypi.py --dry-run

# 正式上传 PyPI
python tools/upload_pypi.py --require-all --yes
```

wheel 不内置 Node.js，只携带两个平台的 Node 服务源码（`package.json` + `service.js`），用户首次运行时自动下载 Node 并按需 `npm install`。完整步骤见 [RELEASE_GUIDE.md](RELEASE_GUIDE.md)。

### 项目结构

```
src/midscene/
├── __init__.py            # 顶层导出（MidsceneAndroidAgent / MidsceneWebAgent / 驱动 / 异常 …）
├── config.py              # MidsceneConfig（环境变量 / .env 支持）
├── exceptions.py          # 公开异常体系
├── base_agent.py          # BaseAgent：跨平台 ai_* 方法 + RPC 通道
├── agent_android.py       # MidsceneAndroidAgent(BaseAgent) + 设备/系统方法
├── agent_web.py           # MidsceneWebAgent(BaseAgent) + 网页导航/等待/脚本执行
├── drivers.py             # PuppeteerDriver / PlaywrightDriver
├── node_runtime.py        # Node/npm 下载、缓存失效判定、npm install、浏览器探测与安装、ServiceSpec
├── node_service.py        # NodeService（子进程 + JSON-RPC）与进程级注册表
├── pytest_plugin.py       # pytest11 入口：fixture + 失败截图/报告
├── py.typed
└── node_services/         # Node 侧服务源码（非公共 API）
    ├── android/             # package.json(@midscene/android) + service.js
    └── web/                 # package.json(@midscene/web + puppeteer + playwright) + service.js

# 运行时缓存（不在 pip 包内，android/web 共享 Node 运行时）：
# <工程根>/midscene/node_runtime/          ← Node + npm
# <工程根>/midscene/android/node_service/  ← npm install @midscene/android
# <工程根>/midscene/web/node_service/      ← npm install @midscene/web + puppeteer
# <工程根>/midscene/browsers/              ← Web 浏览器（puppeteer/ + playwright/），可用 MIDSCENE_BROWSERS_DIR 改位置

tests/                     # Android + Web 测试集中在根目录
tools/
├── build_wheel.py         # 构建 py3-none-any wheel + sdist
├── fetch_node_binaries.py # 预下载 Node 运行时到 <工程根>/midscene/node_runtime/
└── upload_pypi.py         # 检查 dist/ 并上传 PyPI
```

---

## License

MIT
