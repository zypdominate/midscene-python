/**
 * midscene-android Node.js RPC Service
 *
 * 作为 Python 侧 MidsceneAndroidAgent 的后端，通过 JSON-RPC 2.0 over HTTP 通信。
 * 由 Python 的 NodeServiceManager 启动，进程级单例，支持多 session 并发。
 **/

'use strict';

const {execFile} = require('child_process');
const http = require('http');
const fs = require('fs');
const path = require('path');
const {
    AndroidAgent,
    AndroidDevice,
    getConnectedDevices
} = require('@midscene/android');

const sessions = new Map();
let sessionCounter = 0;

let SERVICE_VERSION = 'unknown';
try {
    SERVICE_VERSION = require('./package.json').version || 'unknown';
} catch (_) {
    // package.json 缺失时回退到 'unknown'
}

// ====================== Logging ======================
const LOG_FILE = path.join(process.cwd(), "midscene_service.log");
const LOG_MAX_BYTES = 5 * 1024 * 1024; // 单个日志文件上限 5MB，超过则轮转一份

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

/** 从 RPC params 提取 Midscene instant action 可选参数 */
function extractInstantOptions(params) {
    return cleanOptions({
        deepLocate: params.deepLocate,
        xpath: params.xpath,
        cacheable: params.cacheable,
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

async function listConnectedDevices() {
    try {
        // Method 1: Try manual adb call (most compatible with PATH-only setups)
        const stdout = await runCommand('adb', ['devices'], {timeout: 10000});
        const devices = parseAdbDevices(stdout);
        if (devices.length > 0) {
            return devices;
        }
    } catch (e) {
        log(`Manual adb devices failed: ${e.message}`);
    }

    try {
        // Method 2: Fallback to @midscene/android's internal discovery
        const devices = await getConnectedDevices();
        return devices.map(udid => ({udid, state: 'device'}));
    } catch (error) {
        log(`Internal getConnectedDevices failed: ${error.message}`);
        throw new Error(`Unable to list Android devices. Please ensure 'adb' is in your PATH or ANDROID_HOME is set. Error: ${error.message}`);
    }
}

// ─── RPC Handlers ────────────────────────────────────────────────────────────

const handlers = {
    /**
     * 创建设备会话，对应 JS 侧 new AndroidDevice() + new AndroidAgent()
     * params: { deviceId, aiActionContext }
     */
    async createSession({deviceId, aiActionContext}) {
        let targetDeviceId = deviceId;
        if (!targetDeviceId) {
            const devices = await listConnectedDevices();
            if (devices.length === 0) {
                throw new Error("No connected Android devices found via ADB");
            }
            targetDeviceId = devices[0].udid;
            log(`Using targetDeviceId: ${targetDeviceId}`);
            log(`Using devices: ${JSON.stringify(devices)}`);
        }

        log(`Creating session for device: ${targetDeviceId}`);
        const device = new AndroidDevice(targetDeviceId);
        await device.connect();

        const agentOptions = aiActionContext ? {aiActionContext} : {};
        const agent = new AndroidAgent(device, agentOptions);

        const sessionId = nextSessionId();
        sessions.set(sessionId, {device, agent, deviceId: targetDeviceId});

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
        try {
            await session.agent.destroy?.();
        } catch (e) {
            log(`Error destroying agent: ${e.message}`);
        }
        try {
            await session.device.disconnect?.();
        } catch (e) {
            log(`Error disconnecting device: ${e.message}`);
        }
        sessions.delete(sessionId);
        return {ok: true};
    },

    // ── Auto Planning ───────────────────────────────────────────────────────────

    /**
     * agent.aiAct() - AI 自动规划并执行
     * params: { sessionId, prompt }
     */
    async aiAct({sessionId, prompt}) {
        await getSession(sessionId).agent.aiAct(prompt);
        return {ok: true};
    },

    // ── Instant Actions ─────────────────────────────────────────────────────────

    /**
     * agent.aiTap() - 点击
     * params: { sessionId, locate, deepLocate?, xpath?, cacheable? }
     */
    async aiTap(params) {
        const {sessionId, locate} = params;
        return invokeInstant(sessionId, 'aiTap', locate, params);
    },

    /**
     * agent.aiInput() - 输入文本
     * params: { sessionId, locate, value, deepLocate?, xpath?, cacheable? }
     */
    async aiInput(params) {
        const {sessionId, locate, value} = params;
        const payload = cleanOptions({value, ...extractInstantOptions(params)});
        await getSession(sessionId).agent.aiInput(locate, payload);
        return {ok: true};
    },

    /**
     * agent.aiClearInput() - 清空输入框
     * params: { sessionId, locate, deepLocate?, xpath?, cacheable? }
     */
    async aiClearInput(params) {
        const {sessionId, locate} = params;
        return invokeInstant(sessionId, 'aiClearInput', locate, params);
    },

    /**
     * agent.aiScroll() - 滚动
     * params: { sessionId, locate, direction, scrollType?, distance?, deepLocate?, xpath?, cacheable? }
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
            if (Object.keys(instant).length > 0) {
                await agent.aiKeyboardPress(keyName, instant);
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

    // ── Device & System Actions ──────────────────────────────────────────────────

    async back({sessionId}) {
        await getSession(sessionId).device.back();
        return {ok: true};
    },

    async home({sessionId}) {
        await getSession(sessionId).device.home();
        return {ok: true};
    },

    async recentApps({sessionId}) {
        await getSession(sessionId).device.recentApps();
        return {ok: true};
    },

    async launchApp({sessionId, packageName}) {
        await getSession(sessionId).device.launch(packageName);
        return {ok: true};
    },

    async terminateApp({sessionId, packageName}) {
        await getSession(sessionId).device.terminate(packageName);
        return {ok: true};
    },

    async getScreenshot({sessionId}) {
        const base64 = await getSession(sessionId).device.screenshotBase64();
        return {screenshot: base64};
    },

    // ── Advanced Automation ──────────────────────────────────────────────────────

    async setAIActContext({sessionId, aiActionContext}) {
        getSession(sessionId).agent.setAIActContext(aiActionContext);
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

    async runAdbShell({sessionId, command, timeoutMs}) {
        const output = await getSession(sessionId).agent.runAdbShell(
            command,
            timeoutMs === undefined ? undefined : {timeout: timeoutMs},
        );
        return {output};
    },

    async getConnectedDevices() {
        return {devices: await listConnectedDevices()};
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
