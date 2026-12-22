"""
Web 自动化驱动抽象。

每个驱动负责把自身配置序列化为传给 Node 服务 ``createSession`` 的参数
（``to_create_params``）。Puppeteer / Playwright 均已实现；两者在浏览器标签页归属、
Cookie、文件上传、截图、视口等能力上的差异见各驱动类的 docstring。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


class WebDriver(Protocol):
    """Web 驱动协议：只要能给出 ``createSession`` 参数就算一个驱动。

    结构化类型，不要求继承；自定义驱动实现 ``to_create_params`` 即可直接传给
    :class:`~midscene.MidsceneWebAgent`。
    """

    def to_create_params(self) -> dict[str, Any]:
        ...


def omit_none(params: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in params.items() if v is not None}


@dataclass
class PuppeteerDriver:
    """Puppeteer 驱动（默认）。

    Args:
        headless: 是否无头模式运行（默认 True）。
        viewport: 视口尺寸，如 ``{"width": 1280, "height": 800}``。
        cdp_endpoint: 若提供，则通过 ``puppeteer.connect({browserURL})`` 连接到
            已存在的浏览器（如 ``http://127.0.0.1:9222``），而非启动新实例。
        slow_mo: 每个 Puppeteer 操作延迟毫秒数，便于调试录屏。
        executable_path: 自定义 Chrome/Chromium 可执行文件路径。
        args: 传给 ``puppeteer.launch`` 的额外启动参数（默认含 sandbox 相关参数）。
        user_agent: 覆盖页面 User-Agent。
        locale: 设置 ``Accept-Language`` 请求头（如 ``zh-CN,zh``）。
        force_same_tab_navigation: 传给 ``PuppeteerAgent``，限制链接在当前标签打开。
        enable_touch_events_in_action_space: 启用触摸手势 action space（H5 场景）。
        wait_for_network_idle_timeout: ``PuppeteerAgent`` 网络空闲等待超时（毫秒）。
        dialog_action: 原生 ``alert`` / ``confirm`` / ``prompt`` 的处理方式，
            ``"accept"``（默认）或 ``"dismiss"``。
    """

    headless: bool = True
    viewport: dict[str, int] | None = None
    cdp_endpoint: str | None = None
    slow_mo: int | None = None
    executable_path: str | None = None
    args: list[str] | None = field(default=None)
    user_agent: str | None = None
    locale: str | None = None
    force_same_tab_navigation: bool | None = None
    enable_touch_events_in_action_space: bool | None = None
    wait_for_network_idle_timeout: int | None = None
    dialog_action: str | None = None

    driver_name = "puppeteer"

    def to_create_params(self) -> dict[str, Any]:
        return omit_none({
            "driver": self.driver_name,
            "headless": self.headless,
            "viewport": self.viewport,
            "cdpEndpoint": self.cdp_endpoint,
            "slowMo": self.slow_mo,
            "executablePath": self.executable_path,
            "args": self.args,
            "userAgent": self.user_agent,
            "locale": self.locale,
            "forceSameTabNavigation": self.force_same_tab_navigation,
            "enableTouchEventsInActionSpace": self.enable_touch_events_in_action_space,
            "waitForNetworkIdleTimeout": self.wait_for_network_idle_timeout,
            "dialogAction": self.dialog_action,
        })


@dataclass
class PlaywrightDriver:
    """Playwright 驱动，功能对齐 :class:`PuppeteerDriver`。

    Args:
        headless: 是否无头模式运行（默认 True）。
        viewport: 视口尺寸，如 ``{"width": 1280, "height": 800}``。
        cdp_endpoint: 若提供，则通过 ``chromium.connectOverCDP(endpoint)`` 连接到
            已存在的浏览器（如 ``http://127.0.0.1:9222``），而非启动新实例。
            仅 Chromium 支持 CDP 连接；与非 chromium 的 ``browser_type`` 组合会报错。
        slow_mo: 每个 Playwright 操作延迟毫秒数，便于调试录屏。
        executable_path: 自定义浏览器可执行文件路径。
        args: 传给 ``chromium.launch`` 的额外启动参数（默认含 sandbox 相关参数）。
        user_agent: 覆盖页面 User-Agent。
        locale: 设置浏览器上下文 locale（如 ``zh-CN``）。
        force_same_tab_navigation: 传给 ``PlaywrightAgent``，限制链接在当前标签打开。
        enable_touch_events_in_action_space: 启用触摸手势 action space（H5 场景）。
        wait_for_network_idle_timeout: ``PlaywrightAgent`` 网络空闲等待超时（毫秒）。
        dialog_action: 原生 ``alert`` / ``confirm`` / ``prompt`` 的处理方式，
            ``"accept"``（默认）或 ``"dismiss"``。
        browser_type: 使用的浏览器引擎，``"chromium"``（默认，`npm install` 时自动
            下载）、``"firefox"`` 或 ``"webkit"``（需自行先执行
            ``npx playwright install firefox`` / ``webkit``，本项目不自动下载这两者）。
    """

    headless: bool = True
    viewport: dict[str, int] | None = None
    cdp_endpoint: str | None = None
    slow_mo: int | None = None
    executable_path: str | None = None
    args: list[str] | None = field(default=None)
    user_agent: str | None = None
    locale: str | None = None
    force_same_tab_navigation: bool | None = None
    enable_touch_events_in_action_space: bool | None = None
    wait_for_network_idle_timeout: int | None = None
    dialog_action: str | None = None
    browser_type: str = "chromium"

    driver_name = "playwright"

    def to_create_params(self) -> dict[str, Any]:
        return omit_none({
            "driver": self.driver_name,
            "headless": self.headless,
            "viewport": self.viewport,
            "cdpEndpoint": self.cdp_endpoint,
            "slowMo": self.slow_mo,
            "executablePath": self.executable_path,
            "args": self.args,
            "userAgent": self.user_agent,
            "locale": self.locale,
            "forceSameTabNavigation": self.force_same_tab_navigation,
            "enableTouchEventsInActionSpace": self.enable_touch_events_in_action_space,
            "waitForNetworkIdleTimeout": self.wait_for_network_idle_timeout,
            "dialogAction": self.dialog_action,
            "browserType": self.browser_type,
        })
