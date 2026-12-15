"""
Web 自动化驱动抽象。

每个驱动负责把自身配置序列化为传给 Node 服务 ``createSession`` 的参数
（``to_create_params``）。Puppeteer / Playwright / Bridge 均已实现；三者在浏览器
标签页归属、Cookie、文件上传、截图、视口等能力上的差异见各驱动类的 docstring。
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


@dataclass
class BridgeDriver:
    """Bridge 模式驱动：通过 Midscene Chrome 扩展接管用户桌面上已打开的 Chrome/Edge。

    与 :class:`PuppeteerDriver` / :class:`PlaywrightDriver` 不同，Bridge 模式**不会**
    启动或接管一个自动化浏览器实例，而是让本进程作为服务端（默认监听
    ``127.0.0.1:3766``），等待用户桌面上已安装 Midscene 扩展的浏览器作为客户端连接进来。
    使用前必须：

    1. 在浏览器安装 `Midscene 扩展 <https://chromewebstore.google.com/detail/midscenejs/gbldofcpkknbggpkmbdaefngejllnief>`_；
    2. 保证扩展要操作的标签页是普通 ``http(s)://`` 页面（无法操作 ``chrome://`` 等特权页面）；
    3. 首次连接时在扩展弹出的确认框中点击 *Allow*（或提前设置 *Always Allow*），
       否则 :meth:`MidsceneWebAgent` 的构造会在超时后报错。

    已知限制（这些操作会抛出 ``MidsceneRPCError``，请改用 Puppeteer/Playwright 驱动）：

    - :meth:`MidsceneWebAgent.set_viewport`（视口由用户桌面窗口大小决定，无法远程设置）；
    - :meth:`MidsceneWebAgent.set_cookies` / ``get_cookies`` / ``clear_cookies``；
    - :meth:`MidsceneWebAgent.set_input_files`（Bridge 模式的文件上传走 AI 动作的
      ``file_chooser_accept`` 参数，而非按 CSS 选择器直接操作 input）；
    - :meth:`MidsceneWebAgent.new_tab` / ``close_tab``（Bridge 只能在已打开的标签间
      切换，无法新建/关闭标签；新开标签请创建新的 ``BridgeDriver(mode="new_tab")`` 会话）；
    - :meth:`MidsceneWebAgent.wait_for_selector` / ``wait_for_navigation``（底层扩展
      协议未提供对应原语）。

    ``goto`` / ``back`` / ``forward`` / ``reload`` / ``current_url`` / ``current_title`` /
    ``run_script`` / ``get_screenshot``（仅可视区域，``full_page=True`` 会报错）/
    ``list_tabs`` / ``switch_tab``（仅能在已打开的标签间切换）均已支持。

    Args:
        mode: ``"current_tab"``（默认）接管用户当前激活的标签页；``"new_tab"``
            则在用户桌面浏览器新开一个标签并导航到 :class:`MidsceneWebAgent` 的
            ``url`` 参数（此时 ``url`` 必填）。``mode="current_tab"`` 时不能传 ``url``。
        allow_remote_access: 允许非本机的扩展连接（绑定 ``0.0.0.0``），默认 ``False``
            仅允许本机连接。
        host: 自定义 Bridge Server 绑定地址，优先级高于 ``allow_remote_access``。
        port: Bridge Server 监听端口，默认 ``3766``。
        close_new_tabs_after_disconnect: 会话结束时是否关闭由本次连接新开的标签页。
        server_listening_timeout_ms: 等待扩展连接的超时（毫秒）；传 ``0`` 表示不超时
            （对应 Node 侧的 ``serverListeningTimeout: false``）。
        close_conflict_server: 是否自动关闭占用同一端口的历史 Bridge Server 进程。
        enable_water_flow_animation: 操作页面时是否显示蓝色流动边框与鼠标指针遮罩。
        force_same_tab_navigation: 连接标签页时是否强制让页面始终跟随激活标签
            （拦截新标签跳转，回退到当前标签打开），默认 ``True``。
        connect_timeout_ms: ``connectCurrentTab`` / ``connectNewTabWithUrl`` 的
            连接超时（毫秒），默认 30000。
        enable_touch_events_in_action_space: 启用触摸手势 action space（H5 场景）。
        wait_for_network_idle_timeout: Agent 网络空闲等待超时（毫秒）。
    """

    mode: str = "current_tab"
    allow_remote_access: bool | None = None
    host: str | None = None
    port: int | None = None
    close_new_tabs_after_disconnect: bool | None = None
    server_listening_timeout_ms: int | None = None
    close_conflict_server: bool | None = None
    enable_water_flow_animation: bool | None = None
    force_same_tab_navigation: bool | None = None
    connect_timeout_ms: int | None = None
    enable_touch_events_in_action_space: bool | None = None
    wait_for_network_idle_timeout: int | None = None

    driver_name = "bridge"

    def __post_init__(self) -> None:
        if self.mode not in ("current_tab", "new_tab"):
            raise ValueError(
                f'BridgeDriver.mode 必须是 "current_tab" 或 "new_tab"，得到: {self.mode!r}'
            )

    def to_create_params(self) -> dict[str, Any]:
        return omit_none({
            "driver": self.driver_name,
            "bridgeMode": self.mode,
            "allowRemoteAccess": self.allow_remote_access,
            "host": self.host,
            "port": self.port,
            "closeNewTabsAfterDisconnect": self.close_new_tabs_after_disconnect,
            "serverListeningTimeout": self.server_listening_timeout_ms,
            "closeConflictServer": self.close_conflict_server,
            "enableWaterFlowAnimation": self.enable_water_flow_animation,
            "forceSameTabNavigation": self.force_same_tab_navigation,
            "connectTimeout": self.connect_timeout_ms,
            "enableTouchEventsInActionSpace": self.enable_touch_events_in_action_space,
            "waitForNetworkIdleTimeout": self.wait_for_network_idle_timeout,
        })
