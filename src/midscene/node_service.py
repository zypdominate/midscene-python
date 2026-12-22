"""
Node.js 服务管理（平台无关）。

:class:`NodeService` 负责一个平台（android / web）的一个 Node 子进程：
启动、就绪握手、JSON-RPC 调用、崩溃重启、关闭。

同一平台在进程内只启动一个 Node 子进程（各自的 node_modules），多个 Agent 通过
sessionId 共享该进程；不同平台互不影响。Python 进程退出时通过 atexit 关闭所有子进程。

核心原则：所有 Node 相关子进程都必须使用内置的 Node 二进制，不依赖系统 PATH 中的 node。
"""

from __future__ import annotations

import atexit
import logging
import os
import subprocess
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any

import requests

from . import node_runtime
from .config import MidsceneConfig
from .exceptions import MidsceneConfigError, MidsceneNodeServiceError, MidsceneRPCError
from .node_runtime import ServiceSpec

logger = logging.getLogger("midscene.node_service")

#: 启动失败时保留的 stderr 行数，用于错误信息
STDERR_TAIL_LINES = 50

#: 就绪信号行前缀，Node 服务监听端口后打印 `MIDSCENE_SERVICE_READY:{port}`
READY_PREFIX = "MIDSCENE_SERVICE_READY:"

START_TIMEOUT = 30.0


class NodeService:
    """单个平台的 Node 子进程及其 JSON-RPC 通道。"""

    def __init__(self, spec: ServiceSpec, config: MidsceneConfig) -> None:
        self._spec = spec
        self._config = config
        self._proc: subprocess.Popen | None = None
        self._port: int | None = None
        self._start_lock = threading.Lock()
        self._stderr_tail: deque[str] = deque(maxlen=STDERR_TAIL_LINES)

    # ── 生命周期 ──────────────────────────────────────────────────────────────

    @property
    def spec(self) -> ServiceSpec:
        return self._spec

    @property
    def port(self) -> int:
        if self._port is None:
            raise MidsceneNodeServiceError("Node service not started yet")
        return self._port

    def ensure_started(self) -> None:
        """启动 Node 服务，幂等，线程安全。"""
        if self.is_running():
            return
        with self._start_lock:
            if self.is_running():
                return
            self._start()

    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def shutdown(self) -> None:
        if self._proc and self._proc.poll() is None:
            logger.debug("Terminating Node service pid=%d", self._proc.pid)
            self._proc.terminate()
            try:
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
        self._proc = None
        self._port = None

    def _start(self) -> None:
        node_bin = node_runtime.get_node_bin()
        node_runtime.ensure_node_service(self._spec, node_bin)

        cache_dir = self._spec.cache_dir
        service_js = cache_dir / "service.js"

        # PATH 置顶 + AI 模型配置 + Node 运行时配置，全部不依赖系统 node
        extra = {
            **self._config.to_node_env(),
            "PORT": "0",  # OS 分配空闲端口，避免冲突
            "NODE_PATH": str(cache_dir / "node_modules"),
        }
        # SDK 的运行目录（log/ + report/）默认相对 Node 进程 cwd，即缓存目录
        # ~/.midscene/<platform>/node_service/，日志和报告在项目里看不到。
        # 未显式设置时改为当前项目下的 midscene_run/。
        if not os.environ.get("MIDSCENE_RUN_DIR"):
            extra["MIDSCENE_RUN_DIR"] = str(Path.cwd() / "midscene_run")

        env = node_runtime.make_node_env(node_bin, extra=extra)

        logger.debug("Spawning Node service: %s %s", node_bin.name, service_js)
        self._proc = subprocess.Popen(
            [str(node_bin), str(service_js)],
            cwd=str(cache_dir),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )

        # stderr 先消费：就绪信号只从 stdout 读，两者不冲突；但若等就绪之后才开始
        # 消费 stderr，启动期 stderr 输出量大时管道会被写满，Node 会卡住直到超时。
        threading.Thread(target=self._drain_stderr, daemon=True).start()
        self._port = self._wait_ready()
        # service.js 的 console.log 会持续写 stdout；必须 drain，否则管道写满会阻塞 Node。
        threading.Thread(target=self._drain_stdout, daemon=True).start()

        logger.info(
            "Midscene Node service (%s) ready  port=%d  pid=%d  node=%s",
            self._spec.name, self._port, self._proc.pid, node_bin.name,
        )

    def _wait_ready(self, timeout: float = START_TIMEOUT) -> int:
        """读取 stdout 直到看到就绪信号行 ``MIDSCENE_SERVICE_READY:{port}``。"""
        assert self._proc and self._proc.stdout
        deadline = time.monotonic() + timeout

        while time.monotonic() < deadline:
            if self._proc.poll() is not None:
                raise MidsceneNodeServiceError(
                    f"Node service exited unexpectedly "
                    f"(code={self._proc.returncode}).\nstderr:\n"
                    + "\n".join(self._stderr_tail)
                )
            line = self._proc.stdout.readline()
            if not line:
                time.sleep(0.05)
                continue
            line = line.strip()
            logger.debug("[node] %s", line)
            if line.startswith(READY_PREFIX):
                return int(line.split(":", 1)[1])

        raise MidsceneNodeServiceError(
            f"Midscene Node service did not become ready within {timeout}s"
        )

    def _drain_stdout(self) -> None:
        """持续消费 stdout，防止管道满阻塞子进程。"""
        proc = self._proc
        if not proc or not proc.stdout:
            return
        try:
            for line in proc.stdout:
                logger.debug("[node] %s", line.rstrip())
        except (ValueError, OSError):
            # 进程关闭后管道被关闭，迭代可能抛错，忽略即可。
            pass

    def _drain_stderr(self) -> None:
        """持续消费 stderr（并保留尾部若干行供启动失败时诊断）。"""
        proc = self._proc
        if not proc or not proc.stderr:
            return
        try:
            for line in proc.stderr:
                text = line.rstrip()
                self._stderr_tail.append(text)
                logger.debug("[node stderr] %s", text)
        except (ValueError, OSError):
            pass

    # ── RPC ───────────────────────────────────────────────────────────────────

    def rpc(self, method: str, timeout: int = 10, **params: Any) -> dict[str, Any]:
        """通用 RPC 调用。

        - JSON-RPC 业务错误包装为 :class:`MidsceneRPCError`。
        - 传输层错误包装为 :class:`MidsceneNodeServiceError`，不裸泄露 requests 异常。
        - Node 进程崩溃（连接被拒）时自动重启一次并重试。注意：重启后旧 session 已失效，
          对有状态调用会得到清晰的 "Session not found" 业务错误。
        """
        try:
            return self._post(method, timeout, **params)
        except requests.ConnectionError as exc:
            if self.is_running():
                raise MidsceneNodeServiceError(
                    f"Failed to reach Node service for method {method!r}: {exc}"
                ) from exc
            logger.warning(
                "Node service (%s) appears down during %r; restarting and retrying once.",
                self._spec.name, method,
            )
            self.ensure_started()
            try:
                return self._post(method, timeout, **params)
            except requests.RequestException as exc2:
                raise MidsceneNodeServiceError(
                    f"Node service unavailable after restart for method {method!r}: {exc2}"
                ) from exc2
        except requests.RequestException as exc:
            raise MidsceneNodeServiceError(
                f"RPC transport error for method {method!r}: {exc}"
            ) from exc

    def _post(self, method: str, timeout: int, **params: Any) -> dict[str, Any]:
        payload = {key: value for key, value in params.items() if value is not None}
        resp = requests.post(
            f"http://127.0.0.1:{self.port}/rpc",
            json={
                "jsonrpc": "2.0",
                "id": str(uuid.uuid4()),
                "method": method,
                "params": payload,
            },
            timeout=timeout,
        )
        resp.raise_for_status()
        body = resp.json()
        if "error" in body:
            err = body["error"]
            raise MidsceneRPCError(
                err.get("message", "RPC error"),
                err.get("code", -1),
                err.get("stack"),
            )
        return body.get("result", {})


