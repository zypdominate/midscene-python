"""MidsceneWebAgent：Python 侧网页 AI 操作接口（基于 midscene 共享底层）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import node_runtime
from .base_agent import BaseAgent
from .config import MidsceneConfig
from .drivers import PuppeteerDriver, WebDriver
from .exceptions import MidsceneError
from .node_runtime import ServiceSpec

#: Web 平台的 Node 服务定义（缓存在 ~/.midscene/web/node_service/）
WEB_SERVICE_SPEC = ServiceSpec(
    name="web",
    source_dir=Path(__file__).parent / "node_services" / "web",
    label="@midscene/web",
)


class MidsceneWebAgent(BaseAgent):
    """AI 驱动的网页操作接口。

    继承自 :class:`midscene.BaseAgent`，复用全部跨平台 ``ai_*`` 方法，
    并扩展网页导航专有操作。默认使用 Puppeteer 驱动；所需浏览器在首次使用时
    自动下载到 ``~/.midscene/browsers/``（可用 ``MIDSCENE_BROWSERS_DIR`` 指定目录）。
    """

    SERVICE_SPEC = WEB_SERVICE_SPEC

    def __init__(
            self,
            url: str | None = None,
            driver: WebDriver | None = None,
            config: MidsceneConfig | None = None,
            *,
            cache: dict[str, Any] | None = None,
    ):
        """创建 Web Agent 会话。

        Args:
            url: 初始导航地址，可选。
            driver: Web 驱动实例，默认 :class:`PuppeteerDriver`。
            config: Midscene 模型配置，默认从环境变量读取。
            cache: Midscene 缓存配置，如 ``{"id": "my-cache", "strategy": "read-write"}``。
                省略或传 ``None`` 表示不启用缓存。
        """
        self._driver = driver or PuppeteerDriver()
        self._url = url
        create_params: dict[str, Any] = self._driver.to_create_params()
        if url:
            create_params["url"] = url
        if cache:
            create_params["cache"] = cache
        node_runtime.ensure_browser_installed(WEB_SERVICE_SPEC, create_params)
        super().__init__(config, create_params=create_params)

    def on_session_created(self, result: dict[str, Any]) -> None:
        self._url = self.current_url()

    # ── 网页专有 AI 操作 ──────────────────────────────────────────────────────────

    def ai_hover(self, locate: str, **options: Any) -> None:
        """AI 定位并将鼠标悬停到元素上。"""
        self.rpc("aiHover", locate=locate, **self.pack_instant_options(**options))

    def ai_right_click(self, locate: str, **options: Any) -> None:
        """AI 定位并对元素执行右键点击（Web 专属，无法操作浏览器原生上下文菜单）。"""
        self.rpc("aiRightClick", locate=locate, **self.pack_instant_options(**options))

    # ── 页面导航 ──────────────────────────────────────────────────────────────────

    def goto(self, url: str) -> None:
        """导航到指定 URL。"""
        self.rpc("goto", url=url)
        self._url = url

    def back(self) -> None:
        """浏览器后退。"""
        self.rpc("back")
        self._url = self.current_url()

    def forward(self) -> None:
        """浏览器前进。"""
        self.rpc("forward")
        self._url = self.current_url()

    def reload(self) -> None:
        """刷新当前页面。"""
        self.rpc("reload")
        self._url = self.current_url()

    def current_url(self) -> str:
        """返回当前页面 URL。"""
        return self.rpc("getCurrentUrl").get("url", "")

    def current_title(self) -> str:
        """返回当前页面标题。"""
        return self.rpc("getCurrentTitle").get("title", "")

    def set_viewport(self, width: int, height: int) -> None:
        """设置视口尺寸。"""
        self.rpc("setViewport", width=width, height=height)

    def wait_for_selector(
            self,
            selector: str,
            *,
            timeout_ms: int = 30000,
            visible: bool = False,
    ) -> None:
        """等待 CSS 选择器匹配的元素出现在页面中。"""
        self.rpc(
            "waitForSelector",
            selector=selector,
            timeoutMs=timeout_ms,
            visible=visible,
        )

    def wait_for_navigation(
            self,
            *,
            wait_until: str = "networkidle0",
            timeout_ms: int = 30000,
    ) -> None:
        """等待下一次页面导航完成（需在导航触发前或并发调用）。"""
        rpc_timeout = max(self.DEFAULT_TIMEOUT, timeout_ms // 1000 + 10)
        self.rpc(
            "waitForNavigation",
            timeout=rpc_timeout,
            waitUntil=wait_until,
            timeoutMs=timeout_ms,
        )

    def run_script(self, js: str) -> Any:
        """在页面上下文中执行 JavaScript 并返回结果（``page.evaluate``）。

        传入表达式（如 ``document.title``）或语句（如 ``window.location.href = '...'``）。
        """
        return self.rpc("runScript", script=js).get("result")

    # ── Cookie / 上传 ─────────────────────────────────────────────────────────────

    def set_cookies(self, cookies: list[dict[str, Any]]) -> None:
        """设置 Cookie（Puppeteer ``page.setCookie`` 格式）。

        每项至少包含 ``name`` / ``value``；跨域场景通常还需 ``domain`` / ``path``。
        """
        if not cookies:
            raise MidsceneError("set_cookies 需要非空 cookies 列表")
        self.rpc("setCookies", cookies=cookies)

    def get_cookies(self, urls: list[str] | None = None) -> list[dict[str, Any]]:
        """读取 Cookie；可选按 URL 过滤。"""
        return self.rpc("getCookies", urls=urls).get("cookies", [])

    def clear_cookies(self) -> None:
        """清除当前页面上下文中的全部 Cookie。"""
        self.rpc("clearCookies")

    def set_input_files(
            self,
            selector: str,
            paths: str | Path | list[str | Path],
    ) -> None:
        """向 ``input[type=file]`` 设置本地文件路径（CSS ``selector``）。"""
        if isinstance(paths, (str, Path)):
            path_list = [paths]
        else:
            path_list = list(paths)
        if not path_list:
            raise MidsceneError("set_input_files 需要至少一个文件路径")
        resolved = [str(Path(p).resolve()) for p in path_list]
        for path in resolved:
            if not Path(path).is_file():
                raise MidsceneError(f"文件不存在: {path}")
        self.rpc("setInputFiles", selector=selector, paths=resolved)

    # ── 多标签管理 ────────────────────────────────────────────────────────────────

    def new_tab(self, url: str | None = None) -> None:
        """打开新标签页并切换为当前操作对象（可选直接导航到 url）。"""
        self.rpc("newTab", url=url)
        if url:
            self._url = url
        else:
            self._url = self.current_url()

    def list_tabs(self) -> list[dict[str, Any]]:
        """列出浏览器中所有标签页（index / url / title / active）。"""
        return self.rpc("listTabs").get("tabs", [])

    def switch_tab(
            self,
            index: int | None = None,
            *,
            url: str | None = None,
    ) -> None:
        """切换到指定标签页并重建 Midscene agent。

        须指定 ``index`` 或 ``url`` 之一（不可同时指定）。
        ``url`` 按完整匹配或子串匹配查找标签页。
        """
        if (index is None) == (url is None):
            raise MidsceneError("switch_tab 需要指定 index 或 url 之一")
        params: dict[str, Any] = {"index": index} if index is not None else {"url": url}
        self.rpc("switchTab", **params)
        self._url = self.current_url()

    def close_tab(self, index: int | None = None) -> None:
        """关闭标签页；默认关闭当前活动标签。"""
        self.rpc("closeTab", index=index)
        self._url = self.current_url()
