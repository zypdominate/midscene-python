/**
 * midscene-android Node.js RPC Service
 *
 * 作为 Python 侧 MidsceneAndroidAgent 的后端，通过 JSON-RPC 2.0 over HTTP 通信。
 * 由 Python 的 NodeService 启动，进程级单例，支持多 session 并发。
 **/

'use strict';

const {execFile} = require('child_process');
const http = require('http');
const fs = require('fs');
const path = require('path');
const {
    AndroidAgent,
    AndroidDevice,
    getConnectedDevices,
    getConnectedDevicesWithDetails,
} = require('@midscene/android');

const sessions = new Map();
let sessionCounter = 0;
let observerCounter = 0;

let SERVICE_VERSION = 'unknown';
try {
    SERVICE_VERSION = require('./package.json').version || 'unknown';
} catch (_) {
    // package.json 缺失时回退到 'unknown'
}

/** AndroidDevice 构造选项（可经 JSON-RPC 序列化） */
const DEVICE_OPTION_KEYS = [
    'autoDismissKeyboard',
    'keyboardDismissStrategy',
    'keyboardTypeDelay',
    'androidAdbPath',
    'remoteAdbHost',
    'remoteAdbPort',
    'imeStrategy',
    'screenshotStrategy',
    'displayId',
    'exposeRunAdbShellAction',
    'minScreenshotBufferSize',
    'alwaysRefreshScreenInfo',
    'scrcpyConfig',
];

/** AndroidAgent 常用可序列化选项白名单（与 Python _AGENT_OPTION_ALIASES 对齐） */
const AGENT_OPTION_KEYS = [
    'aiActionContext',
    'aiActContext',
    'appNameMapping',
    'waitAfterAction',
    'cache',
];

// ====================== Logging ======================
// 与 SDK 的运行目录对齐：SDK 把自身日志写在 <runDir>/log/，服务日志放同一目录。
const RUN_DIR = process.env.MIDSCENE_RUN_DIR
    ? path.resolve(process.cwd(), process.env.MIDSCENE_RUN_DIR)
    : process.cwd();
const LOG_DIR = path.join(RUN_DIR, "log");
const LOG_FILE = path.join(LOG_DIR, "midscene_service.log");
const LOG_MAX_BYTES = 5 * 1024 * 1024; // 单个日志文件上限 5MB，超过则轮转一份

try {
    fs.mkdirSync(LOG_DIR, {recursive: true});
} catch (_) {
    // 目录创建失败时不阻断启动，首次 log() 会暴露写入错误
}

function rotateLogIfNeeded() {
    try {
        if (fs.statSync(LOG_FILE).size > LOG_MAX_BYTES) {
            fs.renameSync(LOG_FILE, `${LOG_FILE}.1`);
        }
    } catch (_) {
        // 文件不存在或 stat 失败，忽略
    }
}

function log(message) {
    const timestamp = new Date().toLocaleTimeString("en-US", {hour12: false});
    const line = `[${timestamp}] ${message}\n`;
    rotateLogIfNeeded();
    fs.appendFileSync(LOG_FILE, line, "utf-8");
    console.log(line.trim());
}

function nextSessionId() {
    sessionCounter += 1;
    return `session_${Date.now()}_${sessionCounter}`;
}

function nextObserverId() {
    observerCounter += 1;
    return `observer_${Date.now()}_${observerCounter}`;
}

function runCommand(command, args, options = {}) {
    return new Promise((resolve, reject) => {
        execFile(command, args, {...options, windowsHide: true}, (error, stdout, stderr) => {
            if (error) {
                error.stdout = stdout;
                error.stderr = stderr;
                reject(error);
                return;
            }
            resolve(stdout);
        });
    });
}

function getSession(sessionId) {
    const session = sessions.get(sessionId);
    if (!session) {
        throw new Error(`Session not found: ${sessionId}`);
    }
    return session;
}

