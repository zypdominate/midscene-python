"""
midscene-web 测试

  Level 1 - Node 服务启动 + RPC ping（无需浏览器、无需 AI Key）
    首次运行需联网：下载 Node/npm，并 npm install @midscene/web + puppeteer
    （puppeteer 会下载约 150MB Chromium）。

  Level 2 - 浏览器控制（真实 Chromium，无需 AI Key）
    导航、多标签、驱动参数等确定性操作，用占位 config + 真实浏览器即可断言。
    仍需已安装 Chromium，故标记 pytest.mark.web。

  Level 3 - 完整网页 AI 操作（需要 AI Key + 已安装 Chromium）
    ai_right_click、instant action options 等，使用真实模型执行，pytest.mark.web。

约定：全部为实战测试，不使用 mock；Level 2/3 均驱动真实浏览器，访问业界常用的
公开测试站点（需联网）。

经典测试站点（本文件所用）：
  - example.com              IANA 保留示例域，最基础的导航/标题断言
  - iana.org/domains/example   与 example.com 配套的说明页，用于历史前进后退
  - httpbin.org/html           HTTP 调试服务，用于多标签页场景
  - the-internet.herokuapp.com Selenium 官方教程配套站（右键菜单 /context_menu）
  - selenium.dev/.../web-form  Selenium 官方表单页，用于点击 / xpath 实战

运行：
  pytest tests/test_web_service.py -v -s -k "not web"     # 仅 Level 1
  pytest tests/test_web_service.py -v -s -m web           # Level 2 + 3（需 Chromium/AI）
"""

from __future__ import annotations

import base64
import tempfile
import threading
import time
import uuid
from collections.abc import Generator
from pathlib import Path

import pytest
import requests

from midscene import MidsceneConfig, MidsceneWebAgent, PlaywrightDriver, PuppeteerDriver
from midscene.agent_web import WEB_SERVICE_SPEC
from midscene.exceptions import MidsceneError
from midscene.node_service import NodeService, get_service, reset_service

web_mark = pytest.mark.web


def _get_service(config: MidsceneConfig) -> NodeService:
    return get_service(WEB_SERVICE_SPEC, config)


def _reset_service() -> None:
    reset_service(WEB_SERVICE_SPEC.name)


# 业界常用的公开 Web 自动化测试站点
EXAMPLE_COM = "https://example.com"
IANA_EXAMPLE = "https://www.iana.org/domains/example"
HTTPBIN_HTML = "https://httpbin.org/html"
CONTEXT_MENU = "https://the-internet.herokuapp.com/context_menu"
UPLOAD_PAGE = "https://the-internet.herokuapp.com/upload"
SELENIUM_WEB_FORM = "https://www.selenium.dev/selenium/web/web-form.html"


class TestDriverConstruction:
    """纯单元测试：驱动构造与序列化形状，无需 Node 服务或真实浏览器。"""

    def test_playwright_driver_to_create_params_shape(self):
        """PlaywrightDriver 已是真实实现，序列化形状应与 PuppeteerDriver 对称。"""
        driver = PlaywrightDriver(
            headless=False,
            viewport={"width": 1024, "height": 768},
            browser_type="firefox",
        )
        params = driver.to_create_params()
        assert params == {
            "driver": "playwright",
            "headless": False,
            "viewport": {"width": 1024, "height": 768},
            "browserType": "firefox",
        }

    def test_playwright_driver_default_browser_type_is_chromium(self):
        assert PlaywrightDriver().to_create_params()["browserType"] == "chromium"


