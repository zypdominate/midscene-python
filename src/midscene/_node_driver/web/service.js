/**
 * midscene-web Node.js RPC Service
 *
 * 作为 Python 侧 MidsceneWebAgent 的后端，通过 JSON-RPC 2.0 over HTTP 通信。
 * 由 Python 的 NodeServiceManager 启动，进程级单例，支持多 session 并发。
 *
 * createSession 按 driver 分支：
 *   - puppeteer（默认）：puppeteer.launch 或 puppeteer.connect({browserURL}) → PuppeteerAgent(page)
 *   - playwright / bridge：占位，暂未实现。
 **/

'use strict';

const http = require('http');
const fs = require('fs');
const path = require('path');

const sessions = new Map();
let sessionCounter = 0;

let SERVICE_VERSION = 'unknown';
try {
    SERVICE_VERSION = require('./package.json').version || 'unknown';
} catch (_) {
    // package.json 缺失时回退到 'unknown'
}

// ====================== Logging ======================
const LOG_FILE = path.join(process.cwd(), "midscene_web_service.log");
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

/** 按会话保存的配置重建 PuppeteerAgent（newTab / switchTab 共用） */
function buildPuppeteerAgentOptions(session) {
    return cleanOptions({
        aiActionContext: session.aiActionContext,
        forceSameTabNavigation: session.forceSameTabNavigation,
        enableTouchEventsInActionSpace: session.enableTouchEventsInActionSpace,
        waitForNetworkIdleTimeout: session.waitForNetworkIdleTimeout,
    });
}

function createPuppeteerAgent(page, session) {
    const {PuppeteerAgent} = require('@midscene/web/puppeteer');
    const options = buildPuppeteerAgentOptions(session);
    return Object.keys(options).length > 0
        ? new PuppeteerAgent(page, options)
        : new PuppeteerAgent(page);
}

/** 处理原生 alert/confirm/prompt，避免阻塞 Puppeteer 后续操作 */
function attachDialogHandler(page, action = 'accept') {
    page.on('dialog', async (dialog) => {
        log(`Auto-${action} dialog: type=${dialog.type()}, message=${dialog.message()}`);
        if (action === 'dismiss') {
            await dialog.dismiss();
        } else {
            await dialog.accept();
        }
    });
}

async function invokeInstant(sessionId, method, locate, params, orderedArgs = []) {
    const options = extractInstantOptions(params);
    const agent = getSession(sessionId).agent;
    const fn = agent[method];
    if (!fn) {
        throw new Error(`${method} is not supported by this agent`);
    }
    const args = [...orderedArgs, locate];
    if (Object.keys(options).length > 0) {
        args.push(options);
    }
    await fn.apply(agent, args);
    return {ok: true};
}

// ─── Puppeteer 驱动 ──────────────────────────────────────────────────────────

async function createPuppeteerSession(params) {
    const puppeteer = require('puppeteer');

    const {
        url,
        headless,
        viewport,
        cdpEndpoint,
        aiActionContext,
        slowMo,
        executablePath,
        args: customArgs,
        userAgent,
        locale,
        forceSameTabNavigation,
        enableTouchEventsInActionSpace,
        waitForNetworkIdleTimeout,
        dialogAction,
    } = params;

    let browser;
    let ownsBrowser = true;
    if (cdpEndpoint) {
        browser = await puppeteer.connect({browserURL: cdpEndpoint});
        ownsBrowser = false;
    } else {
        const launchArgs = customArgs || ['--no-sandbox', '--disable-setuid-sandbox'];
        browser = await puppeteer.launch(cleanOptions({
            headless: headless !== false,
            defaultViewport: viewport || null,
            args: launchArgs,
            slowMo,
            executablePath,
        }));
    }

    const pages = await browser.pages();
    const page = pages.length > 0 ? pages[0] : await browser.newPage();
    const resolvedDialogAction = dialogAction === 'dismiss' ? 'dismiss' : 'accept';
    attachDialogHandler(page, resolvedDialogAction);

    if (viewport) {
        await page.setViewport(viewport);
    }
    if (userAgent) {
        await page.setUserAgent(userAgent);
    }
    if (locale) {
        await page.setExtraHTTPHeaders({'Accept-Language': locale});
    }
    if (url) {
        await page.goto(url, {waitUntil: 'networkidle0'});
    }

    const session = {
        browser,
        page,
        ownsBrowser,
        driver: 'puppeteer',
        aiActionContext,
        forceSameTabNavigation,
        enableTouchEventsInActionSpace,
        waitForNetworkIdleTimeout,
        dialogAction: resolvedDialogAction,
    };
    session.agent = createPuppeteerAgent(page, session);
    return session;
}

async function createSessionByDriver(params) {
    const driver = params.driver || 'puppeteer';
    if (driver === 'puppeteer') {
        return createPuppeteerSession(params);
    }
    if (driver === 'playwright') {
        throw new Error("Playwright driver is not implemented yet (placeholder).");
    }
    if (driver === 'bridge') {
        throw new Error("Bridge driver is not implemented yet (placeholder).");
    }
    throw new Error(`Unknown web driver: ${driver}`);
}

