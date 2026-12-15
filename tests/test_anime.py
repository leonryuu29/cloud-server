"""追番（anime.py）离线测试：用按 B 站时间表格式录好的数据，不联网。"""
import datetime as dt
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "dafeiyu-mcp"))
import anime  # noqa: E402

RAW = json.loads((HERE / "fixtures" / "bili_timeline.json").read_text(encoding="utf-8"))
CAL = anime._slim(RAW)
WED = dt.date(2026, 12, 16)   # 德国周三


class Anime(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        home = pathlib.Path(self.tmp.name)
        mock.patch.multiple(anime, HOME=home, CACHE=home / "cal.json", FOLLOW=home / "follow.json").start()
        mock.patch.object(anime, "calendar", return_value=CAL).start()

    def tearDown(self):
        mock.patch.stopall()
        self.tmp.cleanup()

    def test_follow_and_today_lists_it_first(self):
        self.assertIn("开始追「葬送的芙莉莲 第二季」", anime.follow("芙莉莲"))
        s = anime.today_summary(top=3, day=WED)
        self.assertEqual([anime.title(i) for i in s["mine"]], ["葬送的芙莉莲 第二季"])
        text = anime.format_summary(s)
        self.assertIn("周三", text)
        self.assertIn("第10话", text.split("今天其他热门")[0])
        self.assertIn("德国 16:00", text)                    # 北京 23:00 = 德国 16:00

    def test_today_uses_berlin_date_not_beijing(self):
        names = [anime.title(i) for i in anime.episodes_on(CAL, WED)]
        self.assertIn("迷宫饭 第二季", names)                # 北京周四 00:30 = 德国周三
        self.assertNotIn("间谍过家家 第三季", names)          # 北京周三 06:30 = 德国周二
        tue = [anime.title(i) for i in anime.episodes_on(CAL, dt.date(2026, 12, 15))]
        self.assertIn("间谍过家家 第三季", tue)

    def test_follow_twice_is_idempotent(self):
        anime.follow("葬送的芙莉莲")
        self.assertIn("已经在追", anime.follow("芙莉莲"))
        self.assertEqual(len(anime.follows()), 1)

    def test_no_follow_updates_today(self):
        anime.follow("间谍过家家")
        s = anime.today_summary(top=2, day=WED)
        self.assertEqual(s["mine"], [])
        self.assertIn("今天都没有更新", anime.format_summary(s))

    def test_unfollow(self):
        anime.follow("药屋")
        self.assertIn("不追了：药屋少女的呢喃 第三季", anime.unfollow("药屋少女"))
        self.assertEqual(anime.follows(), [])
        self.assertIn("没有「海贼」", anime.unfollow("海贼"))

    def test_not_found(self):
        self.assertIn("没找到「海贼王」", anime.follow("海贼王"))
        self.assertEqual(anime.follows(), [])

    def test_hot_sorted_and_delay_shown(self):
        s = anime.today_summary(top=6, day=WED)
        hot = s["hot"]
        self.assertEqual([anime.heat(i) for i in hot], sorted((anime.heat(i) for i in hot), reverse=True))
        self.assertIn("我推的孩子 第三季：本周停更（制作原因）", anime.format_summary(s))

    def test_num(self):
        self.assertEqual(anime._num("42.7万系列追番"), 427000)
        self.assertEqual(anime._num("-"), 0)
        self.assertEqual(anime._num("1.2亿"), 120000000)


class CalendarCache(unittest.TestCase):
    def test_uses_stale_cache_when_offline(self):
        with tempfile.TemporaryDirectory() as t:
            cache = pathlib.Path(t) / "cal.json"
            cache.write_text(json.dumps({"at": "2000-01-01T00:00:00+00:00", "data": CAL}), encoding="utf-8")
            with mock.patch.object(anime, "CACHE", cache), mock.patch.object(anime, "_get", side_effect=OSError("offline")):
                self.assertEqual(anime.calendar(), CAL)

    def test_fetch_and_cache(self):
        with tempfile.TemporaryDirectory() as t:
            cache = pathlib.Path(t) / "cal.json"
            with mock.patch.object(anime, "CACHE", cache), mock.patch.object(anime, "_get", return_value=RAW) as g:
                self.assertEqual(anime.calendar(), CAL)
                self.assertEqual(anime.calendar(), CAL)
            self.assertEqual(g.call_count, 1)
            self.assertIn("api.bilibili.com/pgc/web/timeline", g.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