class TestWebNodeServiceStartup:
    """验证 Web Node RPC 服务能正常启动并响应 ping（不创建浏览器会话）。"""

    def setup_method(self):
        _reset_service()

    def teardown_method(self):
        _reset_service()

    def test_service_starts_and_pings(self, fixture_dummy_config):
        config = fixture_dummy_config
        mgr = _get_service(config)
        mgr.ensure_started()

        assert mgr.port > 0
        resp = requests.post(
            f"http://127.0.0.1:{mgr.port}/rpc",
            json={
                "jsonrpc": "2.0",
                "id": str(uuid.uuid4()),
                "method": "ping",
                "params": {},
            },
            timeout=10,
        )
        data = resp.json()
        assert data["result"]["pong"] is True
        print(f"\n  web service ping → {data['result']}")

    def test_unknown_method_returns_rpc_error(self, fixture_dummy_config):
        config = fixture_dummy_config
        mgr = _get_service(config)
        mgr.ensure_started()
        resp = requests.post(
            f"http://127.0.0.1:{mgr.port}/rpc",
            json={
                "jsonrpc": "2.0",
                "id": "x",
                "method": "nonExistentMethod",
                "params": {},
            },
            timeout=10,
        )
        assert resp.status_code == 200
        assert resp.json()["error"]["code"] == -32601


# ─────────────────────────────────────────────────────────────────────────────
# fixtures
# ─────────────────────────────────────────────────────────────────────────────


@pytest.fixture(params=["puppeteer", "playwright"])
def browser_agent(
        request: pytest.FixtureRequest, fixture_dummy_config: MidsceneConfig,
) -> Generator[MidsceneWebAgent]:
    """浏览器控制类操作（导航/标签/视口）不触发 AI，用占位 config + 真实浏览器即可。

    对 puppeteer / playwright 两个驱动各跑一遍，验证两端行为一致。
    """
    driver = PuppeteerDriver() if request.param == "puppeteer" else PlaywrightDriver()
    agent = MidsceneWebAgent(driver=driver, config=fixture_dummy_config)
    try:
        yield agent
    finally:
        agent.destroy()


@pytest.fixture
def ai_web_agent() -> Generator[MidsceneWebAgent]:
    """需要真实模型的 AI 操作用；缺少 MIDSCENE_MODEL_* 时自动跳过。

    真实模型配置与 Level 2 的占位配置不能共用同一个 Node 进程（模型环境变量在启动时
    注入，:func:`get_service` 遇到不同 config 会 fail-loud），所以这里前后都重置服务。
    """
    try:
        config = MidsceneConfig()
    except Exception as exc:  # noqa: BLE001 - 环境缺失即跳过
        pytest.skip(f"该用例需要 MIDSCENE_MODEL_* 环境变量: {exc}")
    _reset_service()
    agent = MidsceneWebAgent(config=config)
    try:
        yield agent
    finally:
        agent.destroy()
        _reset_service()


# ─────────────────────────────────────────────────────────────────────────────
# Level 2 - 浏览器控制（真实浏览器，确定性断言，无需 AI Key）
# ─────────────────────────────────────────────────────────────────────────────


@web_mark
class TestWebNavigation:
    """goto / back / forward / reload / current_url / current_title 实战。"""

    def test_goto_updates_url_and_title(self, browser_agent: MidsceneWebAgent):
        browser_agent.goto(EXAMPLE_COM)
        assert browser_agent.current_title() == "Example Domain"
        assert "example.com" in browser_agent.current_url()

    def test_history_back_forward_reload(self, browser_agent: MidsceneWebAgent):
        browser_agent.goto(EXAMPLE_COM)
        browser_agent.goto(IANA_EXAMPLE)
        assert "Example" in browser_agent.current_title()

        browser_agent.back()
        assert browser_agent.current_title() == "Example Domain"

        browser_agent.forward()
        assert "Example" in browser_agent.current_title()

        browser_agent.reload()
        assert "iana.org" in browser_agent.current_url()
        print(f"\n  navigation ok → {browser_agent.current_title()}")

    def test_wait_for_selector(self, browser_agent: MidsceneWebAgent):
        browser_agent.goto(EXAMPLE_COM)
        # example.com 已改版：正文不再有 <h1>，改为静态 <p> + 脚本插入的多语言 <p>
        browser_agent.wait_for_selector("p", visible=True)
        first_paragraph = browser_agent.run_script("document.querySelector('p').textContent")
        assert first_paragraph.strip()

    def test_wait_for_navigation(self, browser_agent: MidsceneWebAgent):
        browser_agent.goto(EXAMPLE_COM)

        nav_error: list[BaseException] = []

        def wait_for_nav() -> None:
            try:
                browser_agent.wait_for_navigation(timeout_ms=15000)
            except BaseException as exc:  # noqa: BLE001 - collect for main thread
                nav_error.append(exc)

        waiter = threading.Thread(target=wait_for_nav)
        waiter.start()
        time.sleep(0.2)
        browser_agent.run_script(f"window.location.href = {IANA_EXAMPLE!r}")
        waiter.join(timeout=20)
        assert not nav_error, nav_error[0] if nav_error else None
        assert "iana.org" in browser_agent.current_url()

    def test_run_script(self, browser_agent: MidsceneWebAgent):
        browser_agent.goto(EXAMPLE_COM)
        assert browser_agent.run_script("document.title") == "Example Domain"
        assert browser_agent.run_script("typeof window") == "object"


