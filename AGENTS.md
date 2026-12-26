# AGENTS.md

本文件为在本仓库中工作的 AI 编码代理提供上下文与约束。

## 项目是什么

`midscene` 把 [Midscene.js](https://github.com/web-infra-dev/midscene) 的 AI 驱动 UI 自动化能力桥接进 Python 测试框架。

```
Python 测试代码 → Agent（同步 API）
   └─ JSON-RPC 2.0 over HTTP（127.0.0.1，端口由 OS 分配）
        └─ Node 微服务（进程级单例，按平台一个子进程，多 sessionId 隔离）
             ├─ android: @midscene/android → ADB → 设备/模拟器
             └─ web:    @midscene/web → Puppeteer / Playwright → 浏览器
```

Python 侧只做 RPC 转发与参数打包；真实能力在 `node_services/*/service.js` 里调用 Midscene.js SDK。

## 目录与文件职责

```
src/midscene/
├── __init__.py          公共 API（__all__）与 __version__
├── base_agent.py        BaseAgent：跨平台 ai_* 方法 + pack_aliases + 别名表
├── agent_android.py     MidsceneAndroidAgent / UIObserver / 设备选项别名表 / 设备列举
├── agent_web.py         MidsceneWebAgent：导航、Cookie、上传、多标签
├── drivers.py           WebDriver(Protocol) + Puppeteer / Playwright 驱动
├── config.py            MidsceneConfig + .env 加载
├── exceptions.py        MidsceneError 及其子类
├── node_runtime.py      内置 Node/npm 下载、service 缓存同步、npm install、失效判定
├── node_service.py      NodeService（子进程 + JSON-RPC）+ get_service/reset_service
├── reports.py           运行报告索引页（扫描 midscene/run/report/ 生成 index.html）
├── usage.py             AI 用量统计（解析 ai-profile-detail.log，可 python -m midscene.usage）
├── py.typed             PEP 561 标记：下游可拿到类型信息（package-data 已声明，勿删）
├── pytest_plugin.py     pytest11 插件：fixture、CLI 选项、失败自动截图
└── node_services/
    ├── common.js           两端共用：日志、会话表、参数清洗、JSON-RPC 服务端
    ├── android/{package.json,service.js}
    └── web/{package.json,service.js}

tests/   conftest.py + test_node_service / test_agent_integration / test_web_service / test_example_integration
tools/   build_wheel.py / fetch_node_binaries.py / upload_pypi.py
examples/ 可直接运行的实用脚本（见下方「examples 目录约定」）
```

### examples 目录约定

`examples/` 放**能直接跑起来的实用脚本**（当前只有 `app_inspect.py`：批量冷启动 App → 截图 → AI 判定 → CSV/HTML 报告），不是测试，也不是库的一部分。

- **不参与打包**：`pyproject.toml` 的 `packages.find` 只含 `src` 下的 `midscene*`，`examples/` 不进 wheel/sdist。
- **不参与 CI**：`testpaths = ["tests"]`，pytest 不会收集 `examples/`；脚本本身不打 `device` / `web` 标记。
- **依赖已安装的包**：脚本 `from midscene import ...`（开发环境 `uv pip install -e .` 后直接可用），不引用 `src/` 相对路径。
- **产物写在运行目录下**：默认输出到 `node_runtime.run_dir() / ...`（默认 `<工程根>/midscene/run/`），与日志、报告同处一处，已被 `.gitignore` 忽略。
- **新增脚本的门槛**：只有反复要用的东西才进 `examples/`；一次性脚本用完即弃，禁止往这里堆。

## 常用命令

```bash
uv pip install -e ".[dev]"                             # 开发环境（含 ruff/mypy/build/twine）
ruff check .                                            # CI 门槛
mypy                                                    # CI 仅提示（continue-on-error）
pytest tests/ -m "not device and not web" -v            # CI 跑的子集，无需设备/浏览器
pytest tests/ -m device -v -s                           # Android 真机（需 ADB + AI Key）
pytest tests/ -m web -v -s                              # 浏览器（需 Chromium + AI Key）
python tools/build_wheel.py --clean && twine check dist/*   # 构建校验（CI build job）
python tools/upload_pypi.py --dry-run                   # 只检查并列出 dist/ 产物，不上传
python -m midscene.usage                                # 汇总 AI token 用量，写 midscene/run/usage.csv
```

首次运行会联网下载 Node 到 `<工程根>/midscene/node_runtime/` 并按需 `npm install`（约 1–2 分钟）。

缓存根目录是 `<工程根>/midscene/`（`node_runtime.py` 的 `CACHE_DIR`）：工程根 = 从 cwd 向上找到的第一个含 `pyproject.toml` 的目录，找不到则用 cwd。该目录已在 `.gitignore` 以 `/midscene/` 忽略（**必须带前导斜杠**，否则会连 `src/midscene/` 一起忽略）。

打包：`build` / `twine` 在 `[project.optional-dependencies].dev` 里，**声明不等于安装**；uv 创建的 venv 默认不带 pip，用 `uv pip install -e ".[dev]"` 装。产物为 `dist/midscene-<version>-py3-none-any.whl` + `.tar.gz`，wheel 不含 Node/npm。完整流程见 `RELEASE_GUIDE.md`。

## 环境变量

必填（缺失即抛 `MidsceneConfigError`）：`MIDSCENE_MODEL_BASE_URL`、`MIDSCENE_MODEL_API_KEY`、`MIDSCENE_MODEL_NAME`。`MIDSCENE_MODEL_FAMILY` 默认 `openai`；`MIDSCENE_AI_ACTION_CONTEXT` 可选。

其他：`MIDSCENE_NODE_VERSION`（默认 `22.12.0`）、`MIDSCENE_DEVICE_ID` / `ANDROID_DEVICE_ID`、`MIDSCENE_WEB_URL`、`PUPPETEER_SKIP_DOWNLOAD`（CI 设为 `true`）、`MIDSCENE_RUN_DIR`（默认 `<工程根>/midscene/run`，决定日志与报告落位）、`MIDSCENE_BROWSERS_DIR`（默认 `<工程根>/midscene/browsers`，Web 浏览器安装目录）。

`.env` 用 `find_dotenv(usecwd=True)` 向上查找，`override=False`（真实环境变量优先）。仓库只提交 `.env.example` 模板；`.env` 与 `.env.*` 已被 `.gitignore` 忽略，**绝不要提交 `.env` 或任何密钥**。新增配置项时同步在 `.env.example` 补一行空值。

## 必须遵守的约定

1. **只用内置 Node。** 所有 Node 子进程走 `node_runtime.get_node_bin()` + `make_node_env()`，禁止依赖系统 PATH 中的 `node`/`npm`。
2. **`None` 不能过 RPC 边界**（Node 侧 zod 的 `.optional()` 拒绝 JSON `null`）。三层过滤都要保留：Python `pack_aliases`、`NodeService._post`、JS `cleanOptions`。
3. **参数改名只有一套实现**：snake_case → camelCase 统一走 `base_agent.pack_aliases()`。新增可选项把键加进对应别名表（`INSTANT_OPTION_ALIASES` / `AI_ACT_OPTION_ALIASES` / `DEVICE_OPTION_ALIASES` / `AGENT_OPTION_ALIASES`），不要另写打包函数。
4. **新增 RPC 方法三处同步**：Python Agent 方法 → `service.js` 的 `handlers` → 需要时的 JS 白名单（`extractInstantOptions` / `extractAiActOptions` / `DEVICE_OPTION_KEYS` / `AGENT_OPTION_KEYS`）。JS 白名单与 Python 别名表保持对齐。
5. **改 `service.js` / `common.js` 只按内容同步到缓存目录；改 `package.json` 会触发 `npm install`，且 CI 缓存 key 依赖它。** 升级依赖版本时同步确认 Python 侧参数名仍与新 SDK 一致。
6. **不要为封装而封装。** 跨模块使用的名字不加 `_` 前缀（仅实例私有属性保留）；模块保持扁平；同一算法只保留一份实现。
7. **Node 服务是进程级单例**，模型配置在启动时注入。`get_service()` 遇到不同 `MidsceneConfig` 会抛错，换配置先 `reset_service(name)`，不要静默忽略冲突。
8. **子进程管道必须 drain**：stderr 在等就绪之前开始消费，stdout 在握手（`MIDSCENE_SERVICE_READY:{port}`）后持续消费。
9. **Python 版本四处一致**：`requires-python >=3.13`、CI 矩阵 `3.13 / 3.14`、ruff `target-version = py313`、mypy `python_version = 3.13`（lint/type/build 用 `3.13`）。
10. **依赖版本锁定**：Puppeteer `24.43.1`（25/26 为纯 ESM 且 Cookie API 变化）、Playwright `1.66.0`、`@midscene/android` 与 `@midscene/web` 均为 `1.20.1`。升级前先在真机/真浏览器验证。
11. **日志与报告落在 `midscene/run/`。** 运行目录只有一处解析：`node_runtime.run_dir()`（`MIDSCENE_RUN_DIR` 优先，否则 `<工程根>/midscene/run`）。`NodeService._start()` 注入它，两端 `service.js` 的 `LOG_FILE` 基于同一个 `RUN_DIR` 的 `log/`；`reports.py` / `usage.py` / `examples/` 读产物也一律走 `run_dir()`。SDK 没有独立的日志目录变量，日志与报告只能一起搬。
12. **浏览器只装到指定目录。** `node_runtime.ensure_browser_installed()` 在建会话前调用 `ensure_browser()`：先用 Node 探测 `executablePath()` 是否存在，缺失才安装。目录由 `browser_cache_env()` 注入 `PUPPETEER_CACHE_DIR` / `PLAYWRIGHT_BROWSERS_PATH`（`NodeService._start()` 与探测/安装共用同一份），`npm install` 时设 `PUPPETEER_SKIP_DOWNLOAD` / `PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD` 禁止厂商默认目录下载。带 `cdpEndpoint` 或 `executablePath` 时跳过。
13. **排版按内容判断，不机械折叠。** 参数多的调用（`subprocess.run` / `Popen` 等）写成一行，不要逐参数换行；但映射表、别名表等数据（`AI_ACT_OPTION_ALIASES`、`ENV_KEYS`、`to_create_params` 的字典）保持一项一行，对齐的横幅（`print_banner`）与多行提示文本也保持原样。
14. **报告索引自动刷新。** `reports.write_report_index()` 扫描 `run_dir() / "report"` 下的 `*.html`（跳过 `index.html`）生成按时间倒序的索引页；`NodeService.shutdown()` 调用一次，目录缺失或无报告时静默返回 `None`。
15. **用量统计只读日志，不改 SDK 行为。** `usage.py` 解析 `run_dir() / "log" / "ai-profile-detail.log"`（每次模型调用一行 JSON），汇总按模型 / 日期并写 `run_dir() / "usage.csv"`；解析失败的行跳过，不抛异常。

## 测试约定

- 标记：`device`（需 ADB 设备 + AI Key）、`web`（需浏览器 + AI Key），定义在 `pyproject.toml` 的 `markers`。需要设备或浏览器的新测试必须打标记。
- CI 只跑 `-m "not device and not web"`，用占位模型配置（`ci-dummy-*`）+ `PUPPETEER_SKIP_DOWNLOAD=true`。
- 本地跑 web 测试不需要手动装浏览器：建会话时会自动探测并安装到 `<工程根>/midscene/browsers/`（见约定 12）。
- 测试隔离用 `reset_service(SPEC.name)`；`tests/conftest.py` 的 session fixture 会预热 Node 运行时。
- 同一进程里跑真实模型用例（`ai_web_agent` / `real_agent`）时，fixture 必须前后 `reset_service`：占位配置与真实配置不能共用一个 Node 进程（约定 7）。
- `test_unknown_browser_type_raises` 断言 `MidsceneError` 而非 `MidsceneRPCError`：未知引擎在 `ensure_browser` 探测阶段就失败，走不到 RPC。

## 已知缺口

- `run_adb_shell` 用 `session.device.getAdb()` + `adb.shell(command, {outputFormat: EXEC_OUTPUT_FORMAT.FULL})`：仅非零退出码抛错，stderr 原样返回。不要改回 `agent.runAdbShell()`（stderr 非空即抛错）。
- `pyproject.toml` 的 `dependencies` 含 `pytest>=9.0.3`，`pytest` extra 是 `>=8.4.2`。

## 改动自检清单

- [ ] 是否新增了跨模块的 `_xxx` 名字或重复实现？（应为否）
- [ ] 新参数是否同时更新了 Python 别名表与 JS 白名单？
- [ ] 是否可能把 `None`/`null` 传过 RPC？
- [ ] 是否引入了对系统 `node`/`npm` 的依赖？
- [ ] 新测试是否正确打了 `device` / `web` 标记？
- [ ] 依赖版本、Python 版本相关改动是否与 `pyproject.toml`、CI 矩阵一致？
- [ ] 是否误改了 `.env` 或提交了密钥？