/**
 * 过滤对象中的 null 和 undefined 值，防止传给 Agent 时触发参数校验错误
 */
function cleanOptions(options) {
    const cleaned = {};
    for (const key in options) {
        if (options[key] !== null && options[key] !== undefined) {
            cleaned[key] = options[key];
        }
    }
    return cleaned;
}

function pickOptions(params, keys) {
    const picked = {};
    for (const key of keys) {
        if (params[key] !== null && params[key] !== undefined) {
            picked[key] = params[key];
        }
    }
    return picked;
}

/** 从 RPC params 提取 Midscene instant action 可选参数 */
function extractInstantOptions(params) {
    return cleanOptions({
        deepLocate: params.deepLocate,
        xpath: params.xpath,
        cacheable: params.cacheable,
        context: params.context,
    });
}

/** aiAct 可选参数白名单 */
function extractAiActOptions(params) {
    return cleanOptions({
        cacheable: params.cacheable,
        deepThink: params.deepThink,
        deepLocate: params.deepLocate,
        context: params.context,
        fileChooserAccept: params.fileChooserAccept,
        fileChooserAllowedDir: params.fileChooserAllowedDir,
    });
}

async function invokeInstant(sessionId, method, locate, params) {
    const options = extractInstantOptions(params);
    const agent = getSession(sessionId).agent;
    const fn = agent[method];
    if (!fn) {
        throw new Error(`${method} is not supported by this agent`);
    }
    if (Object.keys(options).length > 0) {
        await fn.call(agent, locate, options);
    } else {
        await fn.call(agent, locate);
    }
    return {ok: true};
}

/** 进度事件缓冲上限，超出后丢弃最旧的事件 */
const PROGRESS_BUFFER_LIMIT = 500;

/**
 * 订阅 agent 的进度总线，把事件缓存在 session 上，供 Python 在 aiAct 结束后取回。
 *
 * progressBus 在 SDK 的 d.ts 里标为 private，运行时可直接访问；取不到就静默降级
 * （getProgressEvents 返回空列表），不因此让会话创建失败。
 * 事件里的 screenshot 是 base64，体积大，不进缓冲。
 */
function attachProgress(session) {
    session.progress = [];
    const bus = session.agent?.progressBus;
    if (!bus || typeof bus.subscribe !== 'function') {
        return;
    }
    session.progressDisposer = bus.subscribe((event) => {
        let data = event.data;
        if (data && typeof data === 'object') {
            const {screenshot, ...rest} = data;
            data = rest;
        }
        session.progress.push({
            scope: event.scope,
            phase: event.phase,
            sequence: event.sequence,
            data,
        });
        if (session.progress.length > PROGRESS_BUFFER_LIMIT) {
            session.progress.shift();
        }
    });
}

function detachProgress(session) {
    try {
        session.progressDisposer?.();
    } catch (e) {
        log(`Error detaching progress listener: ${e.message}`);
    }
    session.progressDisposer = undefined;
}

function parseAdbDevices(stdout) {
    return stdout
        .split(/\r?\n/)
        .map((line) => line.trim())
        .filter((line) => line && !line.startsWith('List of devices') && !line.startsWith('*'))
        .map((line) => {
            const [udid, state] = line.split(/\s+/);
            return {udid, state};
        })
        .filter((device) => device.udid && device.state);
}

function normalizeDeviceList(devices) {
    if (!Array.isArray(devices)) {
        return [];
    }
    return devices
        .map((item) => {
            if (typeof item === 'string') {
                return {udid: item, state: 'device'};
            }
            if (item && typeof item === 'object' && item.udid) {
                return item;
            }
            return null;
        })
        .filter(Boolean);
}

function buildAdbCommandEnv(deviceOptions = {}) {
    const env = {...process.env};
    if (deviceOptions.androidAdbPath) {
        const adbDir = path.dirname(deviceOptions.androidAdbPath);
        env.PATH = `${adbDir}${path.delimiter}${env.PATH || ''}`;
    }
    return env;
}

