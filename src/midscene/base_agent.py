"""
BaseAgent：跨平台共享的 AI 操作接口。

android / web 平台各自继承 :class:`BaseAgent`，复用这里的 RPC 通道与全部跨平台
``ai_*`` 方法，仅需提供：

- 类属性 ``SERVICE_SPEC``（指向各自的 Node 服务）；
- ``createSession`` 的平台参数（构造时通过 ``create_params`` 传入）；
- 平台专有方法（Android 的设备操作、Web 的页面导航等）。
"""

from __future__ import annotations

import logging
from typing import Any, ClassVar

from .config import MidsceneConfig
from .exceptions import MidsceneError
from .node_runtime import ServiceSpec
from .node_service import get_service

logger = logging.getLogger("midscene.agent")

DEFAULT_TIMEOUT = 120

# Instant action 可选参数：Python snake_case → RPC camelCase
INSTANT_OPTION_ALIASES: dict[str, str] = {
    "deep_locate": "deepLocate",
    # instant action 没有 deepThink，只有 deepLocate；保留同名是为了让调用方在
    # ai_* 与 ai_action 之间用同一套关键字（语义差别见 ai_action 的 deep_think）。
    "deep_think": "deepLocate",
    "xpath": "xpath",
    "cacheable": "cacheable",
    "context": "context",
}

# aiAct 可选参数：Python snake_case → RPC camelCase
AI_ACT_OPTION_ALIASES: dict[str, str] = {
    "cacheable": "cacheable",
    "deep_think": "deepThink",
    "deep_locate": "deepLocate",
    "context": "context",
    "file_chooser_accept": "fileChooserAccept",
    "file_chooser_allowed_dir": "fileChooserAllowedDir",
}


