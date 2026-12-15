"""网易云周报（music_weekly.py）离线测试：合成 csv，不连网易云。"""
import csv
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "dafeiyu-mcp"))
import music_weekly as mw  # noqa: E402

WEEK_H = ["date", "rank", "song_id", "name", "artists", "album", "plays"]
REC_H = ["date", "idx", "song_id", "name", "artists", "album", "reason"]


def write(path, header, rows):
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


class Weekly(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = pathlib.Path(self.tmp.name)
        write(self.d / "week_record.csv", WEEK_H, [
            # 上周快照 12-01
            ["2026-12-01", 1, "1", "夜に駆ける", "YOASOBI", "", 20],
            ["2026-12-01", 2, "2", "晴天", "周杰伦", "", 5],
            ["2026-12-01", 3, "9", "老歌", "某人", "", 3],
            # 推荐前一天 12-04：歌 3 还没出现
            ["2026-12-04", 1, "1", "夜に駆ける", "YOASOBI", "", 12],
            # 本周快照 12-08
            ["2026-12-08", 1, "1", "夜に駆ける", "YOASOBI", "", 30],
            ["2026-12-08", 2, "3", "アイドル", "YOASOBI / Ayase", "", 10],
            ["2026-12-08", 3, "2", "晴天", "周杰伦", "", 2],
            ["2026-12-08", 4, "4", "Shape of You", "Ed Sheeran", "", 1],
        ])
        write(self.d / "daily_recommend.csv", REC_H, [
            ["2026-12-05", 1, "3", "アイドル", "YOASOBI", "", ""],     # 推荐后真的听了 → 命中
            ["2026-12-05", 2, "5", "没听", "谁", "", ""],
            ["2026-12-06", 1, "1", "夜に駆ける", "YOASOBI", "", ""],   # 推荐前就在听 → 不算
            ["2026-12-06", 2, "6", "也没听", "谁", "", ""],
            ["2026-11-20", 1, "4", "太早", "x", "", ""],              # 不在 7 天窗口里
        ])

    def tearDown(self):
        self.tmp.cleanup()

    def test_totals_and_comparison(self):
        w = mw.weekly(self.d)
        self.assertEqual((w["end"], w["prev"]), ("2026-12-08", "2026-12-01"))
        self.assertEqual(w["total_plays"], 43)
        self.assertEqual(w["prev_total_plays"], 28)
        self.assertEqual(w["song_count"], 4)
        self.assertEqual(w["top_songs"][0], ("夜に駆ける", "YOASOBI", 30))

    def test_artists_split_and_weighted_by_plays(self):
        w = mw.weekly(self.d)
        self.assertEqual(w["top_artists"][0], ("YOASOBI", 40))
        self.assertIn(("Ayase", 10), w["top_artists"])

    def test_new_and_dropped(self):
        w = mw.weekly(self.d)
        self.assertEqual({n for n, _, _ in w["new"]}, {"アイドル", "Shape of You"})
        self.assertEqual(w["dropped"], [("老歌", "某人")])

    def test_recommend_hit_rate_ignores_songs_heard_before(self):
        w = mw.weekly(self.d)
        self.assertEqual(w["rec_total"], 4)
        self.assertEqual(w["rec_hits"], [("アイドル", "YOASOBI")])
        self.assertEqual(mw.hit_rate(w), 25)

    def test_language_by_plays(self):
        w = mw.weekly(self.d)
        self.assertEqual(w["lang"]["日语"], 93)
        self.assertEqual(sum(w["lang"].values()), 100)

    def test_first_week_without_previous(self):
        w = mw.weekly(self.d, end="2026-12-04")
        self.assertIsNone(w["prev"])
        self.assertIn("没有上周数据", mw.format_weekly(w))

    def test_no_data(self):
        with tempfile.TemporaryDirectory() as t, self.assertRaises(RuntimeError):
            mw.weekly(pathlib.Path(t))

    def test_text_is_compact(self):
        text = mw.format_weekly(mw.weekly(self.d))
        self.assertIn("命中率", text)
        self.assertLess(len(text), 1500)


if __name__ == "__main__":
    unittest.main()
