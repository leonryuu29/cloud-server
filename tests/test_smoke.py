"""离线冒烟测试：不连服务器、不读真实配置，只检查工具箱能导入、两种身份注册的工具对得上。

运行：python -m unittest discover -s tests -v
"""
import datetime as dt
import json
import os
import pathlib
import subprocess
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _load_server  # noqa: E402,F401  先塞好假 pyncm 再导入 server
import server  # noqa: E402

ASTRBOT_TOOLS = {
    "server_status", "server_metrics", "server_report",
    "bili_search_up", "bili_follow", "bili_unfollow", "bili_updates",
    "daily_gallery", "gallery_images", "anime_image", "render_card",
    "chat_history", "daily_report",
    "music_taste", "music_daily", "music_report_card", "music_style_card",
    "new_emails", "pc_task_add", "pc_task_status", "pc_task_report",
    "anime_today", "anime_follow", "anime_unfollow",
    "music_weekly_report", "music_weekly_card",
}
PC_TOOLS = {"server_status", "server_metrics", "chat_history", "new_emails",
            "pc_task_list", "pc_task_claim", "pc_task_done"}


def tools_for(role: str) -> list[dict]:
    env = dict(os.environ, DAFEIYU_ROLE=role)
    out = subprocess.run([sys.executable, str(HERE / "_load_server.py")], env=env,
                         capture_output=True, text=True, timeout=60)
    if out.returncode:
        raise AssertionError(out.stderr)
    return json.loads(out.stdout)


class ToolRegistry(unittest.TestCase):
    def test_astrbot_role_tools(self):
        names = {t["name"] for t in tools_for("astrbot")}
        self.assertEqual(names, ASTRBOT_TOOLS)

    def test_pc_role_is_slim(self):
        names = {t["name"] for t in tools_for("pc")}
        self.assertEqual(names, PC_TOOLS)
        self.assertEqual(names, server.PC_KEEP)

    def test_pc_role_cannot_add_tasks_or_draw(self):
        names = {t["name"] for t in tools_for("pc")}
        for forbidden in ("pc_task_add", "render_card", "daily_report", "music_daily"):
            self.assertNotIn(forbidden, names)

    def test_every_tool_has_docstring(self):
        # docstring 是给 DeepSeek 的说明书，空了大肥鱼就不知道怎么用
        for role in ("astrbot", "pc"):
            for t in tools_for(role):
                self.assertGreater(len(t["doc"].strip()), 10, f"{role}:{t['name']} 缺说明")


class PureFunctions(unittest.TestCase):
    def test_parse_day_keywords(self):
        today = dt.datetime.now(server.BERLIN).date()
        self.assertEqual(server._parse_day("today"), today)
        self.assertEqual(server._parse_day("yesterday"), today - dt.timedelta(days=1))

    def test_parse_day_iso(self):
        self.assertEqual(server._parse_day("2026-11-22"), dt.date(2026, 11, 22))

    def test_parse_day_rejects_garbage(self):
        with self.assertRaises(ValueError):
            server._parse_day("明天")

    def test_decode_mime_header(self):
        self.assertEqual(server._dec("=?utf-8?b?5aSn6IKl6bG8?="), "大肥鱼")
        self.assertEqual(server._dec(None), "")


if __name__ == "__main__":
    unittest.main()