function resolveAdbBinary(deviceOptions = {}) {
    return deviceOptions.androidAdbPath || 'adb';
}

async function listConnectedDevices(deviceOptions = {}) {
    const cleaned = cleanOptions(deviceOptions);
    try {
        // Method 1: Try manual adb call (most compatible with PATH-only setups)
        const stdout = await runCommand(
            resolveAdbBinary(cleaned),
            ['devices'],
            {timeout: 10000, env: buildAdbCommandEnv(cleaned)},
        );
        const devices = parseAdbDevices(stdout);
        if (devices.length > 0) {
            return devices;
        }
    } catch (e) {
        log(`Manual adb devices failed: ${e.message}`);
    }

    try {
        // Method 2: Fallback to @midscene/android's internal discovery
        const devices = await getConnectedDevices(
            Object.keys(cleaned).length > 0 ? cleaned : undefined,
        );
        return normalizeDeviceList(devices);
    } catch (error) {
        log(`Internal getConnectedDevices failed: ${error.message}`);
        throw new Error(`Unable to list Android devices. Please ensure 'adb' is in your PATH or ANDROID_HOME is set. Error: ${error.message}`);
    }
}

/**
 * observer 句柄：`startObserving()` 返回的是「录制器」UIObserver（只有
 * bufferedFrameCount / stop() / dispose()），`stop()` 之后才得到可读断言的
 * 固定窗口 UIObservation（frameCount / aiAssert / aiBoolean / dispose）。
 * 两者都要保留：录制中读 bufferedFrameCount，停止后读 observation。
 */
function getObserverEntry(sessionId, observerId) {
    const session = getSession(sessionId);
    const entry = session.observers?.get(observerId);
    if (!entry) {
        throw new Error(`Observer not found: ${observerId}`);
    }
    return {session, entry};
}

function readBufferedFrameCount(observer) {
    return observer && typeof observer.bufferedFrameCount === 'number'
        ? observer.bufferedFrameCount
        : 0;
}

function readFrameCount(observation) {
    return observation && typeof observation.frameCount === 'number'
        ? observation.frameCount
        : 0;
}

function requireObservation(entry, observerId) {
    if (!entry.observation) {
        throw new Error(
            `Observer ${observerId} is still recording; call observerStop before querying it`,
        );
    }
    return entry.observation;
}

// ─── RPC Handlers ────────────────────────────────────────────────────────────