class BaseAgent:
    #: 子类必须覆盖：指向该平台的 Node 服务
    SERVICE_SPEC: ClassVar[ServiceSpec]

    #: RPC 默认超时（秒）
    DEFAULT_TIMEOUT: ClassVar[int] = DEFAULT_TIMEOUT

    def __init__(
            self,
            config: MidsceneConfig | None = None,
            *,
            create_params: dict[str, Any] | None = None,
    ) -> None:
        if not hasattr(type(self), "SERVICE_SPEC"):
            raise NotImplementedError(
                f"{type(self).__name__} must define a SERVICE_SPEC class attribute"
            )
        self._closed = False
        self._session_id: str | None = None
        self._config = config or MidsceneConfig.from_env()
        self._service = get_service(self.SERVICE_SPEC, self._config)
        self._service.ensure_started()

        params: dict[str, Any] = dict(create_params or {})
        if self._config.ai_action_context and "aiActionContext" not in params:
            params["aiActionContext"] = self._config.ai_action_context

        result = self.rpc("createSession", **params)
        self._session_id = result["sessionId"]
        self.on_session_created(result)

    def on_session_created(self, result: dict[str, Any]) -> None:
        """子类钩子：会话创建后保存平台相关信息（如 deviceId）。"""

    # ── Context manager ────────────────────────────────────────────────────────

    def __enter__(self):
        return self

    def __exit__(self, *_: Any) -> None:
        self.destroy()

    # ── RPC ────────────────────────────────────────────────────────────────────

    def rpc(self, method: str, *, timeout: int | None = None, **params: Any) -> dict[str, Any]:
        if self._closed:
            raise MidsceneError("Agent has been destroyed; create a new agent instance")

        if self._session_id is not None and method != "createSession":
            params["sessionId"] = self._session_id

        return self._service.rpc(
            method,
            timeout=timeout if timeout is not None else self.DEFAULT_TIMEOUT,
            **params,
        )

    @staticmethod
    def pack_instant_options(**options: Any) -> dict[str, Any]:
        """将 instant action 可选参数打包为 RPC camelCase 字段。"""
        packed: dict[str, Any] = {}
        for key, value in options.items():
            if value is None:
                continue
            rpc_key = INSTANT_OPTION_ALIASES.get(key, key)
            packed[rpc_key] = value
        return packed

    @staticmethod
    def pack_ai_act_options(**options: Any) -> dict[str, Any]:
        """将 aiAct 可选参数打包为 RPC camelCase 字段。"""
        packed: dict[str, Any] = {}
        for key, value in options.items():
            if value is None:
                continue
            rpc_key = AI_ACT_OPTION_ALIASES.get(key, key)
            packed[rpc_key] = value
        return packed

    # ── AI actions ─────────────────────────────────────────────────────────────

    def ai_action(self, prompt: str, **options: Any) -> None:
        """AI 自动规划并执行（官方 ``aiAct`` / ``ai``）。

        Args:
            prompt: 自然语言操作描述。
            **options: 可选 ``cacheable`` / ``deep_think`` / ``deep_locate`` /
                ``context`` 等。
        """
        self.rpc("aiAct", prompt=prompt, **self.pack_ai_act_options(**options))

    def ai_tap(self, locate: str, **options: Any) -> None:
        self.rpc("aiTap", locate=locate, **self.pack_instant_options(**options))

    def ai_input(self, locate: str, value: str, **options: Any) -> None:
        self.rpc(
            "aiInput",
            locate=locate,
            value=value,
            **self.pack_instant_options(**options),
        )

    def ai_clear_input(self, locate: str, **options: Any) -> None:
        self.rpc("aiClearInput", locate=locate, **self.pack_instant_options(**options))

    def ai_scroll(
            self,
            locate: str | None = None,
            direction: str = "down",
            scroll_type: str | None = None,
            distance: Any = None,
            **options: Any,
    ) -> None:
        """
        滚动操作。具体行为由后端平台实现决定。

        当 scroll_type='singleAction' 时，后端通常忽略 distance 参数，
        执行固定长度的单次滑动手势。
        """
        if isinstance(distance, str):
            distance_map = {"small": 200, "medium": 400, "large": 600}
            distance_value = distance_map.get(distance, distance)
        else:
            distance_value = distance
        if isinstance(scroll_type, str):
            scroll_type_map = {
                "SingleAction": "singleAction",
                "ScrollToBottom": "scrollToBottom",
                "ScrollToTop": "scrollToTop",
                "ScrollToRight": "scrollToRight",
                "ScrollToLeft": "scrollToLeft",
            }
            scroll_type = scroll_type_map.get(scroll_type, scroll_type)
        self.rpc(
            "aiScroll",
            locate=locate,
            direction=direction,
            scrollType=scroll_type,
            distance=distance_value,
            **self.pack_instant_options(**options),
        )

    def ai_double_click(self, locate: str, **options: Any) -> None:
        self.rpc("aiDoubleClick", locate=locate, **self.pack_instant_options(**options))

    def ai_keyboard_press(
            self,
            key_name: str,
            locate: str | None = None,
            **options: Any,
    ) -> None:
        self.rpc(
            "aiKeyboardPress",
            locate=locate,
            keyName=key_name,
            **self.pack_instant_options(**options),
        )

    def ai_ask(self, prompt: str) -> Any:
        return self.rpc("aiAsk", prompt=prompt).get("data")

    def ai_query(self, data_demand: Any) -> Any:
        return self.rpc("aiQuery", dataDemand=data_demand).get("data")

    def ai_boolean(self, prompt: str) -> bool:
        return bool(self.rpc("aiBoolean", prompt=prompt).get("data"))

    def ai_number(self, prompt: str) -> Any:
        return self.rpc("aiNumber", prompt=prompt).get("data")

    def ai_string(self, prompt: str) -> str:
        data = self.rpc("aiString", prompt=prompt).get("data")
        return "" if data is None else str(data)

    def ai_locate(self, locate_prompt: str) -> Any:
        return self.rpc("aiLocate", locate=locate_prompt).get("data")

    def ai_assert(self, assertion: str) -> None:
        result = self.rpc("aiAssert", assertion=assertion)
        if not result.get("pass"):
            reason = result.get("reason", "")
            msg = f"AI assertion failed: {assertion!r}"
            if reason:
                msg += f"\nReason: {reason}"
            raise AssertionError(msg)

    def ai_wait_for(self, assertion: str, timeout_ms: int = 15000) -> None:
        rpc_timeout = max(self.DEFAULT_TIMEOUT, timeout_ms // 1000 + 10)
        self.rpc(
            "aiWaitFor",
            timeout=rpc_timeout,
            assertion=assertion,
            timeoutMs=timeout_ms,
        )

    # ── Shared helpers ─────────────────────────────────────────────────────────

    def get_screenshot(self, *, full_page: bool = False) -> str:
        """获取当前界面的 base64 截图。

        Args:
            full_page: 仅 Web 有效；为 True 时截取整页，Android 会忽略该参数。
        """
        return self.rpc("getScreenshot", fullPage=full_page).get("screenshot", "")

    def set_ai_act_context(self, ai_action_context: str) -> None:
        """设置后续 AI 操作的上下文。"""
        self.rpc("setAIActContext", aiActionContext=ai_action_context)

    def run_yaml(self, yaml_content: str) -> Any:
        """运行 Midscene YAML 脚本。"""
        return self.rpc("runYaml", yamlContent=yaml_content).get("result")

    def get_report_file(self) -> str | None:
        """返回当前 agent 的报告文件路径（如有）。"""
        return self.rpc("getReportFile").get("reportPath")

    def get_status(self) -> dict[str, Any]:
        """返回当前 agent 会话状态。"""
        return self.rpc("getStatus")

    def flush_cache(self) -> None:
        """将缓存写入磁盘。

        ``cache.strategy == "read-only"`` 时缓存不会自动落盘，需要显式调用；
        其余策略下调用是安全的空操作等价物（幂等）。
        """
        self.rpc("flushCache")

    # ── Lifecycle ──────────────────────────────────────────────────────────────

    def destroy(self) -> None:
        if self._closed:
            return
        if self._session_id:
            try:
                self.rpc("destroySession", sessionId=self._session_id)
            except Exception as e:
                logger.warning("Error destroying session %s: %s", self._session_id, e)
        self._session_id = None
        self._closed = True

    def is_closed(self) -> bool:
        return self._closed
