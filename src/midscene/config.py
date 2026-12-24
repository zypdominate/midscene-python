"""Midscene 配置（被 android / web 平台包共享）。"""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import find_dotenv, load_dotenv

from .exceptions import MidsceneConfigError

#: 配置字段 → 环境变量名（apply_env_overrides / missing_required_keys 的唯一来源）
ENV_KEYS = {
    "base_url": "MIDSCENE_MODEL_BASE_URL",
    "api_key": "MIDSCENE_MODEL_API_KEY",
    "model_name": "MIDSCENE_MODEL_NAME",
    "model_family": "MIDSCENE_MODEL_FAMILY",
    "ai_action_context": "MIDSCENE_AI_ACTION_CONTEXT",
}

#: 必填字段（缺任一项即报错）
REQUIRED_FIELDS = ("base_url", "api_key", "model_name")


def load_env_file() -> None:
    """从当前工作目录向上查找 `.env` 并加载（不覆盖进程中已有的环境变量）。

    必须使用 ``find_dotenv(usecwd=True)``：裸 ``load_dotenv()`` 默认从
    ``site-packages/midscene/`` 向上找，业务工程根目录的 ``.env`` 会找不到。
    """
    dotenv_path = find_dotenv(usecwd=True)
    if dotenv_path:
        load_dotenv(dotenv_path, override=False)


# 模块首次导入时尝试加载一次；创建配置时会再次按当前 cwd 查找。
load_env_file()


@dataclass
class MidsceneConfig:
    """Midscene AI 模型配置。

    最小配置容器，默认从环境变量或 `.env` 读取。"""

    base_url: str | None = None
    api_key: str | None = None
    model_name: str | None = None
    model_family: str | None = None
    ai_action_context: str | None = None

    def __post_init__(self) -> None:
        load_env_file()
        apply_env_overrides(self)

        missing = missing_required_keys(self)
        if missing:
            raise MidsceneConfigError(
                "Missing required environment variables for MidsceneConfig: "
                + ", ".join(missing)
                + f". cwd={os.getcwd()!r}. "
                  "Place a `.env` file in your project root (pytest/PyCharm working directory) "
                  "or export these variables. "
                  "See https://github.com/zypdominate/midscene-python#配置"
            )

    def to_node_env(self) -> dict[str, str]:
        # __post_init__ 已校验必填项，此处收窄 Optional 以满足 dict[str, str]。
        assert self.base_url is not None
        assert self.api_key is not None
        assert self.model_name is not None
        assert self.model_family is not None
        env: dict[str, str] = {
            "MIDSCENE_MODEL_BASE_URL": self.base_url,
            "MIDSCENE_MODEL_API_KEY": self.api_key,
            "MIDSCENE_MODEL_NAME": self.model_name,
            "MIDSCENE_MODEL_FAMILY": self.model_family,
        }
        if self.ai_action_context:
            env["MIDSCENE_AI_ACTION_CONTEXT"] = self.ai_action_context
        return env


def apply_env_overrides(config: MidsceneConfig) -> None:
    """未显式传入的字段回落到环境变量。"""
    for field, env_var in ENV_KEYS.items():
        if not getattr(config, field):
            setattr(config, field, os.environ.get(env_var))
    config.model_family = config.model_family or "openai"


def missing_required_keys(config: MidsceneConfig) -> list[str]:
    return [ENV_KEYS[field] for field in REQUIRED_FIELDS if not getattr(config, field)]
