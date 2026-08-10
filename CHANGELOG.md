# 更新日志

本项目遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 格式，
并采用 [语义化版本](https://semver.org/lang/zh-CN/)。

## [Unreleased]

### 新增

- **Cache 配置透传**：`MidsceneAndroidAgent(..., cache={"id": ..., "strategy": ...})` 与 `MidsceneWebAgent(..., cache={...})` 支持传入 Midscene 缓存配置；新增 `BaseAgent.flush_cache()`（跨平台共享），对应 Node 侧 `flushCache` RPC。未配置 `cache` 时调用 `flush_cache()` 是安全的空操作。
- **真正的 PlaywrightDriver**：`from midscene import PlaywrightDriver` 现已是完整实现（不再是占位），功能对齐 `PuppeteerDriver`（导航、多标签、Cookie、文件上传、截图、对话框、`cdp_endpoint` 连接），新增 `browser_type="chromium"|"firefox"|"webkit"`（默认 `chromium`，随 `npm install` 自动下载）。`web/service.js` 新增 `puppeteerOps` / `playwrightOps` 适配层，收敛两个驱动在标签页归属、Cookie、上传、截图编码、视口设置上的 API 差异。
- **Node 依赖新增**：`web/package.json` 增加 `playwright`、`@playwright/browser-chromium`（自动下载 Chromium）、`@playwright/test`（`@midscene/web/playwright` 入口静态依赖，虽为可选 peer 但需要显式安装才能 `require` 成功）。

### 变更

- **Node 依赖版本升级**：`@midscene/android` 1.10.8 → 1.10.10；`@midscene/web` 1.8.7 → 1.10.10；`puppeteer` 23.11.1 → 24.43.1（止步于 24.x：puppeteer 25 起改为纯 ESM 且移除 `page.cookies()` / `page.deleteCookie()`，会破坏 `service.js` 现有的 `require()` 引入方式与 Cookie RPC 处理，需要专项适配后再评估）。
- **代码风格修复**：`src/midscene/config.py` 两处函数签名移除多余的字符串前向引用类型注解（`ruff` UP037，文件已声明 `from __future__ import annotations` 无需加引号）；`tests/test_web_service.py` import 分组修正（`ruff` I001）。

## [0.1.5] - 2026-07-12

### 变更

- **移除 `MidsceneAgent` 兼容别名**：公开入口仅保留 `MidsceneAndroidAgent` 与 `MidsceneWebAgent`。
- **配置加载去重**：`MidsceneConfig` 的 `.env` 扫描改为按 cwd 缓存，同一 cwd 不再重复 `find_dotenv()`；并提取环境变量读取 helper，减少 `__post_init__` 重复代码。
- **Node 服务职责拆分**：`NodeServiceManager` 拆出进程生命周期与 RPC client 内部层，注册表、进程控制、HTTP/RPC 逻辑边界更清晰。
- **Windows 缓存同步兜底**：Node 服务源码同步在遇到只读/占用文件时先尝试移除再复制，提高缓存更新的鲁棒性。
- **版本读取收窄**：`midscene.__version__` 仅在包元数据缺失时回退到 `dev`，不再吞掉其它导入异常。
- **公开 API 清理**：顶层导出仅保留正式入口，README / 测试同步移除 `MidsceneAgent` 旧入口与兼容说明。

## [0.1.4] - 2026-07-11

### 新增

- **Web 工程能力（迭代 B）**：`set_cookies` / `get_cookies` / `clear_cookies`；`set_input_files(selector, paths)`；`BaseAgent.get_screenshot(full_page=True)`（Web 整页截图，Android 忽略该参数）；`PuppeteerDriver(dialog_action="accept"|"dismiss")` 配置原生对话框处理。

### 变更

- **pytest 改为可选依赖**：核心包不再强制安装 `pytest`；使用内置 fixture 时请 `pip install midscene[pytest]`。开发安装 `pip install -e ".[dev]"` 仍包含 pytest。

## [0.1.3] - 2026-07-11

### 变更

- **公开 API 收窄**：顶层 ``__all__`` 仅保留 Agent / Config / 异常 / `PuppeteerDriver` / `WebDriver`；`BaseAgent`、`NodeServiceManager`、`ServiceSpec`、占位 Driver 等请从子模块导入（内部实现，可能变动）。
- **pytest fixture 对称命名**：新增推荐名 `midscene_android_agent`；`midscene_agent` 保留为兼容别名。
- **占位 Driver**：`PlaywrightDriver` / `BridgeDriver` 构造时即抛出 `NotImplementedError`（不再从顶层 `__all__` 导出）。
- **弃用时间表**：`MidsceneAgent` 别名计划在 **0.3.0** 移除。
- **Android instant options**：`service.js` 的 instant action handler 现透传 `deepLocate` / `xpath` / `cacheable`，与 Web 及 `BaseAgent._pack_instant_options` 对齐。
- **贡献与工具文档**：更新 `CONTRIBUTING.md`；新增 `RELEASE_GUIDE.md`；修复 `tools/fetch_node_binaries.py`（改用 `midscene._internal.node_bootstrap`，下载到 `~/.midscene/node_runtime/`）。

## [0.1.2] - 2026-07-08

### 修复

- **`NodeServiceManager.get` 配置冲突**：同一平台已缓存的管理器若再次传入不同 `MidsceneConfig`，不再静默忽略，改为抛出 `MidsceneConfigError`（需 `NodeServiceManager.reset(...)` 或重启进程后才能换 Key）。
- README：纠正「Node.js 已内置于 wheel」的表述；补充 `.gitignore` 对 `.env` / `.env.*` 的忽略规则。

## [0.1.1] - 2026-07-07

### 新增

- **Web 能力扩展**：`wait_for_selector` / `wait_for_navigation` / `run_script`；`switch_tab` 支持按 URL 匹配；`ai_right_click`；导航与多标签（`back` / `forward` / `reload` / `current_url` / `current_title` / `list_tabs` / `close_tab`）；instant action 支持 `deep_locate` / `xpath` / `cacheable` 透传；`PuppeteerDriver` 扩展启动参数（`slow_mo`、`executable_path`、`args`、`user_agent`、`locale` 等）。

### 变更

- **Node 服务源码目录**：`_node_driver/android/service`、`_node_driver/web/service` 上移至 `_node_driver/android`、`_node_driver/web`（`package.json` + `service.js` 与平台目录同级）。
- **Android 入口重命名（破坏性）**：`MidsceneAgent` 更名为 **`MidsceneAndroidAgent`**，与 `MidsceneWebAgent` 对称。旧名 `MidsceneAgent` 仍可作为弃用别名导入，实例化时会发出 `DeprecationWarning`。

## [0.1.0] - 2026-06-28

首个以 **`midscene`** 名义发布到 PyPI 的版本：Android 与 Web 自动化合并为单一包，内部按模块划分，同时新增网页自动化能力。

### 新增

- **网页自动化**：`MidsceneWebAgent(BaseAgent)`，支持 `goto` / `new_tab` / `set_viewport` / `ai_hover` 及全部跨平台 `ai_*` 方法。
- **Web 驱动抽象**（`drivers.py`）：默认 `PuppeteerDriver`（`@midscene/web` + puppeteer）；`PlaywrightDriver` / `BridgeDriver` 占位预留。
- **共享底层模块**（`src/midscene/` 扁平布局）：`BaseAgent`、`ServiceSpec` 参数化运行时、进程级多实例 `NodeServiceManager`、pytest 共享支持（`_pytest_support`）。
- **pytest 插件扩展**：合并为单一入口 `midscene._pytest_plugin`，新增 `midscene_web_agent` fixture 及 `--midscene-url` / `--midscene-headed` CLI 选项。
- 单 wheel 同时打包 Android / Web 两套 Node 服务源码（`_node_driver/android/service`、`_node_driver/web/service`），npm 依赖仍按平台懒安装。

### 变更

- **包名与导入路径（破坏性）**：PyPI 包名由 `midscene-android` 改为 **`midscene`**（`pip install midscene`，`import midscene`）；`from midscene_android import ...` 不再可用。
- **运行时缓存目录**：由 `~/.midscene_android/` 统一迁移至 `~/.midscene/`（`node_runtime/` 共享，`android/` / `web/` 各自 `node_service/`）。
- **`NodeServiceManager`**：由全局单例改为按 `ServiceSpec.name` 键控的多实例注册表，Android 与 Web 可并存、互不干扰。
- 构建/发布脚本（`build_wheel.py` / `upload_pypi.py`）回归单包；CI 合并为单 `test` 矩阵 + `build` 任务，缓存路径更新为 `~/.midscene`。
- 移除 monorepo 结构（`packages/midscene-core` / `midscene-android` / `midscene-web`）及 Android 兼容 shim 模块。

### 修复

- **`.env` 加载路径**：`MidsceneConfig` 改用 `find_dotenv(usecwd=True)` 从业务工程工作目录向上查找 `.env`，修复 pip 安装后在 pytest 等场景下配置变量读不到的问题（裸 `load_dotenv()` 会从 `site-packages/midscene/` 向上搜索）。
- 创建 `MidsceneConfig` 时按当前 cwd 重新加载 `.env`，避免仅在 `import midscene` 时加载失败。

### 文档

- README 更新为单包说明，补充 Web 自动化用法、pytest 双 fixture 及 `src/midscene/` 项目结构。
- CHANGELOG 记录包合并与 Web 新特性。

## [0.0.4] - 2026-06-20

### 新增

- `MidsceneConfigError` 异常类型，并通过包顶层导出。
- 打包类型标记 `py.typed`（PEP 561），消费者可获得类型提示。
- `LICENSE`（MIT）文件，并在 `pyproject.toml` 中通过文件引用声明。
- `CONTRIBUTING.md` 贡献指南。
- PyPI 包上传脚本（`tools/upload_pypi.py`）。
- 构建临时文件自动清理功能。

### 变更

- 异常处理与配置验证机制重构：配置类校验逻辑集中化，错误语义更清晰。
- 测试模块导入路径调整，与 `src/` 布局保持一致。
- 项目配置与依赖管理更新（`pyproject.toml`、开发工具链）。
- 代码格式化（`ruff format`）。

### 修复

- **stdout 管道死锁**：Node 服务的 stdout 现在会被独立线程持续消费，避免长会话中
  `console.log` 写满管道导致 Node 进程阻塞。
- **RPC 传输层异常包装**：`NodeServiceManager.rpc` 不再裸泄露 `requests` 异常，统一包装为
  `MidsceneNodeServiceError`；当 Node 进程崩溃时自动重启一次并重试。
- **配置异常语义**：缺少必填环境变量时抛出新的 `MidsceneConfigError`（继承自
  `MidsceneSetupError`），不再抛 `OSError`。
- `runtime.py` 移除了 `NPM_DONE_FLAG` / `VERSION_FILE` 的重复定义。
- Node 服务：`ping` 返回的版本号改为从 `package.json` 读取；设备日志使用 `JSON.stringify`；
  日志文件新增 5MB 大小上限并自动轮转。

### 文档

- 添加 `RELEASE_GUIDE.md` 发布指南，说明运行时 Node Bootstrap 设计。
- 更新 README 文档注释与说明。

## [0.0.3] - 2026-06-16

首个发布到 PyPI 的版本：通过 Midscene.js 将 AI 驱动的 Android 自动化能力桥接到 Python。

### 新增

- **运行时 Node Bootstrap**（`node_bootstrap` 模块）：首次运行时从 nodejs.org 自动下载
  Node.js 与 npm，无需用户预装 Node 环境。
- `build_wheel.py` 构建纯 Python wheel，分发包不再捆绑 Node 二进制，显著减小体积。
- `tests/conftest.py`：测试前自动预下载 Node.js 运行时。
- `fetch_node_binaries.py` 复用 bootstrap 下载逻辑，供开发环境使用。

### 变更

- 项目模块迁移至 `src/midscene_android/` 标准布局。
- Node.js 服务源码目录由 `js` 重命名为 `service`。
- Node.js 运行时环境与依赖管理重构（`_node_driver` → `_runtime` 目录结构）。
- 统一模块导入路径。
- 源码包格式由 `.tar` 改为 `.tar.gz`（`MANIFEST.in` 排除 Node 二进制）。
- RPC 调用逻辑统一到 `NodeServiceManager._rpc` 方法，`MidsceneAgent` 初始化与清理逻辑简化。

### 文档

- 更新 AI 模型配置示例与 README 说明。

## [0.0.2] - 2026-06-03

版本号重置后的内部里程碑（2025-05-27 ~ 2026-06-03），聚焦核心能力稳定与测试完善。

### 新增

- `MidsceneAgent` 支持上下文管理器（`with` 语句），退出时自动清理会话。
- 改进 ADB 命令处理逻辑。
- 优化环境变量加载（`python-dotenv`）。
- 支持可选设备 ID，新增设备控制功能（导航、应用管理、截图、YAML 执行、报告获取）。
- 增强 Android 设备服务：内置日志、`getConnectedDevices`、AI 操作上下文支持。
- 集成测试配置改为环境变量读取，简化测试维护。

### 变更

- 版本号重置为 `0.0.2`，为 PyPI 首发做准备。
- `NodeServiceManager` 接管全部 RPC 调用，`MidsceneAgent` 职责进一步精简。
- 重构 Android 集成测试用例。

### 修复

- `MidsceneError` 错误处理逻辑修正。
- `aiScroll` 滚动操作修复。
- `aiScroll`、`aiPinch` 参数处理：新增 `cleanOptions` 过滤 `null`/`undefined`，
  防止 Agent 参数校验失败。
- `aiInput` 参数传递错误（`text` → `value`）。
- Android 设备连接检测逻辑修复。
- 集成测试用例修复。

### 文档

- 更新滚动功能（`aiScroll`）文档说明。

## [0.0.1] - 2025-05-20

项目初始版本。

### 新增

- **核心架构**：Python 通过 JSON-RPC 2.0 与 Node.js 微服务通信，桥接 Midscene.js
  Android 自动化能力。
- `MidsceneAgent`：AI 驱动操作（`ai_action`、`ai_query`、`ai_assert` 等）的 Python 入口。
- `NodeServiceManager`：Node.js 子进程生命周期管理（单例、自动启动、退出清理）。
- Node.js 服务（`service.js`）：ADB 路径解析、设备连接、AI 操作代理。
- 缓存版本管理机制：Node 依赖变更时自动触发 `npm install`。
- 构建脚本与跨平台 wheel 构建支持（`build_wheel.py`）。
- 模型配置环境变量（`MIDSCENE_MODEL_*`）。
- 完整集成测试套件（`NodeServiceManager`、`MidsceneAgent` 真实 HTTP 通信）。

### 变更

- 移除 Mixin 模式，改为直接使用 `Agent` 类。
- 重构 AI 操作方法命名与参数配置。
- 简化配置类与 Node.js 服务 Android 设备管理逻辑。
- Node.js 服务管理模块结构重构（`node_service.py`、`runtime.py`）。
- 优化 Agent 会话管理与错误处理。
