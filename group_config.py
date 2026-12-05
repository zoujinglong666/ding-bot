# -*- coding: utf-8 -*-
"""钉钉群配置：统一从 groups.json 读取；文件缺失时兼容 .env 旧配置。"""
import json
import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_GROUPS_FILE = ROOT / "groups.json"
MAX_GROUPS = 8
DEFAULT_ROBOT_NAME = "智能小助手"
# 群里另一个机器人：角色扮演比较 / 他人模型固定话术 / 入站跳过名单共用。
# 默认值保持原行为，可由 DELEGATE_BOT_NAME 覆盖，代码里不再散落同一个名字。
DEFAULT_OTHER_BOT_NAME = "biubiubiu"
OTHER_BOT_NAME = os.getenv("DELEGATE_BOT_NAME", "").strip() or DEFAULT_OTHER_BOT_NAME


def _normalize_webhook(value: str) -> str:
    """同时兼容完整 webhook 与只填 access_token 两种配置方式。"""
    raw = (value or "").strip()
    if not raw:
        return ""
    if raw.startswith("http://") or raw.startswith("https://"):
        return raw
    return f"https://oapi.dingtalk.com/robot/send?access_token={raw}"


@dataclass(frozen=True)
class GroupConfig:
    """一个群的完整接入参数。"""
    name: str
    chat_id: str
    webhook: str
    keyword: str
    secret: str
    robot_name: str


def _from_env() -> list[GroupConfig]:
    """兼容旧 .env：第一群无后缀，额外群用 _2.._8 后缀。"""
    groups: list[GroupConfig] = []
    default_webhook = _normalize_webhook(
        os.getenv("ROBOT_WEBHOOK") or os.getenv("ROBOT_ACCESS_TOKEN", "")
    )
    default_name = os.getenv("ROBOT_NAME", DEFAULT_ROBOT_NAME).strip() or DEFAULT_ROBOT_NAME
    if default_webhook:
        groups.append(GroupConfig(
            name=default_name,
            chat_id=os.getenv("BOT_GROUP_ID", "").strip(),
            webhook=default_webhook,
            keyword=os.getenv("REPLY_KEYWORD", f"@{default_name}").strip(),
            secret=os.getenv("ROBOT_SECRET", "").strip(),
            robot_name=default_name,
        ))
    for idx in range(2, MAX_GROUPS + 1):
        chat_id = os.getenv(f"BOT_GROUP_ID_{idx}", "").strip()
        webhook = _normalize_webhook(
            os.getenv(f"ROBOT_WEBHOOK_{idx}") or os.getenv(f"ROBOT_ACCESS_TOKEN_{idx}", "")
        )
        if not chat_id or not webhook:
            continue
        name = os.getenv(f"ROBOT_NAME_{idx}", "").strip() or DEFAULT_ROBOT_NAME
        groups.append(GroupConfig(
            name=name,
            chat_id=chat_id,
            webhook=webhook,
            keyword=os.getenv(f"REPLY_KEYWORD_{idx}", name).strip(),
            secret=os.getenv(f"ROBOT_SECRET_{idx}", "").strip(),
            robot_name=name,
        ))
    return groups


def _from_file(path: Path) -> list[GroupConfig]:
    """从 JSON 文件读取；顶层可为 {"groups": [...]} 或直接数组。"""
    with path.open(encoding="utf-8") as fp:
        data = json.load(fp)
    raw_groups = data.get("groups") if isinstance(data, dict) else data
    if not isinstance(raw_groups, list):
        raise ValueError("群配置格式错误：顶层应为 {'groups': [...]} 或数组")

    groups: list[GroupConfig] = []
    for item in raw_groups:
        if not isinstance(item, dict):
            continue
        chat_id = str(item.get("chat_id") or item.get("group_id") or "").strip()
        webhook = _normalize_webhook(str(item.get("webhook") or item.get("access_token") or ""))
        if not chat_id or not webhook:
            continue
        robot_name = str(item.get("robot_name") or item.get("name") or DEFAULT_ROBOT_NAME).strip()
        name = str(item.get("name") or robot_name).strip()
        groups.append(GroupConfig(
            name=name,
            chat_id=chat_id,
            webhook=webhook,
            keyword=str(item.get("keyword") or robot_name).strip(),
            secret=str(item.get("secret") or "").strip(),
            robot_name=robot_name,
        ))
    return groups


def load_group_configs() -> tuple[list[GroupConfig], str]:
    """返回 (群配置列表, 配置来源)。文件存在即优先，解析失败直接抛错。"""
    custom = os.getenv("DINGTALK_GROUPS_FILE", "").strip()
    path = Path(custom).expanduser() if custom else DEFAULT_GROUPS_FILE
    if path.is_file():
        return _from_file(path), str(path)
    return _from_env(), "env"


GROUP_CONFIGS, CONFIG_SOURCE = load_group_configs()
ROBOT_NAMES = list(dict.fromkeys(
    cfg.robot_name for cfg in GROUP_CONFIGS if cfg.robot_name
)) or [DEFAULT_ROBOT_NAME]