# ── 进程级注册表：每个 spec 名称一个 NodeService ───────────────────────────────

_services: dict[str, NodeService] = {}
_registry_lock = threading.Lock()


def get_service(spec: ServiceSpec, config: MidsceneConfig) -> NodeService:
    """返回该 spec 对应的服务（不存在则创建并登记）。

    同一平台在进程内复用同一 Node 子进程（环境变量在启动时注入）。
    若已存在服务且再次传入的 ``config`` 与首次不一致，则抛出
    :class:`~midscene.MidsceneConfigError`，避免静默使用错误的 API Key。
    更换配置请先 :func:`reset_service` 或重启 Python 进程。
    """
    with _registry_lock:
        service = _services.get(spec.name)
        if service is None:
            service = NodeService(spec, config)
            _services[spec.name] = service
            return service
        if service._config != config:
            raise MidsceneConfigError(
                f"Node service for {spec.name!r} is already running with a different "
                f"MidsceneConfig. The Node process was started with the first config "
                f"(API key / model env are fixed at launch). "
                f"Call reset_service({spec.name!r}) before switching config, "
                f"or restart the Python process."
            )
        return service


def reset_service(name: str) -> None:
    """关闭并移除指定平台的服务（主要用于测试隔离）。"""
    with _registry_lock:
        service = _services.pop(name, None)
    if service is not None:
        service.shutdown()


def reset_all_services() -> None:
    """关闭并移除所有服务。"""
    with _registry_lock:
        services = list(_services.values())
        _services.clear()
    for service in services:
        service.shutdown()


atexit.register(reset_all_services)