// ─── RPC Handlers ────────────────────────────────────────────────────────────

const handlers = {
    /**
     * 创建网页会话
     * params: { driver, url, headless, viewport, cdpEndpoint, aiActionContext }
     */
    async createSession(params) {
        const driver = params.driver || 'puppeteer';
        log(`Creating ${driver} session (url=${params.url || '-'})`);
        const session = await createSessionByDriver(params);

        const sessionId = nextSessionId();
        sessions.set(sessionId, session);
        log(`Session created: ${sessionId} (driver: ${driver})`);
        return {sessionId, driver};
    },

    /**
     * 销毁会话，关闭浏览器（connect 模式下不关闭，仅断开）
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
            if (session.ownsBrowser) {
                await session.browser.close?.();
            } else {
                await session.browser.disconnect?.();
            }
        } catch (e) {
            log(`Error closing browser: ${e.message}`);
        }
        sessions.delete(sessionId);
        return {ok: true};
    },

    // ── Auto Planning ───────────────────────────────────────────────────────────

    async aiAct({sessionId, prompt}) {
        await getSession(sessionId).agent.aiAct(prompt);
        return {ok: true};
    },

    // ── Instant Actions ─────────────────────────────────────────────────────────

    async aiTap(params) {
        const {sessionId, locate} = params;
        return invokeInstant(sessionId, 'aiTap', locate, params);
    },

    async aiInput(params) {
        const {sessionId, locate, value} = params;
        return invokeInstant(sessionId, 'aiInput', locate, params, [value]);
    },

    async aiClearInput(params) {
        const {sessionId, locate} = params;
        const agent = getSession(sessionId).agent;
        const options = extractInstantOptions(params);
        if (agent.aiClearInput) {
            if (Object.keys(options).length > 0) {
                await agent.aiClearInput(locate, options);
            } else {
                await agent.aiClearInput(locate);
            }
        }
        return {ok: true};
    },

    async aiScroll({sessionId, locate, direction, scrollType, distance, deepLocate, xpath, cacheable}) {
        const options = cleanOptions({scrollType, distance, direction, deepLocate, xpath, cacheable});
        await getSession(sessionId).agent.aiScroll(options, locate);
        return {ok: true};
    },

    async aiHover(params) {
        const {sessionId, locate} = params;
        return invokeInstant(sessionId, 'aiHover', locate, params);
    },

    async aiDoubleClick(params) {
        const {sessionId, locate} = params;
        const agent = getSession(sessionId).agent;
        const options = extractInstantOptions(params);
        if (agent.aiDoubleClick) {
            if (Object.keys(options).length > 0) {
                await agent.aiDoubleClick(locate, options);
            } else {
                await agent.aiDoubleClick(locate);
            }
        }
        return {ok: true};
    },

    async aiKeyboardPress(params) {
        const {sessionId, locate, keyName} = params;
        const options = extractInstantOptions(params);
        const agent = getSession(sessionId).agent;
        if (Object.keys(options).length > 0) {
            await agent.aiKeyboardPress(keyName, locate, options);
        } else {
            await agent.aiKeyboardPress(keyName, locate);
        }
        return {ok: true};
    },

    async aiRightClick(params) {
        const {sessionId, locate} = params;
        return invokeInstant(sessionId, 'aiRightClick', locate, params);
    },

    async aiAsk({sessionId, prompt}) {
        const data = await getSession(sessionId).agent.aiAsk(prompt);
        return {data};
    },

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

    // ── Page navigation (web-specific) ───────────────────────────────────────────

    async goto({sessionId, url}) {
        await getSession(sessionId).page.goto(url, {waitUntil: 'networkidle0'});
        return {ok: true};
    },

    async back({sessionId}) {
        await getSession(sessionId).page.goBack({waitUntil: 'networkidle0'});
        return {ok: true};
    },

    async forward({sessionId}) {
        await getSession(sessionId).page.goForward({waitUntil: 'networkidle0'});
        return {ok: true};
    },

    async reload({sessionId}) {
        await getSession(sessionId).page.reload({waitUntil: 'networkidle0'});
        return {ok: true};
    },

    async getCurrentUrl({sessionId}) {
        return {url: getSession(sessionId).page.url()};
    },

    async getCurrentTitle({sessionId}) {
        const title = await getSession(sessionId).page.title();
        return {title};
    },

    async setViewport({sessionId, width, height}) {
        await getSession(sessionId).page.setViewport({width, height});
        return {ok: true};
    },

    async newTab({sessionId, url}) {
        const session = getSession(sessionId);
        const page = await session.browser.newPage();
        attachDialogHandler(page, session.dialogAction || 'accept');
        if (url) {
            await page.goto(url, {waitUntil: 'networkidle0'});
        }
        session.page = page;
        session.agent = createPuppeteerAgent(page, session);
        return {ok: true};
    },

    async listTabs({sessionId}) {
        const session = getSession(sessionId);
        const pages = await session.browser.pages();
        const tabs = await Promise.all(pages.map(async (page, index) => ({
            index,
            url: page.url(),
            title: await page.title(),
            active: page === session.page,
        })));
        return {tabs};
    },

    async switchTab({sessionId, index, url}) {
        const session = getSession(sessionId);
        const pages = await session.browser.pages();
        let targetIndex = index;
        if (url !== null && url !== undefined) {
            targetIndex = pages.findIndex((page) => {
                const pageUrl = page.url();
                return pageUrl === url || pageUrl.includes(url);
            });
            if (targetIndex < 0) {
                throw new Error(`No tab matching url: ${url}`);
            }
        } else if (targetIndex === null || targetIndex === undefined) {
            throw new Error('switchTab requires index or url');
        } else if (targetIndex < 0 || targetIndex >= pages.length) {
            throw new Error(`Tab index out of range: ${index}`);
        }
        session.page = pages[targetIndex];
        session.agent = createPuppeteerAgent(session.page, session);
        return {ok: true, index: targetIndex};
    },

    async waitForSelector({sessionId, selector, timeoutMs, visible}) {
        const options = {timeout: timeoutMs ?? 30000};
        if (visible) {
            options.visible = true;
        }
        await getSession(sessionId).page.waitForSelector(selector, options);
        return {ok: true};
    },

    async waitForNavigation({sessionId, waitUntil, timeoutMs}) {
        await getSession(sessionId).page.waitForNavigation({
            waitUntil: waitUntil || 'networkidle0',
            timeout: timeoutMs ?? 30000,
        });
        return {ok: true};
    },

    async runScript({sessionId, script}) {
        const result = await getSession(sessionId).page.evaluate((code) => {
            try {
                // eslint-disable-next-line no-eval
                return eval(code);
            } catch (error) {
                if (error instanceof SyntaxError) {
                    // eslint-disable-next-line no-eval
                    eval(code);
                    return undefined;
                }
                throw error;
            }
        }, script);
        return {result};
    },

    async setCookies({sessionId, cookies}) {
        if (!Array.isArray(cookies) || cookies.length === 0) {
            throw new Error('setCookies requires a non-empty cookies array');
        }
        await getSession(sessionId).page.setCookie(...cookies);
        return {ok: true};
    },

    async getCookies({sessionId, urls}) {
        const page = getSession(sessionId).page;
        const cookies = urls && urls.length > 0
            ? await page.cookies(...urls)
            : await page.cookies();
        return {cookies};
    },

    async clearCookies({sessionId}) {
        const page = getSession(sessionId).page;
        const cookies = await page.cookies();
        if (cookies.length > 0) {
            await page.deleteCookie(...cookies);
        }
        return {ok: true};
    },

    async setInputFiles({sessionId, selector, paths}) {
        if (!selector) {
            throw new Error('setInputFiles requires selector');
        }
        if (!Array.isArray(paths) || paths.length === 0) {
            throw new Error('setInputFiles requires a non-empty paths array');
        }
        const page = getSession(sessionId).page;
        const element = await page.$(selector);
        if (!element) {
            throw new Error(`No element matching selector: ${selector}`);
        }
        await element.uploadFile(...paths);
        return {ok: true};
    },

    async closeTab({sessionId, index}) {
        const session = getSession(sessionId);
        const pages = await session.browser.pages();
        const idx = index !== null && index !== undefined
            ? index
            : pages.indexOf(session.page);
        if (idx < 0 || idx >= pages.length) {
            throw new Error(`Tab index out of range: ${index}`);
        }
        if (pages.length === 1) {
            throw new Error('Cannot close the last tab');
        }
        const pageToClose = pages[idx];
        const wasActive = pageToClose === session.page;
        await pageToClose.close();
        if (wasActive) {
            const remaining = await session.browser.pages();
            session.page = remaining[Math.min(idx, remaining.length - 1)];
            session.agent = createPuppeteerAgent(session.page, session);
        }
        return {ok: true};
    },

    // ── Shared helpers ────────────────────────────────────────────────────────────

    async getScreenshot({sessionId, fullPage}) {
        const base64 = await getSession(sessionId).page.screenshot({
            encoding: 'base64',
            fullPage: Boolean(fullPage),
        });
        return {screenshot: base64};
    },

    setAIActContext({sessionId, aiActionContext}) {
        const session = getSession(sessionId);
        session.aiActionContext = aiActionContext;
        session.agent.setAIActContext?.(aiActionContext);
        return {ok: true};
    },

    async runYaml({sessionId, yamlContent}) {
        const result = await getSession(sessionId).agent.runYaml(yamlContent);
        return {result};
    },

    getReportFile({sessionId}) {
        const reportPath = getSession(sessionId).agent.reportFile;
        return {reportPath: reportPath || null};
    },

    getStatus({sessionId}) {
        const session = getSession(sessionId);
        return {
            status: "connected",
            driver: session.driver,
            sessionId: sessionId
        };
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
