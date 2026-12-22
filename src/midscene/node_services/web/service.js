/**
 * midscene-web Node.js RPC Service
 *
 * 作为 Python 侧 MidsceneWebAgent 的后端，通过 JSON-RPC 2.0 over HTTP 通信。
 * 由 Python 的 NodeService 启动，进程级单例，支持多 session 并发。
 *
 * createSession 按 driver 分支：
 *   - puppeteer（默认）：puppeteer.launch 或 puppeteer.connect({browserURL}) → PuppeteerAgent(page)
 *   - playwright：chromium/firefox/webkit.launch 或 chromium.connectOverCDP(endpoint)
 *     → PlaywrightAgent(page)（仅 chromium 支持 CDP 连接）。
 *   - bridge：占位，暂未实现。
 *
 * Puppeteer 与 Playwright 在标签页归属（browser vs. context）、Cookie（page vs.
 * context）、文件上传、截图编码、视口设置等 API 形状上不同，这些差异被收敛到
 * 下方的 `puppeteerOps` / `playwrightOps` 适配层，session 级 handler 一律通过
 * `session.ops.xxx(...)` 调用，不再对具体驱动做 if/else。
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
// 与 SDK 的运行目录对齐：SDK 把自身日志写在 <runDir>/log/，服务日志放同一目录。
const RUN_DIR = process.env.MIDSCENE_RUN_DIR
    ? path.resolve(process.cwd(), process.env.MIDSCENE_RUN_DIR)
    : process.cwd();
const LOG_DIR = path.join(RUN_DIR, "log");
const LOG_FILE = path.join(LOG_DIR, "midscene_web_service.log");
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
        context: params.context,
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

/** 按会话保存的配置重建 Agent（newTab / switchTab 共用；两端 Agent 构造参数形状一致） */
function buildAgentOptions(session) {
    return cleanOptions({
        aiActionContext: session.aiActionContext,
        forceSameTabNavigation: session.forceSameTabNavigation,
        enableTouchEventsInActionSpace: session.enableTouchEventsInActionSpace,
        waitForNetworkIdleTimeout: session.waitForNetworkIdleTimeout,
        cache: session.cache,
    });
}

function createPuppeteerAgent(page, session) {
    const {PuppeteerAgent} = require('@midscene/web/puppeteer');
    const options = buildAgentOptions(session);
    return Object.keys(options).length > 0
        ? new PuppeteerAgent(page, options)
        : new PuppeteerAgent(page);
}

function createPlaywrightAgent(page, session) {
    const {PlaywrightAgent} = require('@midscene/web/playwright');
    const options = buildAgentOptions(session);
    return Object.keys(options).length > 0
        ? new PlaywrightAgent(page, options)
        : new PlaywrightAgent(page);
}

/** 按 session.driver 分发创建 Agent（newTab / switchTab / closeTab 共用） */
function createAgentForSession(page, session) {
    return session.driver === 'playwright'
        ? createPlaywrightAgent(page, session)
        : createPuppeteerAgent(page, session);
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
    if (!session.progress) {
        session.progress = [];
    }
    detachProgress(session);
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

/** 重建 Agent 并重新订阅进度（切换标签后 agent 会换新，进度订阅必须跟着换） */
function resetSessionAgent(page, session) {
    session.agent = createAgentForSession(page, session);
    attachProgress(session);
}

/** 处理原生 alert/confirm/prompt，避免阻塞后续操作（Puppeteer / Playwright 形状一致） */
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

/** goto/reload/back/forward/waitForNavigation 的默认 waitUntil 取值按驱动不同 */
function defaultWaitUntil(driver) {
    return driver === 'playwright' ? 'networkidle' : 'networkidle0';
}

// ─── 驱动差异适配层：标签页归属、Cookie、上传、截图、视口按驱动分别实现 ─────────

const puppeteerOps = {
    async newPage(session) {
        return session.browser.newPage();
    },
    async pages(session) {
        return session.browser.pages();
    },
    async getCookies(session, urls) {
        return urls && urls.length > 0
            ? session.page.cookies(...urls)
            : session.page.cookies();
    },
    async setCookies(session, cookies) {
        await session.page.setCookie(...cookies);
    },
    async clearCookies(session) {
        const cookies = await session.page.cookies();
        if (cookies.length > 0) {
            await session.page.deleteCookie(...cookies);
        }
    },
    async setInputFiles(session, selector, paths) {
        const element = await session.page.$(selector);
        if (!element) {
            throw new Error(`No element matching selector: ${selector}`);
        }
        await element.uploadFile(...paths);
    },
    async screenshotBase64(session, fullPage) {
        return session.page.screenshot({encoding: 'base64', fullPage: Boolean(fullPage)});
    },
    async setViewport(session, width, height) {
        await session.page.setViewport({width, height});
    },
    async closeBrowser(session) {
        if (session.ownsBrowser) {
            await session.browser.close?.();
        } else {
            await session.browser.disconnect?.();
        }
    },
};

const playwrightOps = {
    async newPage(session) {
        return session.context.newPage();
    },
    async pages(session) {
        return session.context.pages();
    },
    async getCookies(session, urls) {
        return session.context.cookies(urls && urls.length > 0 ? urls : undefined);
    },
    async setCookies(session, cookies) {
        await session.context.addCookies(cookies);
    },
    async clearCookies(session) {
        await session.context.clearCookies();
    },
    async setInputFiles(session, selector, paths) {
        await session.page.setInputFiles(selector, paths);
    },
    async screenshotBase64(session, fullPage) {
        const buffer = await session.page.screenshot({fullPage: Boolean(fullPage)});
        return buffer.toString('base64');
    },
    async setViewport(session, width, height) {
        await session.page.setViewportSize({width, height});
    },
    async closeBrowser(session) {
        // Playwright 的 Browser 没有 disconnect()；无论是否自己启动的浏览器，
        // close() 都只清理本连接创建的 context/page，语义上等价于 Puppeteer 的
        // disconnect()（不会杀掉 CDP 连接场景下用户已有的浏览器进程）。
        await session.browser.close?.();
    },
};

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
        cache,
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
        await page.goto(url, {waitUntil: defaultWaitUntil('puppeteer')});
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
        cache,
        ops: puppeteerOps,
    };
    resetSessionAgent(page, session);
    return session;
}

