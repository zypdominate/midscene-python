"""MidsceneWebAgent：Python 侧网页 AI 操作接口（基于 midscene 共享底层）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ._internal.base_agent import BaseAgent
from ._internal.runtime import ServiceSpec
from .config import MidsceneConfig
from .drivers import PuppeteerDriver, WebDriver

#: Web 平台的 Node 服务定义（缓存在 ~/.midscene/web/node_service/）
WEB_SERVICE_SPEC = ServiceSpec(
    name="web",
    dist_name="midscene",
    source_dir=Path(__file__).parent / "_node_driver" / "web" / "service",
    label="@midscene/web",
)


class MidsceneWebAgent(BaseAgent):
    """AI 驱动的网页操作接口。

    继承自 :class:`midscene.BaseAgent`，复用全部跨平台 ``ai_*`` 方法，
    并扩展网页导航专有操作。默认使用 Puppeteer 驱动（首次运行会自动下载 Chromium）。
    """

    SERVICE_SPEC = WEB_SERVICE_SPEC

    def __init__(
            self,
            url: str | None = None,
            driver: WebDriver | None = None,
            config: MidsceneConfig | None = None,
    ):
        self._driver = driver or PuppeteerDriver()
        self._url = url
        create_params: dict[str, Any] = self._driver.to_create_params()
        if url:
            create_params["url"] = url
        super().__init__(config, create_params=create_params)

    def _on_session_created(self, result: dict[str, Any]) -> None:
        self._url = self.current_url()

    # ── 网页专有 AI 操作 ──────────────────────────────────────────────────────────

    def ai_hover(self, locate: str, **options: Any) -> None:
        """AI 定位并将鼠标悬停到元素上。"""
        self._rpc("aiHover", locate=locate, **self._pack_instant_options(**options))

    def ai_right_click(self, locate: str, **options: Any) -> None:
        """AI 定位并对元素执行右键点击（Web 专属，无法操作浏览器原生上下文菜单）。"""
        self._rpc("aiRightClick", locate=locate, **self._pack_instant_options(**options))

    # ── 页面导航 ──────────────────────────────────────────────────────────────────

    def goto(self, url: str) -> None:
        """导航到指定 URL。"""
        self._rpc("goto", url=url)
        self._url = url

    def back(self) -> None:
        """浏览器后退。"""
        self._rpc("back")
        self._url = self.current_url()

    def forward(self) -> None:
        """浏览器前进。"""
        self._rpc("forward")
        self._url = self.current_url()

    def reload(self) -> None:
        """刷新当前页面。"""
        self._rpc("reload")
        self._url = self.current_url()

    def current_url(self) -> str:
        """返回当前页面 URL。"""
        return self._rpc("getCurrentUrl").get("url", "")

    def current_title(self) -> str:
        """返回当前页面标题。"""
        return self._rpc("getCurrentTitle").get("title", "")

    def set_viewport(self, width: int, height: int) -> None:
        """设置视口尺寸。"""
        self._rpc("setViewport", width=width, height=height)

    # ── 多标签管理 ────────────────────────────────────────────────────────────────

    def new_tab(self, url: str | None = None) -> None:
        """打开新标签页并切换为当前操作对象（可选直接导航到 url）。"""
        self._rpc("newTab", url=url)
        if url:
            self._url = url
        else:
            self._url = self.current_url()

    def list_tabs(self) -> list[dict[str, Any]]:
        """列出浏览器中所有标签页（index / url / title / active）。"""
        return self._rpc("listTabs").get("tabs", [])

    def switch_tab(self, index: int) -> None:
        """切换到指定索引的标签页并重建 Midscene agent。"""
        self._rpc("switchTab", index=index)
        self._url = self.current_url()

    def close_tab(self, index: int | None = None) -> None:
        """关闭标签页；默认关闭当前活动标签。"""
        self._rpc("closeTab", index=index)
        self._url = self.current_url()
