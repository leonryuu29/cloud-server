"""追番（anime.py）离线测试：用录好的 Bangumi 放送表，不联网。"""
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "dafeiyu-mcp"))
import anime  # noqa: E402

CAL = json.loads((HERE / "fixtures" / "bgm_calendar.json").read_text(encoding="utf-8"))


class Anime(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        home = pathlib.Path(self.tmp.name)
        self.p = [mock.patch.multiple(anime, HOME=home, CACHE=home / "cal.json", FOLLOW=home / "follow.json"),
                  mock.patch.object(anime, "calendar", return_value=CAL)]
        for p in self.p:
            p.start()

    def tearDown(self):
        mock.patch.stopall()
        self.tmp.cleanup()

    def test_follow_from_calendar_and_today_lists_it_first(self):
        self.assertIn("开始追「航海王」", anime.follow("航海"))
        s = anime.today_summary(top=3, weekday=3)
        self.assertEqual([anime.title(i) for i in s["mine"]], ["航海王"])
        self.assertEqual(len(s["hot"]), 3)
        self.assertNotIn("航海王", [anime.title(i) for i in s["hot"]])
        text = anime.format_summary(s)
        self.assertIn("周三", text)
        self.assertIn("航海王", text.split("今天其他热门")[0])

    def test_follow_twice_is_idempotent(self):
        anime.follow("航海王")
        self.assertIn("已经在追", anime.follow("航海王"))
        self.assertEqual(len(anime.follows()), 1)

    def test_no_follow_updates_today(self):
        anime.follow("航海王")                      # 周三的番
        s = anime.today_summary(top=2, weekday=1)
        self.assertEqual(s["mine"], [])
        self.assertIn("今天都没有更新", anime.format_summary(s))

    def test_unfollow(self):
        anime.follow("航海王")
        self.assertIn("不追了：航海王", anime.unfollow("航海"))
        self.assertEqual(anime.follows(), [])
        self.assertIn("没有「海贼」", anime.unfollow("海贼"))

    def test_falls_back_to_search_api(self):
        with mock.patch.object(anime, "_get", return_value={"list": [{"id": 1, "name": "X", "name_cn": "某老番"}]}) as g:
            self.assertIn("开始追「某老番」", anime.follow("老番"))
        self.assertIn("/search/subject/", g.call_args[0][0])

    def test_hot_sorted_by_watchers(self):
        hot = anime.today_summary(top=6, weekday=2)["hot"]
        self.assertEqual([anime.heat(i) for i in hot], sorted((anime.heat(i) for i in hot), reverse=True))


class CalendarCache(unittest.TestCase):
    def test_uses_stale_cache_when_offline(self):
        with tempfile.TemporaryDirectory() as t:
            cache = pathlib.Path(t) / "cal.json"
            cache.write_text(json.dumps({"at": "2000-01-01T00:00:00+00:00", "data": CAL}), encoding="utf-8")
            with mock.patch.object(anime, "CACHE", cache), mock.patch.object(anime, "_get", side_effect=OSError("offline")):
                self.assertEqual(anime.calendar(), CAL)


if __name__ == "__main__":
    unittest.main()
