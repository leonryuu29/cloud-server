"""追番（anime.py）离线测试：用按 AniList / bangumi-data 格式录好的数据，不联网。"""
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

ROWS = json.loads((HERE / "fixtures" / "anilist_schedule.json").read_text(encoding="utf-8"))
BD = json.loads((HERE / "fixtures" / "bangumi_data_sample.json").read_text(encoding="utf-8"))
NAMES = anime._slim_names(BD)
CAL = anime._slim(ROWS, NAMES)
WED = dt.date(2026, 12, 16)   # 德国周三


class Names(unittest.TestCase):
    def test_zh_names(self):
        by = {it["id"]: anime.title(it) for it in CAL}
        self.assertEqual(by[1], "葬送的芙莉莲 第二季")          # 完全对上
        self.assertEqual(by[2], "药屋少女的呢喃 第3季")         # 去掉「第3期」对上基础名
        self.assertEqual(by[4], "转生成为魔剑 第2季")
        self.assertEqual(by[5], "謎のアニメ")                    # 对不上就用日文名
        self.assertNotIn("剧场版", NAMES.values())               # 剧场版不进对照表

    def test_only_japanese_non_adult(self):
        ids = {it["id"] for it in CAL}
        self.assertNotIn(6, ids)
        self.assertNotIn(7, ids)


class Anime(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        home = pathlib.Path(self.tmp.name)
        mock.patch.multiple(anime, HOME=home, CACHE=home / "s.json", NAMES=home / "n.json",
                            FOLLOW=home / "follow.json").start()
        mock.patch.object(anime, "calendar", return_value=CAL).start()

    def tearDown(self):
        mock.patch.stopall()
        self.tmp.cleanup()

    def test_follow_by_chinese_and_today_lists_it(self):
        self.assertIn("开始追「葬送的芙莉莲 第二季」", anime.follow("芙莉莲"))
        s = anime.today_summary(top=3, day=WED)
        self.assertEqual([anime.title(i) for i in s["mine"]], ["葬送的芙莉莲 第二季"])
        text = anime.format_summary(s)
        self.assertIn("周三", text)
        self.assertIn("第10话，德国 15:00 播出", text.split("今天其他热门")[0])

    def test_follow_by_native_or_romaji(self):
        self.assertIn("开始追「药屋少女的呢喃 第3季」", anime.follow("薬屋"))
        self.assertIn("已经在追", anime.follow("kusuriya"))
        self.assertEqual(len(anime.follows()), 1)

    def test_today_uses_berlin_date(self):
        names = [anime.title(i) for i in anime.episodes_on(CAL, WED)]
        self.assertIn("药屋少女的呢喃 第3季", names)          # 日本周四 00:30 = 德国周三
        self.assertNotIn("间谍过家家 第三季", names)          # 日本周三 07:00 = 德国周二
        self.assertIn("间谍过家家 第三季", [anime.title(i) for i in anime.episodes_on(CAL, dt.date(2026, 12, 15))])

    def test_no_follow_updates_today(self):
        anime.follow("间谍过家家")
        s = anime.today_summary(top=2, day=WED)
        self.assertEqual(s["mine"], [])
        self.assertIn("今天都没有更新", anime.format_summary(s))

    def test_unfollow_and_not_found(self):
        anime.follow("转生成为魔剑")
        self.assertIn("不追了：转生成为魔剑 第2季", anime.unfollow("魔剑"))
        self.assertEqual(anime.follows(), [])
        self.assertIn("没找到「海贼王」", anime.follow("海贼王"))

    def test_hot_sorted(self):
        hot = anime.today_summary(top=6, day=WED)["hot"]
        self.assertEqual([anime.heat(i) for i in hot], sorted((anime.heat(i) for i in hot), reverse=True))


class Fetch(unittest.TestCase):
    def test_schedule_pages_and_cache(self):
        page = {"data": {"Page": {"pageInfo": {"hasNextPage": False}, "airingSchedules": ROWS}}}
        with tempfile.TemporaryDirectory() as t:
            home = pathlib.Path(t)
            with mock.patch.multiple(anime, CACHE=home / "s.json", NAMES=home / "n.json"), \
                    mock.patch.object(anime, "_post", return_value=page) as post, \
                    mock.patch.object(anime, "_get", return_value=BD) as get:
                self.assertEqual(anime.calendar(), CAL)
                self.assertEqual(anime.calendar(), CAL)
            self.assertEqual(post.call_count, 1)
            self.assertEqual(get.call_count, 1)
            self.assertIn("anilist", post.call_args[0][0])

    def test_uses_stale_cache_when_offline(self):
        with tempfile.TemporaryDirectory() as t:
            cache = pathlib.Path(t) / "s.json"
            cache.write_text(json.dumps({"at": "2000-01-01T00:00:00+00:00", "data": CAL}), encoding="utf-8")
            with mock.patch.object(anime, "CACHE", cache), mock.patch.object(anime, "_post", side_effect=OSError("x")):
                self.assertEqual(anime.calendar(), CAL)

    def test_names_offline_is_empty_not_error(self):
        with tempfile.TemporaryDirectory() as t:
            with mock.patch.object(anime, "NAMES", pathlib.Path(t) / "n.json"), \
                    mock.patch.object(anime, "_get", side_effect=OSError("x")):
                self.assertEqual(anime.names(), {})


if __name__ == "__main__":
    unittest.main()