// ─── Playwright 驱动 ─────────────────────────────────────────────────────────

async function createPlaywrightSession(params) {
    const playwright = require('playwright');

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
        cache,
        browserType,
    } = params;

    const engineName = browserType || 'chromium';
    const engine = playwright[engineName];
    if (!engine) {
        throw new Error(`Unknown Playwright browserType: ${engineName}`);
    }

    let browser;
    let ownsBrowser = true;
    if (cdpEndpoint) {
        if (engineName !== 'chromium') {
            throw new Error(
                'Playwright CDP connection (cdp_endpoint) is only supported with browser_type="chromium"'
            );
        }
        browser = await playwright.chromium.connectOverCDP(cdpEndpoint);
        ownsBrowser = false;
    } else {
        const launchArgs = customArgs
            || (engineName === 'chromium' ? ['--no-sandbox', '--disable-setuid-sandbox'] : undefined);
        browser = await engine.launch(cleanOptions({
            headless: headless !== false,
            args: launchArgs,
            slowMo,
            executablePath,
        }));
    }

    let context;
    if (!ownsBrowser) {
        // CDP 连接场景：复用浏览器已有的第一个 context，而非新建（新建的 context
        // 在断开时会被 close() 清理，复用已有的则更贴近“接管已打开的浏览器”语义）。
        const existingContexts = browser.contexts();
        context = existingContexts.length > 0 ? existingContexts[0] : await browser.newContext();
    } else {
        context = await browser.newContext(cleanOptions({
            viewport: viewport || null,
            userAgent,
            locale,
        }));
    }

    const existingPages = context.pages();
    const page = existingPages.length > 0 ? existingPages[0] : await context.newPage();
    const resolvedDialogAction = dialogAction === 'dismiss' ? 'dismiss' : 'accept';
    attachDialogHandler(page, resolvedDialogAction);

    if (url) {
        await page.goto(url, {waitUntil: defaultWaitUntil('playwright')});
    }

    const session = {
        browser,
        context,
        page,
        ownsBrowser,
        driver: 'playwright',
        aiActionContext,
        forceSameTabNavigation,
        enableTouchEventsInActionSpace,
        waitForNetworkIdleTimeout,
        dialogAction: resolvedDialogAction,
        cache,
        ops: playwrightOps,
    };
    resetSessionAgent(page, session);
    return session;
}

