"""
midscene pytest 插件
====================

安装 ``midscene[pytest]``（或开发依赖 ``midscene[dev]``）后，pytest 会通过
``pytest11`` entry-point 自动加载本插件，无需额外配置。

提供：

1. ``midscene_android_agent`` fixture（Android）：开箱即用的
   :class:`~midscene.MidsceneAndroidAgent`；``midscene_agent`` 为其兼容别名。
2. ``midscene_web_agent`` fixture（Web）：开箱即用的
   :class:`~midscene.MidsceneWebAgent`（默认 Puppeteer 无头）。
3. 失败自动截图 / 报告：使用上述任一 fixture 的测试用例失败时，插件会自动抓取
   截图并把截图/报告路径附加到 pytest 报告的 sections。

本模块仅由 pytest 加载；核心自动化 API（``MidsceneAndroidAgent`` 等）不依赖 pytest。
"""

from __future__ import annotations

import base64
import logging
import os
from collections.abc import Generator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from .agent_android import MidsceneAndroidAgent
    from .agent_web import MidsceneWebAgent

logger = logging.getLogger("midscene.pytest")

SCREENSHOT_DATA_URI_PREFIX = "data:image/png;base64,"

# 挂在 pytest.Item 上用于跨 hook/fixture 传递数据的属性名
ATTR_AGENT = "_midscene_agent"
ATTR_ARTIFACT_DIR = "_midscene_artifact_dir"
DEFAULT_ARTIFACT_DIR = "midscene_artifacts"


# ── 失败产物采集 ──────────────────────────────────────────────────────────────


def safe_filename(nodeid: str) -> str:
    """将 pytest node ID 转换为适合作为文件名的字符串。"""
    return (
        nodeid.replace("/", "_")
        .replace("\\", "_")
        .replace("::", "__")
        .replace(" ", "_")
        .replace("[", "_")
        .replace("]", "_")
    )


def bind_agent(item: Any, agent: Any, artifact_dir: str) -> None:
    """在测试 item 上记录 agent 与产物目录，供 makereport hook 在失败时访问。"""
    item.__dict__[ATTR_AGENT] = agent
    item.__dict__[ATTR_ARTIFACT_DIR] = artifact_dir


def capture_on_failure(item: Any, rep: Any) -> None:
    """call 阶段失败时，自动抓取截图并把截图/报告路径写入 TestReport.sections。"""
    if getattr(rep, "when", None) != "call" or not getattr(rep, "failed", False):
        return
    agent = item.__dict__.get(ATTR_AGENT)
    if agent is None or agent.is_closed():
        return
    artifact_dir = Path(item.__dict__.get(ATTR_ARTIFACT_DIR, DEFAULT_ARTIFACT_DIR))
    artifact_dir.mkdir(parents=True, exist_ok=True)
    safe = safe_filename(item.nodeid)
    try_capture_screenshot(agent, artifact_dir, safe, rep)
    try_attach_report_path(agent, rep)
    try_attach_report_html(agent, artifact_dir, safe, rep)


def try_capture_screenshot(
        agent: Any,
        artifact_dir: Path,
        safe_name: str,
        rep: Any,
) -> None:
    """抓取截图、保存为 PNG，并将路径写入 TestReport.sections。"""
    try:
        raw = agent.get_screenshot()
        if not raw:
            return

        if raw.startswith(SCREENSHOT_DATA_URI_PREFIX):
            png_bytes = base64.b64decode(raw[len(SCREENSHOT_DATA_URI_PREFIX):])
        else:
            png_bytes = base64.b64decode(raw)

        screenshot_path = artifact_dir / f"{safe_name}.png"
        screenshot_path.write_bytes(png_bytes)
        rep.sections.append(
            ("midscene | 失败截图", f"已保存至：{screenshot_path.resolve()}")
        )
        logger.info("midscene: 截图已保存 → %s", screenshot_path.resolve())
    except Exception as exc:
        logger.debug("midscene: 截图失败: %s", exc)
        rep.sections.append(("midscene | 截图失败", str(exc)))


def try_attach_report_path(agent: Any, rep: Any) -> None:
    """将 Midscene HTML 报告路径写入 TestReport.sections。"""
    try:
        report_path = agent.get_report_file()
        if report_path:
            rep.sections.append(
                ("midscene | 执行报告", f"已保存至：{Path(report_path).resolve()}")
            )
    except Exception as exc:
        logger.debug("midscene: 获取报告路径失败: %s", exc)


def try_attach_report_html(
        agent: Any,
        artifact_dir: Path,
        safe_name: str,
        rep: Any,
) -> None:
    """把报告 HTML 另存到产物目录：CI 归档时原报告路径可能已被清理。"""
    try:
        html = agent.get_report_html()
        if not html:
            return
        report_path = artifact_dir / f"{safe_name}.html"
        report_path.write_text(html, encoding="utf-8")
        rep.sections.append(
            ("midscene | 报告 HTML", f"已保存至：{report_path.resolve()}")
        )
        logger.info("midscene: 报告 HTML 已保存 → %s", report_path.resolve())
    except Exception as exc:
        logger.debug("midscene: 报告 HTML 保存失败: %s", exc)