@web_mark
class TestWebTabManagement:
    """new_tab / list_tabs / switch_tab / close_tab 实战。"""

    def test_open_switch_close_tabs(self, browser_agent: MidsceneWebAgent):
        browser_agent.goto(EXAMPLE_COM)

        # 新开标签并自动切换为当前操作对象
        browser_agent.new_tab(HTTPBIN_HTML)
        tabs = browser_agent.list_tabs()
        assert len(tabs) == 2
        assert "httpbin.org" in browser_agent.current_url()

        active = [t for t in tabs if t.get("active")]
        assert len(active) == 1
        assert "httpbin.org" in active[0]["url"]
        print(f"\n  tabs after new_tab → {[t['title'] for t in tabs]}")

        # 切回第一个标签（按 index）
        browser_agent.switch_tab(0)
        assert browser_agent.current_title() == "Example Domain"

        # 再切到 httpbin（按 url 子串）
        browser_agent.switch_tab(url="httpbin.org")
        assert "httpbin.org" in browser_agent.current_url()

        browser_agent.switch_tab(0)

        # 关闭第二个标签，仅剩一个
        browser_agent.close_tab(1)
        remaining = browser_agent.list_tabs()
        assert len(remaining) == 1
        assert remaining[0]["title"] == "Example Domain"

    def test_close_active_tab_defaults_to_current(self, browser_agent: MidsceneWebAgent):
        browser_agent.goto(EXAMPLE_COM)
        browser_agent.new_tab(HTTPBIN_HTML)
        assert len(browser_agent.list_tabs()) == 2

        # 不传 index 时关闭当前活动标签（httpbin），焦点回到 example.com
        browser_agent.close_tab()
        remaining = browser_agent.list_tabs()
        assert len(remaining) == 1
        assert remaining[0]["title"] == "Example Domain"
        assert browser_agent.current_title() == "Example Domain"


# ─────────────────────────────────────────────────────────────────────────────
# Level 2 - PuppeteerDriver 扩展参数（真实浏览器按参数启动）
# ─────────────────────────────────────────────────────────────────────────────


@web_mark
class TestPuppeteerDriverOptions:
    """扩展的 PuppeteerDriver 选项应能真实透传到浏览器启动并正常工作。"""

    def test_session_starts_with_extended_options(self, fixture_dummy_config: MidsceneConfig):
        driver = PuppeteerDriver(
            viewport={"width": 1024, "height": 768},
            slow_mo=1,
            args=["--no-sandbox", "--disable-gpu"],
            locale="zh-CN",
        )
        agent = MidsceneWebAgent(driver=driver, config=fixture_dummy_config)
        try:
            agent.goto(EXAMPLE_COM)
            assert agent.current_title() == "Example Domain"
        finally:
            agent.destroy()

    def test_initial_url_in_constructor(self, fixture_dummy_config: MidsceneConfig):
        agent = MidsceneWebAgent(EXAMPLE_COM, config=fixture_dummy_config)
        try:
            assert agent.current_title() == "Example Domain"
        finally:
            agent.destroy()


# ─────────────────────────────────────────────────────────────────────────────
# Level 2 - PlaywrightDriver 扩展参数（真实浏览器按参数启动，对称于 Puppeteer 用例）
# ─────────────────────────────────────────────────────────────────────────────