const handlers = {
    /**
     * 创建设备会话，对应 JS 侧 new AndroidDevice() + new AndroidAgent()
     * params: { deviceId?, deviceOptions?, agentOptions?, aiActionContext?, appNameMapping?, ...deviceOpts }
     */
    async createSession(params = {}) {
        const {
            deviceId,
            deviceOptions: nestedDeviceOptions,
            agentOptions: nestedAgentOptions,
            ...rest
        } = params;

        // 优先使用嵌套 deviceOptions/agentOptions；同时允许顶层扁平字段
        // （BaseAgent 会注入顶层 aiActionContext；直连 RPC 也可扁平传参）
        const deviceOptions = cleanOptions({
            ...pickOptions(rest, DEVICE_OPTION_KEYS),
            ...(nestedDeviceOptions || {}),
        });
        const agentOptions = cleanOptions({
            ...pickOptions(rest, AGENT_OPTION_KEYS),
            ...(nestedAgentOptions || {}),
        });

        let targetDeviceId = deviceId;
        if (!targetDeviceId) {
            const devices = await listConnectedDevices(deviceOptions);
            if (devices.length === 0) {
                throw new Error("No connected Android devices found via ADB");
            }
            targetDeviceId = devices[0].udid;
            log(`Using targetDeviceId: ${targetDeviceId}`);
            log(`Using devices: ${JSON.stringify(devices)}`);
        }

        log(`Creating session for device: ${targetDeviceId}`);
        const device = new AndroidDevice(
            targetDeviceId,
            Object.keys(deviceOptions).length > 0 ? deviceOptions : undefined,
        );
        await device.connect();

        const agent = new AndroidAgent(
            device,
            Object.keys(agentOptions).length > 0 ? agentOptions : undefined,
        );

        const sessionId = nextSessionId();
        const session = {
            device,
            agent,
            deviceId: targetDeviceId,
            observers: new Map(),
        };
        attachProgress(session);
        sessions.set(sessionId, session);

        log(`Session created: ${sessionId} (device: ${targetDeviceId})`);
        return {sessionId, deviceId: targetDeviceId};
    },

    /**
     * 销毁会话，释放设备连接
     */
    async destroySession({sessionId}) {
        const session = sessions.get(sessionId);
        if (!session) {
            return {ok: true};
        }
        log(`Destroying session: ${sessionId}`);

        detachProgress(session);

        if (session.observers) {
            for (const [observerId, entry] of session.observers.entries()) {
                try {
                    if (!entry.observation) {
                        entry.observation = await entry.observer.stop?.();
                    }
                } catch (e) {
                    log(`Error stopping observer ${observerId}: ${e.message}`);
                }
                try {
                    await entry.observation?.dispose?.();
                } catch (e) {
                    log(`Error disposing observation ${observerId}: ${e.message}`);
                }
                try {
                    await entry.observer.dispose?.();
                } catch (e) {
                    log(`Error disposing observer ${observerId}: ${e.message}`);
                }
            }
            session.observers.clear();
        }

        try {
            await session.agent.destroy?.();
        } catch (e) {
            log(`Error destroying agent: ${e.message}`);
        }
        try {
            // AndroidDevice 没有 disconnect()，释放 ADB 连接用 destroy()。
            await session.device.destroy?.();
        } catch (e) {
            log(`Error destroying device: ${e.message}`);
        }
        sessions.delete(sessionId);
        return {ok: true};
    },

    // ── Auto Planning ───────────────────────────────────────────────────────────

    /**
     * agent.aiAct() - AI 自动规划并执行
     * params: { sessionId, prompt, cacheable?, deepThink?, deepLocate?, context? }
     */
    async aiAct(params) {
        const {sessionId, prompt} = params;
        const session = getSession(sessionId);
        // 缓冲只保留本次 aiAct 的事件：Python 侧在调用结束后一次性取回，不需要跨调用游标。
        session.progress = [];
        const options = extractAiActOptions(params);
        const agent = session.agent;
        const result = Object.keys(options).length > 0
            ? await agent.aiAct(prompt, options)
            : await agent.aiAct(prompt);
        return {ok: true, result: result ?? null};
    },

    // ── Instant Actions ─────────────────────────────────────────────────────────

    /**
     * agent.aiTap() - 点击
     * params: { sessionId, locate, deepLocate?, xpath?, cacheable?, context? }
     */
    async aiTap(params) {
        const {sessionId, locate} = params;
        return invokeInstant(sessionId, 'aiTap', locate, params);
    },

    /**
     * agent.aiInput() - 输入文本
     * params: { sessionId, locate, value, deepLocate?, xpath?, cacheable?, context? }
     */
    async aiInput(params) {
        const {sessionId, locate, value} = params;
        const payload = cleanOptions({value, ...extractInstantOptions(params)});
        await getSession(sessionId).agent.aiInput(locate, payload);
        return {ok: true};
    },

    /**
     * agent.aiClearInput() - 清空输入框
     * params: { sessionId, locate, deepLocate?, xpath?, cacheable?, context? }
     */
    async aiClearInput(params) {
        const {sessionId, locate} = params;
        return invokeInstant(sessionId, 'aiClearInput', locate, params);
    },

    /**
     * agent.aiScroll() - 滚动
     * params: { sessionId, locate, direction, scrollType?, distance?, deepLocate?, xpath?, cacheable?, context? }
     */
    async aiScroll(params) {
        const {sessionId, locate, direction, scrollType, distance} = params;
        const options = cleanOptions({
            scrollType,
            distance,
            direction,
            ...extractInstantOptions(params),
        });
        await getSession(sessionId).agent.aiScroll(locate, options);
        return {ok: true};
    },

    async aiPinch(params) {
        const {sessionId, locate, direction, distance, duration} = params;
        const options = cleanOptions({
            direction,
            distance,
            duration,
            ...extractInstantOptions(params),
        });
        await getSession(sessionId).agent.aiPinch(locate, options);
        return {ok: true};
    },

    async aiLongPress(params) {
        const {sessionId, locate, duration} = params;
        const options = cleanOptions({duration, ...extractInstantOptions(params)});
        const agent = getSession(sessionId).agent;
        if (Object.keys(options).length > 0) {
            await agent.aiLongPress(locate, options);
        } else {
            await agent.aiLongPress(locate);
        }
        return {ok: true};
    },

    async aiDoubleClick(params) {
        const {sessionId, locate} = params;
        return invokeInstant(sessionId, 'aiDoubleClick', locate, params);
    },

    async aiKeyboardPress(params) {
        const {sessionId, locate, keyName} = params;
        const instant = extractInstantOptions(params);
        const agent = getSession(sessionId).agent;
        if (locate === undefined || locate === null) {
            // 无定位目标时签名是 aiKeyboardPress(keyName, locatePrompt?, opt?)，
            // options 必须放第三位，否则会被当成 locatePrompt。
            if (Object.keys(instant).length > 0) {
                await agent.aiKeyboardPress(keyName, undefined, instant);
            } else {
                await agent.aiKeyboardPress(keyName);
            }
        } else {
            const payload = cleanOptions({keyName, ...instant});
            await agent.aiKeyboardPress(locate, payload);
        }
        return {ok: true};
    },

    async aiAsk({sessionId, prompt}) {
        const data = await getSession(sessionId).agent.aiAsk(prompt);
        return {data};
    },

    /**
     * agent.aiQuery() - 结构化数据提取
     * params: { sessionId, schema }
     * schema: Midscene query schema 字符串，如 '{title: string, price: number}[]'
     */
    async aiQuery({sessionId, dataDemand}) {
        const data = await getSession(sessionId).agent.aiQuery(dataDemand);
        return {data};
    },

    async aiBoolean({sessionId, prompt}) {
        const data = await getSession(sessionId).agent.aiBoolean(prompt);
        return {data};
    },

    async aiNumber({sessionId, prompt}) {
        const data = await getSession(sessionId).agent.aiNumber(prompt);
        return {data};
    },

    async aiString({sessionId, prompt}) {
        const data = await getSession(sessionId).agent.aiString(prompt);
        return {data};
    },

    async aiLocate({sessionId, locate}) {
        const data = await getSession(sessionId).agent.aiLocate(locate);
        return {data};
    },

    async aiAssert({sessionId, assertion}) {
        try {
            await getSession(sessionId).agent.aiAssert(assertion);
            return {pass: true, reason: null};
        } catch (error) {
            return {pass: false, reason: error.message};
        }
    },

    async aiWaitFor({sessionId, assertion, timeoutMs}) {
        await getSession(sessionId).agent.aiWaitFor(assertion, {timeoutMs});
        return {ok: true};
    },

    // ── Observation ─────────────────────────────────────────────────────────────

    /**
     * agent.startObserving() - 持续采样屏幕
     * params: { sessionId, intervalMs?, maxFrames?, watchdogMs? }
     */
    async startObserving(params) {
        const {sessionId, intervalMs, maxFrames, watchdogMs} = params;
        const session = getSession(sessionId);
        if (typeof session.agent.startObserving !== 'function') {
            throw new Error('startObserving is not supported by this @midscene/android version');
        }
        const options = cleanOptions({intervalMs, maxFrames, watchdogMs});
        const observer = Object.keys(options).length > 0
            ? await session.agent.startObserving(options)
            : await session.agent.startObserving();
        const observerId = nextObserverId();
        session.observers.set(observerId, {observer, observation: null});
        return {
            observerId,
            frameCount: readBufferedFrameCount(observer),
        };
    },

    async observerStop({sessionId, observerId}) {
        const {entry} = getObserverEntry(sessionId, observerId);
        if (!entry.observation) {
            entry.observation = await entry.observer.stop();
        }
        return {
            ok: true,
            frameCount: readFrameCount(entry.observation),
        };
    },

    async observerAiAssert({sessionId, observerId, assertion, msg, opt}) {
        const {entry} = getObserverEntry(sessionId, observerId);
        const observation = requireObservation(entry, observerId);
        try {
            let result;
            if (opt !== undefined && opt !== null) {
                result = await observation.aiAssert(assertion, msg ?? undefined, opt);
            } else if (msg !== undefined && msg !== null) {
                result = await observation.aiAssert(assertion, msg);
            } else {
                result = await observation.aiAssert(assertion);
            }
            // 默认实现断言失败会抛错（走下方 catch）；这里兜底 keepRawResponse 场景。
            if (result && result.pass === false) {
                return {pass: false, reason: result.thought || result.message || ''};
            }
            return {pass: true, reason: null};
        } catch (error) {
            return {pass: false, reason: error.message};
        }
    },

    async observerAiBoolean({sessionId, observerId, prompt, opt}) {
        const {entry} = getObserverEntry(sessionId, observerId);
        const observation = requireObservation(entry, observerId);
        const data = opt !== undefined && opt !== null
            ? await observation.aiBoolean(prompt, opt)
            : await observation.aiBoolean(prompt);
        return {data};
    },

    async observerGetStatus({sessionId, observerId}) {
        const {entry} = getObserverEntry(sessionId, observerId);
        const frameCount = entry.observation
            ? readFrameCount(entry.observation)
            : readBufferedFrameCount(entry.observer);
        return {observerId, frameCount};
    },

    // ── Device & System Actions ──────────────────────────────────────────────────

    async back({sessionId}) {
        await getSession(sessionId).agent.back();
        return {ok: true};
    },

    async home({sessionId}) {
        await getSession(sessionId).agent.home();
        return {ok: true};
    },

    async recentApps({sessionId}) {
        await getSession(sessionId).agent.recentApps();
        return {ok: true};
    },

    /**
     * agent.launch() - 启动 URL / package / Activity / 应用名
     * params: { sessionId, packageName? | target? | uri? }
     */
    async launchApp(params) {
        const {sessionId} = params;
        const target = params.target ?? params.uri ?? params.packageName;
        if (!target) {
            throw new Error('launchApp requires target, uri, or packageName');
        }
        await getSession(sessionId).agent.launch(target);
        return {ok: true};
    },

    /**
     * agent.terminate() - 强制停止应用
     * params: { sessionId, packageName? | target? | uri? }
     */
    async terminateApp(params) {
        const {sessionId} = params;
        const target = params.target ?? params.uri ?? params.packageName;
        if (!target) {
            throw new Error('terminateApp requires target, uri, or packageName');
        }
        await getSession(sessionId).agent.terminate(target);
        return {ok: true};
    },

    async getScreenshot({sessionId}) {
        const base64 = await getSession(sessionId).device.screenshotBase64();
        return {screenshot: base64};
    },

    async getScrcpyStatus({sessionId}) {
        const device = getSession(sessionId).device;
        if (typeof device.getScrcpyStatus !== 'function') {
            throw new Error('getScrcpyStatus is not supported by this @midscene/android version');
        }
        return {status: device.getScrcpyStatus()};
    },

    async retryScrcpy({sessionId}) {
        const device = getSession(sessionId).device;
        if (typeof device.retryScrcpy !== 'function') {
            throw new Error('retryScrcpy is not supported by this @midscene/android version');
        }
        const status = await device.retryScrcpy();
        return {status: status || device.getScrcpyStatus?.() || null};
    },

    // ── Advanced Automation ──────────────────────────────────────────────────────

    async setAIActContext({sessionId, aiActionContext}) {
        getSession(sessionId).agent.setAIActContext(aiActionContext);
        return {ok: true};
    },

    /**
     * agent.flushCache() - 将缓存写入磁盘（read-only 策略下需要手动调用）。
     * 未配置 cache 时 Midscene 会抛 "Cache is not configured"，这里按安全空操作处理，
     * 使 flush_cache() 在任何 session 上调用都不报错。
     */
    async flushCache({sessionId}) {
        const agent = getSession(sessionId).agent;
        if (typeof agent.flushCache === 'function') {
            try {
                await agent.flushCache();
            } catch (e) {
                if (!/cache is not configured/i.test(e.message || '')) {
                    throw e;
                }
            }
        }
        return {ok: true};
    },

    async runYaml({sessionId, yamlContent}) {
        const result = await getSession(sessionId).agent.runYaml(yamlContent);
        return {result};
    },

    async getReportFile({sessionId}) {
        // midscene-android agent usually has a report file path if it's generated
        const reportPath = getSession(sessionId).agent.reportFile;
        return {reportPath: reportPath || null};
    },

    async getStatus({sessionId}) {
        const session = getSession(sessionId);
        return {
            status: "connected",
            deviceId: session.deviceId,
            sessionId: sessionId
        };
    },

    // ── 可观测性（用量 / 报告 / 进度 / 能力）──────────────────────────────────

    /** agent.metrics - 本会话累计的 LLM 用量（token、调用次数、耗时） */
    async getMetrics({sessionId}) {
        return {metrics: getSession(sessionId).agent.metrics};
    },

    /** agent.reportHTMLString() - 报告 HTML 字符串，不落盘 */
    async getReportHTML({sessionId, inlineScreenshots}) {
        const agent = getSession(sessionId).agent;
        return {html: agent.reportHTMLString(cleanOptions({inlineScreenshots}))};
    },

    /** 拉取最近一次 aiAct 缓冲的进度事件 */
    async getProgressEvents({sessionId}) {
        return {events: getSession(sessionId).progress || []};
    },

    /**
     * agent.getActionSpace() - 当前设备支持的动作清单。
     * DeviceAction 含 call 函数与 zod schema，不可 JSON 序列化，只回传描述字段。
     */
    async getActionSpace({sessionId}) {
        const actions = await getSession(sessionId).agent.getActionSpace();
        return {
            actions: actions.map(({name, description, interfaceAlias, supportedBySystemOne}) => ({
                name,
                description,
                interfaceAlias,
                supportedBySystemOne,
            })),
        };
    },

    // ── 设备确定性信息（不消耗 AI）──────────────────────────────────────────────

    /** device.getUITree() - 当前界面 UI 树快照 */
    async getUITree({sessionId}) {
        return {tree: await getSession(sessionId).device.getUITree()};
    },

    /** device.getElementsInfo() - 当前界面元素信息 */
    async getElementsInfo({sessionId}) {
        return {elements: await getSession(sessionId).device.getElementsInfo()};
    },

    /** 屏幕尺寸 / 密度 / 方向 */
    async getScreenInfo({sessionId}) {
        const device = getSession(sessionId).device;
        return {
            screenSize: await device.getScreenSize(),
            density: await device.getDisplayDensity(),
            orientation: await device.getDisplayOrientation(),
        };
    },

    async runAdbShell({sessionId, command, timeoutMs}) {
        // 走设备级 adb 通道，而不是 agent.runAdbShell()。
        const session = getSession(sessionId);
        const adb = await session.device.getAdb();
        const options = cleanOptions({timeout: timeoutMs});
        const {stdout, stderr} = await adb.shell(command, {
            ...options,
            outputFormat: adb.EXEC_OUTPUT_FORMAT.FULL,
        });
        return {output: stdout ?? '', stderr: stderr ?? ''};
    },

    /**
     * getConnectedDevices(deviceOptions?)
     * params: device option fields or { deviceOptions }
     */
    async getConnectedDevices(params = {}) {
        const deviceOptions = cleanOptions({
            ...pickOptions(params, DEVICE_OPTION_KEYS),
            ...(params.deviceOptions || {}),
        });
        return {devices: await listConnectedDevices(deviceOptions)};
    },

    /**
     * getConnectedDevicesWithDetails(deviceOptions?)
     */
    async getConnectedDevicesWithDetails(params = {}) {
        const deviceOptions = cleanOptions({
            ...pickOptions(params, DEVICE_OPTION_KEYS),
            ...(params.deviceOptions || {}),
        });
        try {
            const devices = await getConnectedDevicesWithDetails(
                Object.keys(deviceOptions).length > 0 ? deviceOptions : undefined,
            );
            return {devices: normalizeDeviceList(devices)};
        } catch (error) {
            log(`getConnectedDevicesWithDetails failed: ${error.message}; falling back`);
            const devices = await listConnectedDevices(deviceOptions);
            return {devices};
        }
    },

    ping() {
        return {
            pong: true,
            pid: process.pid,
            version: SERVICE_VERSION,
            activeSessions: sessions.size
        };
    },
};