# ── CLI 选项 ──────────────────────────────────────────────────────────────────


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("midscene", "midscene 选项")
    group.addoption(
        "--midscene-device",
        action="store",
        default=None,
        metavar="DEVICE_ID",
        help=(
            "midscene_android_agent / midscene_agent fixture 使用的 Android 设备 ID。"
            "优先级高于 MIDSCENE_DEVICE_ID / ANDROID_DEVICE_ID 环境变量。"
        ),
    )
    group.addoption(
        "--midscene-url",
        action="store",
        default=None,
        metavar="URL",
        help=(
            "midscene_web_agent fixture 的起始页面 URL。"
            "优先级高于 MIDSCENE_WEB_URL 环境变量。"
        ),
    )
    group.addoption(
        "--midscene-headed",
        action="store_true",
        default=False,
        help="midscene_web_agent 以有头（非 headless）模式启动浏览器（默认无头）。",
    )
    group.addoption(
        "--midscene-artifact-dir",
        action="store",
        default=DEFAULT_ARTIFACT_DIR,
        metavar="DIR",
        help="失败时保存截图和 Midscene 报告路径的目录（默认：midscene_artifacts/）",
    )


# ── 核心 hook：失败时抓取截图并写入报告 sections ───────────────────────────────


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(
        item: pytest.Item,
        call: pytest.CallInfo,  # noqa: ARG001
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    """call 阶段失败时，自动从已绑定的 agent 抓取截图与报告路径。"""
    rep: pytest.TestReport = yield
    capture_on_failure(item, rep)
    return rep


# ── midscene_android_agent fixture（Android）─────────────────────────────────


@pytest.fixture
def midscene_android_agent(
        request: pytest.FixtureRequest,
) -> Generator[MidsceneAndroidAgent]:
    """
    提供已就绪的 MidsceneAndroidAgent；测试失败时自动保存截图与 Midscene HTML 报告。

    设备 ID 解析顺序

    1. ``--midscene-device`` CLI 参数
    2. ``MIDSCENE_DEVICE_ID`` 环境变量
    3. ``ANDROID_DEVICE_ID`` 环境变量
    4. 自动选取第一台已连接设备（传 ``None``，由 Node 服务端决定）

    AI 配置: 从 ``MIDSCENE_MODEL_*`` 环境变量 / ``.env`` 文件自动读取。
    """
    from .agent_android import MidsceneAndroidAgent
    from .config import MidsceneConfig

    device_id: str | None = (
            request.config.getoption("--midscene-device", default=None)
            or os.environ.get("MIDSCENE_DEVICE_ID")
            or os.environ.get("ANDROID_DEVICE_ID")
    )
    artifact_dir: str = request.config.getoption(
        "--midscene-artifact-dir", default=DEFAULT_ARTIFACT_DIR
    )

    config = MidsceneConfig.from_env()
    agent = MidsceneAndroidAgent(device_id, config)

    bind_agent(request.node, agent, artifact_dir)

    yield agent

    agent.destroy()


#: 兼容旧名；推荐使用 ``midscene_android_agent``（与 ``midscene_web_agent`` 对称）。
midscene_agent = midscene_android_agent


# ── midscene_web_agent fixture（Web）─────────────────────────────────────────


@pytest.fixture
def midscene_web_agent(
        request: pytest.FixtureRequest,
) -> Generator[MidsceneWebAgent]:
    """
    提供已就绪的 MidsceneWebAgent（默认 Puppeteer）；失败时自动保存截图与报告。

    起始 URL 解析顺序

    1. ``--midscene-url`` CLI 参数
    2. ``MIDSCENE_WEB_URL`` 环境变量
    3. 不导航（保持 about:blank，由测试自行 ``goto``）

    无头模式：默认无头，可用 ``--midscene-headed`` 切换为有头。

    AI 配置: 从 ``MIDSCENE_MODEL_*`` 环境变量 / ``.env`` 文件自动读取。
    """
    from .agent_web import MidsceneWebAgent
    from .config import MidsceneConfig
    from .drivers import PuppeteerDriver

    url: str | None = (
            request.config.getoption("--midscene-url", default=None)
            or os.environ.get("MIDSCENE_WEB_URL")
    )
    headed: bool = request.config.getoption("--midscene-headed", default=False)
    artifact_dir: str = request.config.getoption(
        "--midscene-artifact-dir", default=DEFAULT_ARTIFACT_DIR
    )

    config = MidsceneConfig.from_env()
    driver = PuppeteerDriver(headless=not headed)
    agent = MidsceneWebAgent(url=url, driver=driver, config=config)

    bind_agent(request.node, agent, artifact_dir)

    yield agent

    agent.destroy()
