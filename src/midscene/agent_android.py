"""MidsceneAndroidAgent：Python 侧 Android AI 操作接口（基于 midscene 共享底层）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ._internal.base_agent import BaseAgent
from ._internal.node_service import NodeServiceManager
from ._internal.runtime import ServiceSpec
from .config import MidsceneConfig

#: Android 平台的 Node 服务定义（缓存在 ~/.midscene/android/node_service/）
ANDROID_SERVICE_SPEC = ServiceSpec(
    name="android",
    dist_name="midscene",
    source_dir=Path(__file__).parent / "_node_driver" / "android",
    label="@midscene/android",
)

# AndroidDevice 构造选项：Python snake_case → RPC camelCase
_DEVICE_OPTION_ALIASES: dict[str, str] = {
    "auto_dismiss_keyboard": "autoDismissKeyboard",
    "keyboard_dismiss_strategy": "keyboardDismissStrategy",
    "keyboard_type_delay": "keyboardTypeDelay",
    "android_adb_path": "androidAdbPath",
    "remote_adb_host": "remoteAdbHost",
    "remote_adb_port": "remoteAdbPort",
    "ime_strategy": "imeStrategy",
    "display_id": "displayId",
    "expose_run_adb_shell_action": "exposeRunAdbShellAction",
    "min_screenshot_buffer_size": "minScreenshotBufferSize",
    "always_refresh_screen_info": "alwaysRefreshScreenInfo",
    "scrcpy_config": "scrcpyConfig",
}

# AndroidAgent 可序列化选项（不含回调类字段）
_AGENT_OPTION_ALIASES: dict[str, str] = {
    "ai_action_context": "aiActionContext",  # 旧名，仍兼容
    "ai_act_context": "aiActContext",
    "app_name_mapping": "appNameMapping",
    "generate_report": "generateReport",
    "report_file_name": "reportFileName",
    "cache": "cache",
    "cache_id": "cacheId",
    "model_config": "modelConfig",
    "replanning_cycle_limit": "replanningCycleLimit",
    "wait_after_action": "waitAfterAction",
    "use_device_time": "useDeviceTime",
    "screenshot_shrink_factor": "screenshotShrinkFactor",
    "output_format": "outputFormat",
}


def _pack_aliases(aliases: dict[str, str], options: dict[str, Any]) -> dict[str, Any]:
    packed: dict[str, Any] = {}
    for key, value in options.items():
        if value is None:
            continue
        packed[aliases.get(key, key)] = value
    return packed


def _pack_device_options(**options: Any) -> dict[str, Any]:
    return _pack_aliases(_DEVICE_OPTION_ALIASES, options)


def _ensure_android_service(config: MidsceneConfig | None = None) -> NodeServiceManager:
    cfg = config or MidsceneConfig.from_env()
    mgr = NodeServiceManager.get(ANDROID_SERVICE_SPEC, cfg)
    mgr.ensure_started()
    return mgr


def get_connected_devices(
        config: MidsceneConfig | None = None,
        **device_options: Any,
) -> list[dict[str, Any]]:
    """列举可驱动的 adb 设备。

    Args:
        config: Midscene 配置；默认从环境变量读取。
        **device_options: AndroidDevice 选项（如 ``android_adb_path``、
            ``remote_adb_host`` / ``remote_adb_port``）。

    Returns:
        ``[{udid, state, port?}, ...]``
    """
    mgr = _ensure_android_service(config)
    result = mgr.rpc(
        "getConnectedDevices",
        timeout=60,
        **_pack_device_options(**device_options),
    )
    return list(result.get("devices") or [])


def get_connected_devices_with_details(
        config: MidsceneConfig | None = None,
        **device_options: Any,
) -> list[dict[str, Any]]:
    """列举设备，并尽量附带 brand / model / resolution / density。"""
    mgr = _ensure_android_service(config)
    result = mgr.rpc(
        "getConnectedDevicesWithDetails",
        timeout=60,
        **_pack_device_options(**device_options),
    )
    return list(result.get("devices") or [])


class UIObserver:
    """``agent.start_observing()`` 返回的观察句柄。"""

    def __init__(self, agent: MidsceneAndroidAgent, observer_id: str) -> None:
        self._agent = agent
        self._observer_id = observer_id
        self._stopped = False
        self._frame_count = 0

    @property
    def observer_id(self) -> str:
        return self._observer_id

    @property
    def frame_count(self) -> int:
        if self._stopped:
            return self._frame_count
        try:
            result = self._agent._rpc(
                "observerGetStatus",
                observerId=self._observer_id,
            )
            self._frame_count = int(result.get("frameCount") or 0)
        except Exception:
            pass
        return self._frame_count

    def stop(self) -> None:
        """停止采样；断言前必须先调用。"""
        if self._stopped:
            return
        result = self._agent._rpc("observerStop", observerId=self._observer_id)
        self._frame_count = int(result.get("frameCount") or 0)
        self._stopped = True

    def ai_assert(
            self,
            assertion: str,
            msg: str | None = None,
            **opt: Any,
    ) -> None:
        """基于已观察时间段执行断言。"""
        result = self._agent._rpc(
            "observerAiAssert",
            observerId=self._observer_id,
            assertion=assertion,
            msg=msg,
            opt=opt or None,
        )
        if not result.get("pass"):
            reason = result.get("reason", "")
            text = f"Observer AI assertion failed: {assertion!r}"
            if msg:
                text = f"{msg}: {text}"
            if reason:
                text += f"\nReason: {reason}"
            raise AssertionError(text)

    def ai_boolean(self, prompt: str, **opt: Any) -> bool:
        """基于已观察时间段做布尔查询。"""
        result = self._agent._rpc(
            "observerAiBoolean",
            observerId=self._observer_id,
            prompt=prompt,
            opt=opt or None,
        )
        return bool(result.get("data"))


class MidsceneAndroidAgent(BaseAgent):
    """AI 驱动的 Android 设备操作接口。

    继承自 :class:`midscene.BaseAgent`，复用全部跨平台 ``ai_*`` 方法，
    并扩展 Android 设备/系统专有操作。
    """

    SERVICE_SPEC = ANDROID_SERVICE_SPEC

    def __init__(
            self,
            device_id: str | None = None,
            config: MidsceneConfig | None = None,
            *,
            app_name_mapping: dict[str, str] | None = None,
            device_options: dict[str, Any] | None = None,
            agent_options: dict[str, Any] | None = None,
            **options: Any,
    ):
        """创建 Android Agent 会话。

        Args:
            device_id: adb 设备 udid；省略则自动选择第一台可用设备。
            config: Midscene 模型配置。
            app_name_mapping: 友好应用名 → 包名映射。
            device_options: AndroidDevice 选项字典（也可直接用关键字参数传入）。
            agent_options: AndroidAgent 选项字典。
            **options: 额外的 device/agent 选项（snake_case），例如
                ``scrcpy_config={"enabled": True}``、``ime_strategy="always-yadb"``。
        """
        self._device_id = device_id
        create_params: dict[str, Any] = {}
        if device_id:
            create_params["deviceId"] = device_id

        # 拆分 device / agent 选项
        device_opts = dict(device_options or {})
        agent_opts = dict(agent_options or {})
        for key, value in options.items():
            if value is None:
                continue
            if key in _DEVICE_OPTION_ALIASES or key in _DEVICE_OPTION_ALIASES.values():
                device_opts[key] = value
            elif key in _AGENT_OPTION_ALIASES or key in _AGENT_OPTION_ALIASES.values():
                agent_opts[key] = value
            else:
                # 未知字段优先放进 deviceOptions，保持向后兼容的宽松透传
                device_opts[key] = value

        packed_device = _pack_device_options(**device_opts)
        packed_agent = _pack_aliases(_AGENT_OPTION_ALIASES, agent_opts)
        if app_name_mapping and "appNameMapping" not in packed_agent:
            packed_agent["appNameMapping"] = app_name_mapping

        if packed_device:
            create_params["deviceOptions"] = packed_device
        if packed_agent:
            create_params["agentOptions"] = packed_agent

        super().__init__(config, create_params=create_params)

    def _on_session_created(self, result: dict[str, Any]) -> None:
        self._device_id = result.get("deviceId") or self._device_id

    @property
    def device_id(self) -> str | None:
        return self._device_id

    # ── Android 专有 AI 手势 ──────────────────────────────────────────────────────

    def ai_pinch(
            self,
            direction: str,
            locate: str | None = None,
            distance: int | None = None,
            duration: int | None = None,
            **options: Any,
    ) -> None:
        self._rpc(
            "aiPinch",
            locate=locate,
            direction=direction,
            distance=distance,
            duration=duration,
            **self._pack_instant_options(**options),
        )

    def ai_long_press(
            self,
            locate: str,
            duration: int | None = None,
            **options: Any,
    ) -> None:
        self._rpc(
            "aiLongPress",
            locate=locate,
            duration=duration,
            **self._pack_instant_options(**options),
        )

    # ── Observation ──────────────────────────────────────────────────────────────

    def start_observing(
            self,
            *,
            interval_ms: int | None = None,
            max_frames: int | None = None,
            watchdog_ms: int | None = None,
    ) -> UIObserver:
        """持续采样屏幕，用于捕捉 toast / 短暂 UI。

        返回的观察句柄需先 ``stop()``，再调用 ``ai_assert`` / ``ai_boolean``。
        Android 上建议启用 ``scrcpy_config={"enabled": True}`` 以获得连续帧源。
        """
        result = self._rpc(
            "startObserving",
            intervalMs=interval_ms,
            maxFrames=max_frames,
            watchdogMs=watchdog_ms,
        )
        return UIObserver(self, result["observerId"])

    # ── Device & System Actions ──────────────────────────────────────────────────

    def back(self) -> None:
        """Press the Android system back button."""
        self._rpc("back")

    def home(self) -> None:
        """Press the Android system home button."""
        self._rpc("home")

    def recent_apps(self) -> None:
        """Open the recent apps / multitasking screen."""
        self._rpc("recentApps")

    def launch_app(self, package_name: str) -> None:
        """Launch a URL, package, Activity, or mapped app name.

        Args:
            package_name: Package name, ``package/.Activity``, URL, or a friendly
                name present in ``app_name_mapping``.
        """
        self._rpc("launchApp", packageName=package_name)

    def terminate_app(self, package_name: str) -> None:
        """Force-stop an app by package name, Activity, or mapped app name."""
        self._rpc("terminateApp", packageName=package_name)

    def run_adb_shell(self, command: str, timeout_ms: int | None = None) -> str:
        """Run an ADB shell command on the connected device.

        Args:
            command: The shell command to execute.
            timeout_ms: Timeout in **milliseconds**. Defaults to None (uses the
                Node service default). Example: ``timeout_ms=5000`` for 5 seconds.

        Returns:
            The stdout output of the command as a string.
        """
        rpc_timeout = max(self.DEFAULT_TIMEOUT, timeout_ms // 1000 + 10) if timeout_ms else self.DEFAULT_TIMEOUT
        result = self._rpc("runAdbShell", timeout=rpc_timeout, command=command, timeoutMs=timeout_ms)
        return result.get("output", "")

    def get_scrcpy_status(self) -> dict[str, Any]:
        """Return scrcpy enabled/connected/error/retry state."""
        return self._rpc("getScrcpyStatus").get("status") or {}

    def retry_scrcpy(self) -> dict[str, Any]:
        """Skip cooldown and retry the scrcpy connection immediately."""
        return self._rpc("retryScrcpy").get("status") or {}