@web_mark
class TestPlaywrightDriverOptions:
    """扩展的 PlaywrightDriver 选项（browser_type / viewport 等）应能真实透传并正常工作。"""

    def test_session_starts_with_extended_options(self, fixture_dummy_config: MidsceneConfig):
        driver = PlaywrightDriver(
            browser_type="chromium",
            viewport={"width": 1024, "height": 768},
            slow_mo=1,
            args=["--no-sandbox", "--disable-gpu"],
            locale="zh-CN",
        )
        agent = MidsceneWebAgent(driver=driver, config=fixture_dummy_config)
        try:
            agent.goto(EXAMPLE_COM)
            assert agent.current_title() == "Example Domain"
        finally:
            agent.destroy()

    def test_initial_url_in_constructor(self, fixture_dummy_config: MidsceneConfig):
        agent = MidsceneWebAgent(EXAMPLE_COM, driver=PlaywrightDriver(), config=fixture_dummy_config)
        try:
            assert agent.current_title() == "Example Domain"
        finally:
            agent.destroy()

    def test_unknown_browser_type_raises(self, fixture_dummy_config: MidsceneConfig):
        # 浏览器探测（ensure_browser）先于建会话执行，未知引擎在探测阶段就报错，
        # 不会走到 Node 服务的 RPC，所以这里断言基类 MidsceneError 而非 MidsceneRPCError。
        with pytest.raises(MidsceneError, match="Unknown Playwright browserType"):
            MidsceneWebAgent(
                driver=PlaywrightDriver(browser_type="not-a-real-engine"),
                config=fixture_dummy_config,
            )


# ─────────────────────────────────────────────────────────────────────────────
# Level 2 - Cookie / 截图 / 对话框 / 文件上传
# ─────────────────────────────────────────────────────────────────────────────


@web_mark
class TestWebEngineeringApis:
    """迭代 B：Cookie、全页截图、对话框策略、文件上传。"""

    def test_cookies_set_get_clear(self, browser_agent: MidsceneWebAgent):
        browser_agent.goto(EXAMPLE_COM)
        browser_agent.set_cookies(
            [
                {
                    "name": "midscene_test",
                    "value": "cookie_v1",
                    "domain": "example.com",
                    "path": "/",
                }
            ]
        )
        cookies = browser_agent.get_cookies()
        matched = [c for c in cookies if c.get("name") == "midscene_test"]
        assert len(matched) == 1
        assert matched[0]["value"] == "cookie_v1"

        browser_agent.clear_cookies()
        remaining = [
            c for c in browser_agent.get_cookies() if c.get("name") == "midscene_test"
        ]
        assert remaining == []

    def test_set_cookies_rejects_empty(self, browser_agent: MidsceneWebAgent):
        with pytest.raises(MidsceneError, match="非空"):
            browser_agent.set_cookies([])

    def test_full_page_screenshot(self, browser_agent: MidsceneWebAgent):
        browser_agent.goto(EXAMPLE_COM)
        viewport = browser_agent.get_screenshot()
        full = browser_agent.get_screenshot(full_page=True)
        assert viewport and full
        # base64 PNG 可解码
        assert base64.b64decode(full, validate=False)[:8] == b"\x89PNG\r\n\x1a\n"

    def test_dialog_accept_and_dismiss(self, fixture_dummy_config: MidsceneConfig):
        accept_agent = MidsceneWebAgent(config=fixture_dummy_config)
        try:
            accept_agent.goto(EXAMPLE_COM)
            assert accept_agent.run_script("window.confirm('ok?')") is True
        finally:
            accept_agent.destroy()

        dismiss_agent = MidsceneWebAgent(
            driver=PuppeteerDriver(dialog_action="dismiss"),
            config=fixture_dummy_config,
        )
        try:
            dismiss_agent.goto(EXAMPLE_COM)
            assert dismiss_agent.run_script("window.confirm('ok?')") is False
        finally:
            dismiss_agent.destroy()

    def test_set_input_files(self, browser_agent: MidsceneWebAgent):
        with tempfile.NamedTemporaryFile(
                mode="w", suffix=".txt", delete=False, encoding="utf-8"
        ) as tmp:
            tmp.write("midscene upload fixture")
            upload_path = Path(tmp.name)
        try:
            browser_agent.goto(UPLOAD_PAGE)
            browser_agent.wait_for_selector("#file-upload")
            browser_agent.set_input_files("#file-upload", upload_path)
            # 提交后页面显示 Uploaded Files
            browser_agent.run_script("document.querySelector('#file-submit').click()")
            browser_agent.wait_for_selector("#uploaded-files", timeout_ms=15000)
            text = browser_agent.run_script(
                "document.querySelector('#uploaded-files').textContent"
            )
            assert upload_path.name in str(text)
        finally:
            upload_path.unlink(missing_ok=True)


