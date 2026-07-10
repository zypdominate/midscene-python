"""
midscene
========

将 [Midscene.js](https://github.com/web-infra-dev/midscene) AI 驱动的 UI 自动化
能力桥接到 Python 测试框架。单包内按模块划分：

- Android 自动化：:class:`MidsceneAndroidAgent`（``agent_android``）
- 网页自动化：:class:`MidsceneWebAgent` + :class:`PuppeteerDriver`（``agent_web`` / ``drivers``）
- 共享：:class:`MidsceneConfig`、异常类型

快速开始（Android）
-------------------
    from midscene import MidsceneAndroidAgent

    agent = MidsceneAndroidAgent("emulator-5554")
    agent.ai_action("点击登录按钮")
    agent.ai_assert("已进入用户首页")
    agent.destroy()

快速开始（Web）
---------------
    from midscene import MidsceneWebAgent

    agent = MidsceneWebAgent("https://example.com")
    agent.ai_action("点击更多信息链接")
    agent.ai_assert("页面已跳转")
    agent.destroy()
"""

from __future__ import annotations

import warnings

from .agent_android import MidsceneAndroidAgent
from .agent_web import MidsceneWebAgent
from .config import MidsceneConfig
from .drivers import PuppeteerDriver, WebDriver
from .exceptions import (
    MidsceneConfigError,
    MidsceneError,
    MidsceneNodeServiceError,
    MidsceneRPCError,
    MidsceneSetupError,
)

# 仍可从子模块导入的扩展点（不列入 ``__all__``，避免暗示为稳定公共 API）：
# - midscene._internal.base_agent.BaseAgent
# - midscene._internal.node_service.NodeServiceManager
# - midscene._internal.runtime.ServiceSpec
# - midscene.drivers.PlaywrightDriver / BridgeDriver（占位，构造即报错）


class _MidsceneAgentDeprecated(MidsceneAndroidAgent):
    """``MidsceneAgent`` 的兼容子类，实例化时发出弃用警告。"""

    def __init__(self, *args, **kwargs) -> None:
        warnings.warn(
            "MidsceneAgent is deprecated; use MidsceneAndroidAgent instead. "
            "The MidsceneAgent alias will be removed in midscene 0.2.0.",
            DeprecationWarning,
            stacklevel=2,
        )
        super().__init__(*args, **kwargs)


#: 旧名别名，计划在 0.3.0 移除。
MidsceneAgent = _MidsceneAgentDeprecated

__all__ = [
    "MidsceneAgent",  # deprecated alias → MidsceneAndroidAgent
    "MidsceneAndroidAgent",
    "MidsceneWebAgent",
    "MidsceneConfig",
    "MidsceneConfigError",
    "MidsceneError",
    "MidsceneNodeServiceError",
    "MidsceneRPCError",
    "MidsceneSetupError",
    "PuppeteerDriver",
    "WebDriver",
]

try:
    from importlib.metadata import version

    __version__ = version("midscene")
except Exception:
    __version__ = "dev"
