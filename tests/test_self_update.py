"""自动更新（self_update.py）离线测试：GitHub、systemctl、journalctl 全部用假的。"""
import io
import json
import pathlib
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "dafeiyu-mcp"))
import self_update as su  # noqa: E402

SHA = "a" * 40


class SelfUpdate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        self.home = root / "home"
        self.home.mkdir()
        (self.home / "server.py").write_text("OLD")
        (self.home / "config.json").write_text('{"secret": 1}')
        self.new = root / "new"          # 模拟下载解压后的仓库根目录
        (self.new / "dafeiyu-mcp").mkdir(parents=True)
        (self.new / "dafeiyu-mcp" / "server.py").write_text("NEW")
        (self.new / "dafeiyu-mcp" / "self_update.py").write_text("NEW")
        (self.new / "dafeiyu-mcp" / "config.json").write_text('{"secret": "leaked"}')
        self.patches = [
            mock.patch.multiple(su, HOME=self.home, STATE=self.home / "update_state.json",
                                LOG=self.home / "update.log", BACKUPS=self.home / "backups-code"),
            mock.patch.object(su, "latest_main", return_value=(SHA, "feat: 新东西")),
            mock.patch.object(su, "ci_green", return_value=True),
            mock.patch.object(su, "download", return_value=self.new),
            mock.patch.object(su, "run_tests", return_value=(True, "OK")),
            mock.patch.object(su, "restart_astrbot", return_value="2026-12-15 04:30:00"),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        mock.patch.stopall()
        self.tmp.cleanup()

    def state(self):
        return json.loads((self.home / "update_state.json").read_text())

    def test_success_replaces_code_but_never_config(self):
        with mock.patch.object(su, "mcp_connected", return_value=True):
            msg = su.update()
        self.assertIn("已更新到 aaaaaaa", msg)
        self.assertEqual((self.home / "server.py").read_text(), "NEW")
        self.assertEqual((self.home / "self_update.py").read_text(), "NEW")
        self.assertEqual((self.home / "config.json").read_text(), '{"secret": 1}')
        self.assertEqual(self.state()["deployed"], SHA)
        bak = next((self.home / "backups-code").iterdir())
        self.assertEqual((bak / "server.py").read_text(), "OLD")

    def test_already_latest_does_nothing(self):
        su.save_state({"deployed": SHA})
        self.assertIn("已经是最新", su.update())
        su.download.assert_not_called()

    def test_red_ci_is_not_deployed(self):
        su.ci_green.return_value = False
        self.assertIn("CI 没全绿", su.update())
        self.assertEqual((self.home / "server.py").read_text(), "OLD")

    def test_failing_tests_do_not_replace_and_are_not_retried(self):
        su.run_tests.return_value = (False, "FAILED (failures=1)")
        self.assertIn("测试没过", su.update())
        self.assertEqual((self.home / "server.py").read_text(), "OLD")
        self.assertIn("不再自动重试", su.update())

    def test_mcp_not_connected_rolls_back(self):
        with mock.patch.object(su, "mcp_connected", side_effect=[False, True]):
            msg = su.update()
        self.assertIn("已回滚", msg)
        self.assertIn("回滚后已恢复连接", msg)
        self.assertEqual((self.home / "server.py").read_text(), "OLD")
        self.assertEqual(self.state()["result"], "rollback")
        self.assertIn(SHA, self.state()["failed"])
        self.assertEqual(su.restart_astrbot.call_count, 2)

    def test_rate_limit_two_per_day(self):
        today = su.now().strftime("%Y-%m-%d")
        su.save_state({"attempts": [today + "T01:00", today + "T02:00"]})
        self.assertIn("明天再说", su.update())
        with mock.patch.object(su, "mcp_connected", return_value=True):
            self.assertIn("已更新", su.update(force=True))

    def test_check_mode_changes_nothing(self):
        self.assertIn("可以更新", su.update(check=True))
        self.assertEqual((self.home / "server.py").read_text(), "OLD")
        self.assertFalse((self.home / "update_state.json").exists())

    def test_main_logs_and_returns_error_code_on_rollback(self):
        with mock.patch.object(su, "mcp_connected", return_value=False):
            self.assertEqual(su.main([]), 1)
        self.assertIn("回滚", (self.home / "update.log").read_text())


class Download(unittest.TestCase):
    def test_download_extracts_codeload_tarball(self):
        with tempfile.TemporaryDirectory() as t:
            t = pathlib.Path(t)
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as tar:
                data = b"print('hi')"
                info = tarfile.TarInfo(f"cloud-server-{SHA}/dafeiyu-mcp/server.py")
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            target = t / "cl" / "leonryuu29" / "cloud-server" / "tar.gz"
            target.mkdir(parents=True)
            (target / SHA).write_bytes(buf.getvalue())
            out = t / "out"
            out.mkdir()
            with mock.patch.multiple(su, CODELOAD=(t / "cl").as_uri(), REPO="leonryuu29/cloud-server"):
                root = su.download(SHA, out)
            self.assertTrue((root / "dafeiyu-mcp" / "server.py").exists())


if __name__ == "__main__":
    unittest.main()
