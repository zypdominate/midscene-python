# AGENTS.md

本文件为在本仓库中工作的 AI 编码代理（Claude Code / Cursor / WorkBuddy 等）提供上下文与约束。

## 项目是什么

`midscene` 把 [Midscene.js](https://github.com/web-infra-dev/midscene) 的 AI 驱动 UI 自动化能力桥接进 Python 测试框架。

```
Python 测试代码 → Agent（同步 API）
   └─ JSON-RPC 2.0 over HTTP（127.0.0.1，端口由 OS 分配）
        └─ Node 微服务（进程级单例，按平台一个子进程，多 sessionId 隔离）
             ├─ android: @midscene/android → ADB → 设备/模拟器
             └─ web:    @midscene/web → Puppeteer / Playwright → 浏览器
```

Python 侧**没有**任何 AI 或设备逻辑，全部是 RPC 转发与参数打包；真实能力在 `node_services/*/service.js` 里调用 Midscene.js SDK。

## 目录与文件职责

```
src/midscene/
├── __init__.py          公共 API（__all__）与 __version__
├── base_agent.py        BaseAgent：跨平台 ai_* 方法 + pack_aliases + 三张别名表
├── agent_android.py     MidsceneAndroidAgent / UIObserver / 设备选项别名表 / 设备列举
├── agent_web.py         MidsceneWebAgent：导航、Cookie、上传、多标签
├── drivers.py           WebDriver(Protocol) + Puppeteer / Playwright / Bridge 驱动
├── config.py            MidsceneConfig + .env 加载
├── exceptions.py        MidsceneError 及其子类
├── node_runtime.py      内置 Node/npm 下载、service 缓存同步、npm install、失效判定
├── node_service.py      NodeService（子进程 + JSON-RPC）+ get_service/reset_service
├── pytest_plugin.py     pytest11 插件：fixture、CLI 选项、失败自动截图
└── node_services/
    ├── android/{package.json,service.js}
    └── web/{package.json,service.js}

tests/   conftest.py + test_node_service / test_agent_integration / test_web_service / test_example_integration
tools/   build_wheel.py / fetch_node_binaries.py / upload_pypi.py
```

## 常用命令

```bash
pip install -e ".[dev]"                                # 开发环境（含 ruff/mypy/build/twine）
ruff check .                                            # CI 门槛
mypy                                                    # CI 仅提示（continue-on-error）
pytest tests/ -m "not device and not web" -v            # CI 跑的子集，无需设备/浏览器
pytest tests/ -m device -v -s                           # Android 真机（需 ADB + AI Key）
pytest tests/ -m web -v -s                              # 浏览器（需 Chromium + AI Key）
python tools/build_wheel.py --clean && twine check dist/*   # 构建校验（CI build job）
```

首次运行会联网下载 Node 到 `~/.midscene/node_runtime/` 并按需 `npm install`（约 1–2 分钟）。

## 环境变量

必填（`MidsceneConfig` 缺失即抛 `MidsceneConfigError`）：`MIDSCENE_MODEL_BASE_URL`、`MIDSCENE_MODEL_API_KEY`、`MIDSCENE_MODEL_NAME`；`MIDSCENE_MODEL_FAMILY` 默认 `openai`；`MIDSCENE_AI_ACTION_CONTEXT` 可选。

其他：`MIDSCENE_NODE_VERSION`（默认 `22.12.0`）、`MIDSCENE_DEVICE_ID` / `ANDROID_DEVICE_ID`、`MIDSCENE_WEB_URL`、`PUPPETEER_SKIP_DOWNLOAD`（CI 设为 `true`）。

`.env` 用 `find_dotenv(usecwd=True)` 向上查找且 `override=False`。**绝不要提交 `.env` 或任何密钥**（历史上曾误入 Git 历史，若发现泄露请先轮换 Key）。

## 必须遵守的约定

1. **只用内置 Node。** 所有 Node 子进程必须走 `node_runtime.get_node_bin()` + `make_node_env()`（把内置 node 的 bin 目录置顶 PATH），禁止依赖系统 PATH 中的 `node`/`npm`。
2. **`None` 不能过 RPC 边界。** JSON `null` 会被 Node 侧 zod 的 `.optional()` 拒绝。过滤发生在三层，**不要只删一层**：Python `pack_aliases`（打包时）、`NodeService._post`（传输边界）、JS `cleanOptions`（消费端）。
3. **参数改名只有一套实现。** Python snake_case → RPC camelCase 统一走 `base_agent.pack_aliases()`；新增可选项时把键加进对应别名表（`INSTANT_OPTION_ALIASES` / `AI_ACT_OPTION_ALIASES` / `DEVICE_OPTION_ALIASES` / `AGENT_OPTION_ALIASES`），不要另写循环或新的打包函数。
4. **新增一个 RPC 方法要三处同步**：Python Agent 方法 → `service.js` 的 `handlers` → 需要时的 JS 白名单（`extractInstantOptions` / `extractAiActOptions` / `DEVICE_OPTION_KEYS` / `AGENT_OPTION_KEYS`）。JS 白名单与 Python 别名表必须保持对齐，改一处记得改另一处。
5. **service.js 与 package.json 的改动后果不同。** 改 `service.js` 只会按内容同步到 `~/.midscene/<platform>/node_service/`（不重装依赖）；改 `package.json` 会触发 `npm install`，并且 CI 的缓存 key 依赖 `hashFiles('src/midscene/node_services/**/package.json')`。因此**升级依赖版本时必须同步确认 Python 侧参数名仍与新 SDK 一致**。
6. **不要为封装而封装。** 命名与结构上：模块级/跨模块使用的名字不加 `_` 前缀（仅实例私有属性保留 `_`）；保持模块扁平；同一算法只保留一份实现。2 行、3 个以上调用点、且有语义名字的薄封装是合理的；重复三份的“工具函数”不是。
7. **Node 服务是进程级单例。** 同一平台复用同一子进程，模型配置在启动时注入；`get_service()` 遇到不同 `MidsceneConfig` 会 fail-loud 抛错，换配置需先 `reset_service(name)`。不要为了让测试通过而静默忽略这个冲突。
8. **子进程管道必须 drain。** 就绪握手靠 stdout 的 `MIDSCENE_SERVICE_READY:{port}`；stderr 必须在等就绪之前就开始消费，stdout 在握手后也要持续消费，否则管道写满会卡死 Node。
9. **Python 版本与 CI 保持一致。** `requires-python >=3.13`，CI 矩阵 `3.13 / 3.14`，lint/type/build 用 `3.13`，ruff `target-version = py313`，mypy `python_version = 3.13`。改动任一处要同步其余（`ubuntu-latest` 已是 Ubuntu 26.04，没有 3.9–3.12 构建）。
10. **版本锁定有原因。** Puppeteer 固定 `24.43.1`（25/26 为纯 ESM 且 Cookie API 变化）；Playwright `1.66.0`；`@midscene/android`、`@midscene/web` 均为 `1.20.1`。升级前先在真机/真浏览器验证，不要只看安装成功。

## 测试约定

- 标记：`device`（需 ADB 设备 + AI Key）、`web`（需浏览器 + AI Key），定义在 `pyproject.toml` 的 `markers`。
- CI 只跑 `-m "not device and not web"`，并用占位模型配置（`ci-dummy-*`）+ `PUPPETEER_SKIP_DOWNLOAD=true`。新增测试若需要设备或浏览器，**必须**打标记，否则会打挂 CI。
- 本地跑 web 测试前需装好浏览器，否则报 `Could not find Chrome (ver. ...)`：
  ```bash
  npx puppeteer browsers install chrome
  npx playwright install chromium
  ```
- 测试隔离用 `reset_service(SPEC.name)`；`tests/conftest.py` 的 session fixture 会预热 Node 运行时。

## 已知缺口（改动前先看）

- `BridgeDriver` 在 Python 侧有实现，但 `node_services/web/service.js` 的 bridge 分支仍是占位 → `tests/test_web_service.py::TestDriverConstruction::test_bridge_driver_raises_on_construct` 长期失败。
- `run_adb_shell` 刻意绕开 `agent.runAdbShell()`，改用 `session.device.getAdb()` + `adb.shell(command, {outputFormat: EXEC_OUTPUT_FORMAT.FULL})`：只有非零退出码才抛错，stderr 原样返回（Midscene 的 agent 级封装只要 stderr 非空就抛错，会误杀 `am start` 这类正常命令）。不要“简化”回 agent 级调用。
- `pyproject.toml` 的 `dependencies` 含 `pytest>=9.0.3`（基础依赖），而 `pytest` extra 是 `>=8.4.2`——有意为之，改动前先确认意图。

## 改动自检清单

- [ ] 是否新增了跨模块的 `_xxx` 名字或重复实现？（应为否）
- [ ] 新参数是否同时更新了 Python 别名表与 JS 白名单？
- [ ] 是否可能把 `None`/`null` 传过 RPC？
- [ ] 是否引入了对系统 `node`/`npm` 的依赖？
- [ ] 新测试是否正确打了 `device` / `web` 标记？
- [ ] 依赖版本、Python 版本相关改动是否与 `pyproject.toml`、CI 矩阵一致？
- [ ] 是否误改了 `.env` 或提交了密钥？
