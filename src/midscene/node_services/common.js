/**
 * android / web 两个 Node 服务共用的运行时骨架。
 *
 * 两端的日志、会话表、参数清洗、进度解绑、JSON-RPC over HTTP 服务端完全一致，统一收敛在这里；
 * 平台各自的差异（handlers、进度订阅方式、启动后的额外日志）由 createRuntime 的参数注入。
 *
 * 同步：node_runtime 会把本文件复制到各平台缓存目录（<工程根>/midscene/<platform>/node_service/），
 * 与 service.js 一样按内容同步，不触发 npm install。
 */
'use strict';

const fs = require('fs');
const http = require('http');
const path = require('path');

/** 单个日志文件上限 5MB，超过则轮转一份 */
const LOG_MAX_BYTES = 5 * 1024 * 1024;

/** 进度事件缓冲上限，超出后丢弃最旧的事件 */
const PROGRESS_BUFFER_LIMIT = 500;

/** 读取同目录 package.json 的版本号（缺失时回退 'unknown'） */
function readServiceVersion() {
    try {
        return require('./package.json').version || 'unknown';
    } catch (_) {
        return 'unknown';
    }
}

/**
 * @param {object} options
 * @param {string} options.logFileName 服务日志文件名（落在 <runDir>/log/）
 * @param {(log: (message: string) => void) => void} [options.onStarted] 监听端口后的额外日志钩子
 */
function createRuntime({logFileName, onStarted}) {
    const sessions = new Map();
    let sessionCounter = 0;

    // ====================== Logging ======================
    // 与 SDK 的运行目录对齐：SDK 把自身日志写在 <runDir>/log/，服务日志放同一目录。
    const RUN_DIR = process.env.MIDSCENE_RUN_DIR ? path.resolve(process.cwd(), process.env.MIDSCENE_RUN_DIR) : process.cwd();
    const LOG_DIR = path.join(RUN_DIR, "log");
    const LOG_FILE = path.join(LOG_DIR, logFileName);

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
            deepLocate: params.deepLocate, xpath: params.xpath, cacheable: params.cacheable, context: params.context,
        });
    }

    /** aiAct 可选参数白名单（与 Python BaseAgent.pack_ai_act_options 对齐） */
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

    function detachProgress(session) {
        try {
            session.progressDisposer?.();
        } catch (e) {
            log(`Error detaching progress listener: ${e.message}`);
        }
        session.progressDisposer = undefined;
    }

    /** 启动 JSON-RPC over HTTP 服务端，就绪后向 stdout 打印 MIDSCENE_SERVICE_READY:{port} */
    function start(handlers) {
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
                    jsonrpc, id, error: {code: -32601, message: `Method not found: ${method}`},
                };
            } else {
                try {
                    rpcResponse = {jsonrpc, id, result: await handler(params)};
                } catch (error) {
                    rpcResponse = {
                        jsonrpc, id, error: {code: -1, message: error.message, stack: error.stack},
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
            onStarted?.(log);
            process.stdout.write(`${message}\n`);
        });

        async function gracefulShutdown() {
            const tasks = Array.from(sessions.keys()).map((sessionId) => handlers.destroySession({sessionId}).catch(() => {
            }),);
            await Promise.allSettled(tasks);
            server.close(() => process.exit(0));
        }

        process.on('SIGTERM', gracefulShutdown);
        process.on('SIGINT', gracefulShutdown);
    }

    return {
        sessions,
        log,
        nextSessionId,
        getSession,
        cleanOptions,
        extractInstantOptions,
        extractAiActOptions,
        detachProgress,
        start,
    };
}

module.exports = {createRuntime, readServiceVersion, PROGRESS_BUFFER_LIMIT};
