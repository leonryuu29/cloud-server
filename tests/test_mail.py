"""邮件扫描（_mail_scan）离线测试：假 IMAP，不连真邮箱。

覆盖：证书校验、第一次运行建基线、空邮箱、邮箱重建（UIDVALIDITY 变化）、只看版不推进。
"""
import datetime as dt
import email.utils
import json
import pathlib
import ssl
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _load_server  # noqa: E402,F401
import server  # noqa: E402


def _mail(uid: int, hours_ago: float, subject: str) -> bytes:
    when = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours_ago)
    return (f"From: Test <t@example.com>\r\nSubject: {subject}\r\n"
            f"Date: {email.utils.format_datetime(when)}\r\n\r\nbody {uid}\r\n").encode()


class FakeIMAP:
    """只实现 _mail_scan 用到的几个方法。mailbox = {folder: (validity, {uid: raw})}"""
    mailbox: dict = {}
    contexts: list = []

    def __init__(self, host, port, ssl_context=None, timeout=None):
        FakeIMAP.contexts.append(ssl_context)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def login(self, user, pwd):
        return "OK", [b""]

    def select(self, folder, readonly=False):
        self.folder = folder.strip('"')
        return ("OK", [b""]) if self.folder in self.mailbox else ("NO", [b""])

    def response(self, name):
        return name, [str(self.mailbox[self.folder][0]).encode()]

    def uid(self, cmd, *args):
        msgs = self.mailbox[self.folder][1]
        if cmd == "search":
            return "OK", [" ".join(map(str, sorted(msgs))).encode()]
        ids = [int(x) for x in args[0].split(",")]
        if "HEADER.FIELDS" in args[-1]:
            out = []
            for u in ids:
                date = [ln for ln in msgs[u].split(b"\r\n") if ln.startswith(b"Date:")][0]
                out += [(f"{u} (UID {u} BODY[HEADER.FIELDS (DATE)] {{1}}".encode(), date + b"\r\n\r\n"), b")"]
            return "OK", out
        return "OK", [(b"x", msgs[ids[0]]), b")"]


class MailScan(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = pathlib.Path(self.tmp.name)
        (d / "config.json").write_text(json.dumps({"mail": {"host": "imap.example.com", "user": "me@example.com",
                                                            "password": "x", "folders": ["INBOX"]}}))
        self.state = d / "state.json"
        FakeIMAP.contexts = []
        self.patches = [mock.patch.object(server, "CONFIG", d / "config.json"),
                        mock.patch.object(server, "STATE", self.state),
                        mock.patch.object(server.imaplib, "IMAP4_SSL", FakeIMAP)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def cursor(self):
        return json.loads(self.state.read_text())["mail_pos"]["me@example.com/INBOX"]

    def test_tls_verifies_certificate_and_hostname(self):
        FakeIMAP.mailbox = {"INBOX": (1, {1: _mail(1, 1, "a")})}
        server._mail_scan(advance=False)
        ctx = FakeIMAP.contexts[0]
        self.assertIsInstance(ctx, ssl.SSLContext)
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(ctx.check_hostname)

    def test_first_run_readonly_builds_baseline_then_sees_new_mail(self):
        FakeIMAP.mailbox = {"INBOX": (1, {1: _mail(1, 1, "old"), 2: _mail(2, 1, "old2")})}
        found, _ = server._mail_scan(advance=False)     # 门铃第一次跑
        self.assertEqual(found, [])                      # 旧信不算新
        self.assertEqual(self.cursor()["uid"], 2)
        FakeIMAP.mailbox["INBOX"][1][3] = _mail(3, 0.1, "new")
        found, _ = server._mail_scan(advance=False)
        self.assertEqual([m["subject"] for m in found], ["new"])

    def test_empty_mailbox_first_mail_is_not_lost(self):
        FakeIMAP.mailbox = {"INBOX": (1, {})}
        server._mail_scan(advance=False)
        self.assertEqual(self.cursor()["uid"], 0)
        FakeIMAP.mailbox["INBOX"][1][1] = _mail(1, 0.1, "first")
        found, _ = server._mail_scan(advance=False)
        self.assertEqual([m["subject"] for m in found], ["first"])

    def test_uidvalidity_change_rescans_recent_only(self):
        FakeIMAP.mailbox = {"INBOX": (1, {5: _mail(5, 1, "x")})}
        server._mail_scan(advance=False)
        FakeIMAP.mailbox = {"INBOX": (2, {1: _mail(1, 100, "ancient"), 2: _mail(2, 1, "recent")})}
        found, skipped = server._mail_scan(advance=False)
        self.assertEqual([m["subject"] for m in found], ["recent"])
        self.assertEqual(skipped, 1)
        self.assertEqual(self.cursor()["validity"], "2")

    def test_readonly_does_not_advance(self):
        FakeIMAP.mailbox = {"INBOX": (1, {1: _mail(1, 1, "a")})}
        server._mail_scan(advance=False)
        FakeIMAP.mailbox["INBOX"][1][2] = _mail(2, 0.1, "b")
        server._mail_scan(advance=False)
        self.assertEqual(self.cursor()["uid"], 1)        # 只看版不推进（R12）
        server._mail_scan(advance=True)
        self.assertEqual(self.cursor()["uid"], 2)


if __name__ == "__main__":
    unittest.main()