async function createSessionByDriver(params) {
    const driver = params.driver || 'puppeteer';
    if (driver === 'puppeteer') {
        return createPuppeteerSession(params);
    }
    if (driver === 'playwright') {
        return createPlaywrightSession(params);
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
        detachProgress(session);
        try {
            await session.agent.destroy?.();
        } catch (e) {
            log(`Error destroying agent: ${e.message}`);
        }
        try {
            await session.ops.closeBrowser(session);
        } catch (e) {
            log(`Error closing browser: ${e.message}`);
        }
        sessions.delete(sessionId);
        return {ok: true};
    },

    // ── Auto Planning ───────────────────────────────────────────────────────────

    async aiAct(params) {
        const {sessionId, prompt} = params;
        const session = getSession(sessionId);
        // 缓冲只保留本次 aiAct 的事件：Python 侧在调用结束后一次性取回，不需要跨调用游标。
        session.progress = [];
        const agent = session.agent;
        const options = extractAiActOptions(params);
        const result = Object.keys(options).length > 0
            ? await agent.aiAct(prompt, options)
            : await agent.aiAct(prompt);
        return {ok: true, result: result ?? null};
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

    async aiScroll(params) {
        const {sessionId, locate, direction, scrollType, distance} = params;
        const options = cleanOptions({
            scrollType,
            distance,
            direction,
            ...extractInstantOptions(params),
        });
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
        const session = getSession(sessionId);
        await session.page.goto(url, {waitUntil: defaultWaitUntil(session.driver)});
        return {ok: true};
    },

    async back({sessionId}) {
        const session = getSession(sessionId);
        await session.page.goBack({waitUntil: defaultWaitUntil(session.driver)});
        return {ok: true};
    },

    async forward({sessionId}) {
        const session = getSession(sessionId);
        await session.page.goForward({waitUntil: defaultWaitUntil(session.driver)});
        return {ok: true};
    },

    async reload({sessionId}) {
        const session = getSession(sessionId);
        await session.page.reload({waitUntil: defaultWaitUntil(session.driver)});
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
        const session = getSession(sessionId);
        await session.ops.setViewport(session, width, height);
        return {ok: true};
    },

    async newTab({sessionId, url}) {
        const session = getSession(sessionId);
        const page = await session.ops.newPage(session);
        attachDialogHandler(page, session.dialogAction || 'accept');
        if (url) {
            await page.goto(url, {waitUntil: defaultWaitUntil(session.driver)});
        }
        session.page = page;
        resetSessionAgent(page, session);
        return {ok: true};
    },

    async listTabs({sessionId}) {
        const session = getSession(sessionId);
        const pages = await session.ops.pages(session);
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
        const pages = await session.ops.pages(session);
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
        resetSessionAgent(session.page, session);
        return {ok: true, index: targetIndex};
    },

    async waitForSelector({sessionId, selector, timeoutMs, visible}) {
        const session = getSession(sessionId);
        const options = {timeout: timeoutMs ?? 30000};
        if (visible) {
            if (session.driver === 'playwright') {
                options.state = 'visible';
            } else {
                options.visible = true;
            }
        }
        await session.page.waitForSelector(selector, options);
        return {ok: true};
    },

    async waitForNavigation({sessionId, waitUntil, timeoutMs}) {
        const session = getSession(sessionId);
        await session.page.waitForNavigation({
            waitUntil: waitUntil || defaultWaitUntil(session.driver),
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
        const session = getSession(sessionId);
        await session.ops.setCookies(session, cookies);
        return {ok: true};
    },

    async getCookies({sessionId, urls}) {
        const session = getSession(sessionId);
        const cookies = await session.ops.getCookies(session, urls);
        return {cookies};
    },

    async clearCookies({sessionId}) {
        const session = getSession(sessionId);
        await session.ops.clearCookies(session);
        return {ok: true};
    },

    async setInputFiles({sessionId, selector, paths}) {
        if (!selector) {
            throw new Error('setInputFiles requires selector');
        }
        if (!Array.isArray(paths) || paths.length === 0) {
            throw new Error('setInputFiles requires a non-empty paths array');
        }
        const session = getSession(sessionId);
        await session.ops.setInputFiles(session, selector, paths);
        return {ok: true};
    },

    async closeTab({sessionId, index}) {
        const session = getSession(sessionId);
        const pages = await session.ops.pages(session);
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
            const remaining = await session.ops.pages(session);
            session.page = remaining[Math.min(idx, remaining.length - 1)];
            resetSessionAgent(session.page, session);
        }
        return {ok: true};
    },

    // ── Shared helpers ────────────────────────────────────────────────────────────

    async getScreenshot({sessionId, fullPage}) {
        const session = getSession(sessionId);
        const base64 = await session.ops.screenshotBase64(session, fullPage);
        return {screenshot: base64};
    },

    setAIActContext({sessionId, aiActionContext}) {
        const session = getSession(sessionId);
        session.aiActionContext = aiActionContext;
        session.agent.setAIActContext?.(aiActionContext);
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

    // ── 可观测性（用量 / 报告 / 进度 / 能力）──────────────────────────────────

    /** agent.metrics - 当前 agent 累计的 LLM 用量（切换标签重建 agent 后会从头计） */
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
     * agent.getActionSpace() - 当前页面支持的动作清单。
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
