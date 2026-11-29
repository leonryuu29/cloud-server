"""Validate the dedicated AstrBot profile before exposing private MCP tools."""

import json

from runtime_paths import ASTRBOT_CONFIG, CONFIG


def require_owner_session():
    owner = json.loads(CONFIG.read_text(encoding="utf-8")).get("owner_umo", "")
    if not isinstance(owner, str):
        raise RuntimeError("请在大肥鱼配置中设置主人的 QQ 私聊 UMO")
    parts = owner.split(":", 2)
    if len(parts) != 3:
        raise RuntimeError("请在大肥鱼配置中设置主人的 QQ 私聊 UMO")
    platform, kind, session = parts
    if not platform or platform == "webchat" or kind != "FriendMessage" or not session.strip():
        raise RuntimeError("请在大肥鱼配置中设置主人的 QQ 私聊 UMO")

    settings = json.loads(ASTRBOT_CONFIG.read_text(encoding="utf-8-sig"))
    platform_settings = settings.get("platform_settings", {})
    if (platform_settings.get("enable_id_white_list") is not True
            or platform_settings.get("id_whitelist") != [owner]
            or platform_settings.get("wl_ignore_admin_on_group") is not False
            or platform_settings.get("wl_ignore_admin_on_friend") is not False
            or any(ASTRBOT_CONFIG.parent.glob("config/abconf_*.json"))):
        raise RuntimeError("私有 MCP 工具要求单一 AstrBot 配置，且白名单仅含主人私聊并关闭管理员豁免")
    if settings.get("dashboard", {}).get("host") != "127.0.0.1":
        raise RuntimeError("AstrBot 后台必须绑定 IPv4 回环地址")
    return owner
