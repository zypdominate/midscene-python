# midscene 工程说明

`midscene` 是一个 Python 包，将 [Midscene.js](https://github.com/web-infra-dev/midscene) 的 Android 与 Web 自动化能力桥接到 Python 测试体系。用户通过 `MidsceneAndroidAgent` 或 `MidsceneWebAgent` 调用能力，无需自行维护底层 Node 服务代码。

PyPI：

- https://pypi.org/project/midscene/

安装：

```bash
pip install midscene
```

源码：

- https://github.com/zypdominate/midscene-python
- https://gitee.com/zypdominate/midscene-python

---

## 背景与目标

UI 自动化通常依赖 resource-id、xpath 等固定选择器，页面变更后脚本维护成本较高。Midscene 提供基于视觉模型和自然语言的自动化能力，但核心实现位于 Node 生态。

本项目的目标：

- 在 Python / pytest 测试体系中接入 Midscene 的 Android 与 Web 能力
- 提供同步 Python API，贴近测试代码写法
- 用户无需预装 Node.js；首次运行时自动准备运行时环境
- 覆盖安装、缓存、异常处理、测试与发布等工程环节

---

## 架构

```mermaid
flowchart TD
    PyTest[Python Test] --> AndroidAgent[MidsceneAndroidAgent]
    PyTest --> WebAgent[MidsceneWebAgent]
    AndroidAgent --> Rpc[JSON-RPC Local Loopback]
    WebAgent --> Rpc
    Rpc --> NodeSvc[NodeServiceManager]
    NodeSvc --> ServiceJs[service.js]
    ServiceJs --> AndroidMidscene["@midscene/android"]
    ServiceJs --> WebMidscene["@midscene/web"]
    ServiceJs --> ADB[ADB]
    ServiceJs --> Puppeteer[Puppeteer]
    ADB --> Device[Android Device]
    Puppeteer --> Browser[Chromium / Browser]
```

**组件职责：**

| 组件 | 职责 |
| --- | --- |
| `MidsceneAndroidAgent` | Python 侧 Android API 入口，提供 AI 操作与设备控制能力 |
| `MidsceneWebAgent` | Python 侧 Web API 入口，提供页面导航、多标签、Cookie、文件上传等能力 |
| `NodeService` | Node 子进程生命周期与 RPC 调度（进程级注册表在 `node_service` 模块） |
| `service.js` | Node 微服务，代理 Midscene Android / Web 能力 |
| `node_runtime` | 首次运行时下载 Node/npm、判定缓存失效、执行 npm install |

**设计选择：**

- Python 不重写 Midscene 能力，通过本地 JSON-RPC 桥接 Node 服务
- 同平台多个 Agent 共享同一 Node 进程，通过 `sessionId` 隔离
- Android 与 Web 分别拥有独立的 Node 服务与缓存命名空间
- Python 进程退出时，Node 子进程由 `atexit` 自动清理

---

## API 设计

API 按测试场景分层，而非直接暴露底层 RPC 方法：

| 类型 | 方法 | 适用场景 |
| --- | --- | --- |
| 复合操作 | `ai_action()` | 描述多步业务目标 |
| 单步操作 | `ai_tap()`、`ai_input()`、`ai_scroll()` | 关键路径的稳定步骤 |
| 断言与查询 | `ai_assert()`、`ai_query()`、`ai_boolean()` | 基于 UI 语义的验证 |
| 设备控制 | `launch_app()`、`get_screenshot()`、`run_adb_shell()` 等 | 应用管理与调试 |
| Web 专有 | `goto()`、`back()`、`switch_tab()`、`set_input_files()` 等 | 浏览器控制 |

**基本用法：**

```python
from midscene import MidsceneAndroidAgent

with MidsceneAndroidAgent("emulator-5556") as agent:
    agent.ai_tap("登录按钮")
    agent.ai_input("用户名输入框", "testuser")
    agent.ai_assert("当前页面是用户首页")
```

**pytest 集成：**

```python
import pytest
from midscene import MidsceneAndroidAgent


@pytest.fixture
def agent():
    ag = MidsceneAndroidAgent("emulator-5556")
    yield ag
    ag.destroy()


def test_login(agent: MidsceneAndroidAgent):
    agent.ai_input("用户名输入框", "testuser")
    agent.ai_tap("登录按钮")
    agent.ai_assert("登录成功，显示用户首页")
```

配置通过环境变量或 `.env` 提供（`MIDSCENE_MODEL_BASE_URL`、`MIDSCENE_MODEL_API_KEY`、`MIDSCENE_MODEL_NAME` 等），由 `MidsceneConfig` 统一加载与校验。

---

## 运行时 Node Bootstrap

早期方案将 Node 二进制与 npm 打入 wheel，但受 PyPI 体积限制及多平台维护成本影响，改为运行时自举：

1. `pip install midscene`，包内仅含 Python 代码与 `service.js` 源码
2. 首次调用 `MidsceneAndroidAgent` / `MidsceneWebAgent` 时触发 `node_bootstrap.ensure_node_runtime()`
3. 检查 `~/.midscene/node_runtime/` 缓存，缺失则从 nodejs.org 下载
4. 执行平台对应的 `npm install` 到 `~/.midscene/android/node_service/` 或 `~/.midscene/web/node_service/`
5. 启动 Node RPC 服务，后续运行复用缓存

版本变更时通过缓存元数据触发依赖重装。

---

## 可靠性

| 问题 | 处理方式 |
| --- | --- |
| 配置缺失 | `MidsceneConfigError`，明确提示缺少的环境变量 |
| RPC 传输错误 | 统一包装为 `MidsceneNodeServiceError`，不裸抛 `requests` 异常 |
| Node 进程崩溃 | 自动重启一次并重试 |
| stdout 管道阻塞 | 独立线程持续消费 Node 子进程 stdout，避免长会话卡死 |
| 缓存文件占用 | 同步缓存时先尝试恢复可写再重试 |

---

## 测试分层

测试按依赖程度分为三层，避免全部用例依赖真实设备：

| 层级 | 内容 | 是否需要设备 |
| --- | --- | --- |
| Level 1 | 缓存、版本管理、bootstrap 逻辑 | 否 |
| Level 2 | Node 服务启动、Agent 初始化、RPC 链路 | 否 |
| Level 3 | 完整 AI 操作 | 是（`pytest.mark.device` / `pytest.mark.web`） |

CI 默认执行 `-m "not device and not web"`，仅跑 Level 1 和 Level 2。

---

## 项目结构（核心模块）

```text
src/midscene/
├── __init__.py        # 顶层导出：MidsceneAndroidAgent / MidsceneWebAgent / Config / 异常
├── agent_android.py   # Android 侧 API 入口
├── agent_web.py      # Web 侧 API 入口
├── base_agent.py     # 跨平台共享的 AI 操作接口 + RPC 通道
├── config.py         # 配置加载与校验
├── drivers.py        # Web 驱动（Protocol + 三个实现）
├── node_service.py   # Node 子进程与 JSON-RPC 调度
├── node_runtime.py   # Node/npm 下载、缓存失效判定与 npm install
├── pytest_plugin.py  # pytest11 入口：fixture + 失败截图/报告
└── node_services/
    ├── android/       # package.json + service.js
    └── web/           # package.json + service.js
```

---

## 总结

`midscene` 是一个 Python / Node 混合桥接工程：Python 侧提供测试友好的同步 API，Node 侧复用 Midscene.js 能力，运行时 bootstrap 解决 Node 环境分发问题。主要工程工作集中在 RPC 通信、缓存管理、异常语义、测试分层与 PyPI 发布链路。