# ─────────────────────────────────────────────────────────────────────────────
# Level 2 - Cache 配置透传（无需 AI Key：仅验证创建/落盘链路，不验证真实命中）
# ─────────────────────────────────────────────────────────────────────────────


@web_mark
class TestWebCacheConfig:
    """cache 配置透传与 flush_cache() 链路（真实缓存命中依赖 AI 调用，不在此覆盖）。"""

    def test_session_with_cache_config_and_flush(
            self, fixture_dummy_config: MidsceneConfig, tmp_path: Path,
    ):
        agent = MidsceneWebAgent(
            config=fixture_dummy_config,
            cache={"id": "pytest-web-cache", "cacheDir": str(tmp_path)},
        )
        try:
            agent.goto(EXAMPLE_COM)
            assert agent.current_title() == "Example Domain"
            agent.flush_cache()  # 不应抛异常，即便本次会话未产生任何缓存条目
        finally:
            agent.destroy()

    def test_session_without_cache_still_works(self, fixture_dummy_config: MidsceneConfig):
        """cache 省略时行为不变（默认不启用缓存）。"""
        agent = MidsceneWebAgent(config=fixture_dummy_config)
        try:
            agent.goto(EXAMPLE_COM)
            agent.flush_cache()  # 未配置 cache 时也应是安全的空操作
        finally:
            agent.destroy()


# ─────────────────────────────────────────────────────────────────────────────
# Level 3 - AI 实战（需要真实模型 Key）
# ─────────────────────────────────────────────────────────────────────────────


@web_mark
class TestWebAiActions:
    """ai_right_click 与 instant action options 的真实模型实战。"""

    def test_goto_and_assert(self, ai_web_agent: MidsceneWebAgent):
        ai_web_agent.goto(EXAMPLE_COM)
        ai_web_agent.ai_assert("页面是示例域名的说明页，正文提到该域名用于文档示例")

    def test_ai_right_click_on_context_menu_page(self, ai_web_agent: MidsceneWebAgent):
        # the-internet.herokuapp.com/context_menu
        # #hot-spot 右键会触发 oncontextmenu → window.alert('You selected a context menu')
        # 虚线框内无文字，需用 xpath 定位；alert 由 Node 服务自动 accept
        ai_web_agent.goto(CONTEXT_MENU)
        ai_web_agent.ai_right_click(
            "instructions 下方 id 为 hot-spot 的虚线边框空白区域",
            xpath="//div[@id='hot-spot']",
        )
        assert "context_menu" in ai_web_agent.current_url()
        ai_web_agent.ai_assert("页面仍显示 Context Menu 标题和虚线框区域")

    def test_ai_tap_submit_on_selenium_web_form(self, ai_web_agent: MidsceneWebAgent):
        # selenium.dev 官方 Web Form 示例页
        ai_web_agent.goto(SELENIUM_WEB_FORM)
        ai_web_agent.ai_tap("Submit 提交按钮", xpath="//button[@type='submit']")
        ai_web_agent.ai_assert("页面显示表单已成功提交，或 URL 已跳转到 submitted 页面")

    def test_ai_tap_with_deep_locate_on_selenium_web_form(self, ai_web_agent: MidsceneWebAgent):
        ai_web_agent.goto(SELENIUM_WEB_FORM)
        ai_web_agent.ai_tap("Submit 提交按钮", deep_locate=True)
        ai_web_agent.ai_assert("页面显示表单已成功提交，或 URL 已跳转到 submitted 页面")