const server = http.createServer(async (req, res) => {
    if (req.method !== 'POST' || req.url !== '/rpc') {
        res.writeHead(404, {'Content-Type': 'application/json'});
        res.end(JSON.stringify({error: 'Not found'}));
        return;
    }

    let body = '';
    try {
        body = await new Promise((resolve, reject) => {
            let chunks = '';
            req.on('data', (chunk) => {
                chunks += chunk;
            });
            req.on('end', () => resolve(chunks));
            req.on('error', reject);
        });
    } catch (_) {
        res.writeHead(400, {'Content-Type': 'application/json'});
        res.end(JSON.stringify({error: 'Failed to read request body'}));
        return;
    }

    let rpcRequest;
    try {
        rpcRequest = JSON.parse(body);
    } catch (_) {
        res.writeHead(400, {'Content-Type': 'application/json'});
        res.end(JSON.stringify({error: 'Invalid JSON'}));
        return;
    }

    const {jsonrpc, id, method, params = {}} = rpcRequest;
    const handler = handlers[method];

    let rpcResponse;
    if (!handler) {
        rpcResponse = {
            jsonrpc,
            id,
            error: {code: -32601, message: `Method not found: ${method}`},
        };
    } else {
        try {
            rpcResponse = {jsonrpc, id, result: await handler(params)};
        } catch (error) {
            rpcResponse = {
                jsonrpc,
                id,
                error: {code: -1, message: error.message, stack: error.stack},
            };
        }
    }

    res.writeHead(200, {'Content-Type': 'application/json'});
    res.end(JSON.stringify(rpcResponse));
});

const PORT = parseInt(process.env.PORT || '0', 10);

server.listen(PORT, '127.0.0.1', () => {
    const addr = server.address();
    const message = `MIDSCENE_SERVICE_READY:${addr.port}`;
    log(`Service started on port ${addr.port} (PID: ${process.pid})`);
    log(`Environment: PATH=${process.env.PATH}`);
    log(`Environment: ANDROID_HOME=${process.env.ANDROID_HOME}`);
    process.stdout.write(`${message}\n`);
});

async function gracefulShutdown() {
    const tasks = Array.from(sessions.keys()).map((sessionId) =>
        handlers.destroySession({sessionId}).catch(() => {
        }),
    );
    await Promise.allSettled(tasks);
    server.close(() => process.exit(0));
}

process.on('SIGTERM', gracefulShutdown);
process.on('SIGINT', gracefulShutdown);
