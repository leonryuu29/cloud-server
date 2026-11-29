"""Offline regression tests for the private deployment and mail cursor."""

import datetime as dt
import importlib.util
import json
import sqlite3
import ssl
import sys
import tempfile
import types
import unittest
from email.utils import format_datetime
from pathlib import Path
from unittest.mock import Mock, patch

SOURCE = Path(__file__).resolve().parents[1] / "dafeiyu-mcp"
sys.path.insert(0, str(SOURCE))

import mail_imap
import owner_access
import pc_queue
import set_mail


class Mailbox:
    def __init__(self, validity="10", uids=()):
        self.validity = validity
        self.uids = uids

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def login(self, user, password):
        pass

    def list(self):
        return "OK", [b'() "/" "INBOX"']

    def select(self, folder, *, readonly):
        if not readonly:
            raise AssertionError("The mailbox must be selected read-only")
        return "OK", []

    def response(self, name):
        return name, [self.validity.encode()]

    def uid(self, operation, *args):
        if operation == "search":
            return "OK", [" ".join(map(str, self.uids)).encode()]
        date = format_datetime(dt.datetime.now(dt.timezone.utc))
        message = f"Date: {date}\r\nSubject: Example\r\nFrom: fixture@test.invalid\r\n\r\nText".encode()
        uids = args[0].split(",")
        return "OK", [(f"0 (UID {uid} BODY[] {{0}}".encode(), message) for uid in uids]


class MailTests(unittest.TestCase):
    def setUp(self):
        workspace = self.enterContext(tempfile.TemporaryDirectory())
        home = self.home = Path(workspace)
        self.state = home / "mail_state.json"
        self.legacy = home / "state.json"
        self.config = home / "config.json"
        self.enterContext(patch.multiple(mail_imap, MAIL_STATE=self.state, MAIL_LOCK=home / "lock", STATE=self.legacy))
        self.enterContext(patch.object(set_mail, "CONFIG", self.config))
        self.mailbox = Mailbox()
        self.connection = self.enterContext(patch.object(mail_imap.imaplib, "IMAP4_SSL", return_value=self.mailbox))
        self.cfg = {"host": "imap.web.de", "user": "fixture@web.de", "password": "fixture"}
        self.key = f"{self.cfg['user']}/INBOX"

    def test_setup_uses_verified_tls_and_initializes_an_empty_mailbox(self):
        set_mail.configure_mail(self.cfg["user"], self.cfg["password"])
        self.assertEqual(json.loads(self.state.read_text())[self.key], {"validity": "10", "uid": 0})
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)
        self.mailbox.uids = (1,)
        found, _ = mail_imap.scan_mail(self.cfg, require_cursor=True)
        self.assertEqual([message["uid"] for message in found], [1])
        for call in self.connection.call_args_list:
            self.assertEqual(call.kwargs["ssl_context"].verify_mode, ssl.CERT_REQUIRED)
            self.assertTrue(call.kwargs["ssl_context"].check_hostname)

    def test_failed_certificate_validation_leaves_local_files_unchanged(self):
        self.connection.side_effect = ssl.SSLCertVerificationError()
        with self.assertRaises(ssl.SSLCertVerificationError):
            set_mail.configure_mail(self.cfg["user"], self.cfg["password"])
        self.assertFalse(self.state.exists())
        self.assertFalse(self.config.exists())

    def test_read_only_check_does_not_seed_an_uninitialized_cursor(self):
        with self.assertRaisesRegex(RuntimeError, "尚未初始化"):
            mail_imap.scan_mail(self.cfg, require_cursor=True)
        self.assertFalse(self.state.exists())
        self.mailbox.uids = (100,)
        self.assertEqual(mail_imap.scan_mail(self.cfg, initialize=True), ([], 0))
        self.mailbox.uids = (100, 101)
        found, _ = mail_imap.scan_mail(self.cfg, initialize=True)
        self.assertEqual([message["uid"] for message in found], [101])
        self.assertEqual(json.loads(self.state.read_text())[self.key]["uid"], 100)

    def test_legacy_cursor_is_preserved_by_setup(self):
        old = {"mail_pos": {self.key: {"validity": "10", "uid": 8}}, "bili_seen": ["kept"]}
        self.legacy.write_text(json.dumps(old))
        self.mailbox.uids = (8, 9)
        set_mail.configure_mail(self.cfg["user"], self.cfg["password"])
        self.assertEqual(json.loads(self.state.read_text()), old["mail_pos"])
        self.assertEqual(json.loads(self.legacy.read_text()), old)
        found, _ = mail_imap.scan_mail(self.cfg, advance=True)
        self.assertEqual([message["uid"] for message in found], [9])
        self.assertEqual(json.loads(self.state.read_text())[self.key]["uid"], 9)

    def test_uidvalidity_change_leaves_recent_messages_pending(self):
        self.state.write_text(json.dumps({self.key: {"validity": "10", "uid": 100}}))
        self.mailbox.validity = "11"
        self.mailbox.uids = (1,)
        with self.assertRaisesRegex(RuntimeError, "UIDVALIDITY"):
            mail_imap.scan_mail(self.cfg, require_cursor=True)
        with self.assertLogs(level="WARNING"):
            found, _ = mail_imap.scan_mail(self.cfg, initialize=True)
        self.assertEqual([(message["validity"], message["uid"]) for message in found], [("11", 1)])
        self.assertEqual(json.loads(self.state.read_text())[self.key], {"validity": "11", "uid": 0})

    def test_doorbell_wakes_the_configured_job_for_mail_after_initialization(self):
        server = types.ModuleType("server")
        server._mail_scan = lambda **options: mail_imap.scan_mail(self.cfg, **options)
        watchdog = types.ModuleType("watchdog")
        watchdog.run_job_now = Mock()
        watchdog.trim = Mock()
        doorbell = load_mcp_module("mail_check", server=server, watchdog=watchdog)
        doorbell.STATE = self.home / "doorbell_state.json"
        doorbell.LOG = self.home / "doorbell.log"
        doorbell.ASTRBOT_DB = self.home / "astrbot.db"
        add_cron_job(doorbell.ASTRBOT_DB, "important-mail", "重要邮件")

        doorbell.main(force=True)
        watchdog.run_job_now.assert_not_called()
        self.mailbox.uids = (1,)
        doorbell.main(force=True)
        watchdog.run_job_now.assert_called_once_with("important-mail")
        self.assertEqual(json.loads(self.state.read_text())[self.key]["uid"], 0)


class OwnerTests(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        config = home / "config.json"
        astrbot = home / "cmd_config.json"
        self.enterContext(patch.multiple(owner_access, CONFIG=config, ASTRBOT_CONFIG=astrbot))
        self.owner = "qq:FriendMessage:owner-test"
        config.write_text(json.dumps({"owner_umo": self.owner}))
        self.settings = {
            "enable_id_white_list": True,
            "id_whitelist": [self.owner],
            "wl_ignore_admin_on_group": False,
            "wl_ignore_admin_on_friend": False,
        }

    def write_settings(self, host="127.0.0.1", **override):
        payload = {"platform_settings": self.settings | override, "dashboard": {"host": host}}
        owner_access.ASTRBOT_CONFIG.write_text(json.dumps(payload))

    def test_owner_is_the_only_configured_chat_origin(self):
        self.write_settings()
        self.assertEqual(owner_access.require_owner_session(), self.owner)
        for override in [
            {"enable_id_white_list": False},
            {"id_whitelist": []},
            {"id_whitelist": [self.owner, "qq:GroupMessage:test"]},
            {"wl_ignore_admin_on_friend": True},
            {"wl_ignore_admin_on_group": True},
            {"host": "0.0.0.0"},
        ]:
            with self.subTest(override=override):
                self.write_settings(**override)
                with self.assertRaises(RuntimeError):
                    owner_access.require_owner_session()


class FakeMCP:
    def __init__(self, name):
        self.tools = set()

    def tool(self):
        def register(fn):
            self.tools.add(fn.__name__)
            return fn
        return register


def load_mcp_module(name, **extra_modules):
    stubs = {name: types.ModuleType(name) for name in
             ("mcp", "mcp.server", "mcp.server.fastmcp", "bili", "cards", "report",
              "music_card", "style_map", "ncm")}
    stubs["mcp.server.fastmcp"].FastMCP = FakeMCP
    stubs.update(extra_modules)
    spec = importlib.util.spec_from_file_location(name, SOURCE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, stubs):
        spec.loader.exec_module(module)
    return module


def add_cron_job(db, job_id, name):
    with sqlite3.connect(db) as conn:
        conn.execute("create table cron_jobs (job_id, name)")
        conn.execute("insert into cron_jobs values (?, ?)", (job_id, name))


class DesktopTests(unittest.TestCase):
    def test_desktop_only_has_task_tools_and_signals_after_persisting_result(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        tasks = home / "tasks.json"
        signal = home / "report.request"
        tasks.write_text(json.dumps([{"id": 1, "status": "pending", "title": "Fixture",
                                      "detail": "Fixture", "created": "Today"}]))
        self.enterContext(patch.multiple(pc_queue, PC_TASKS=tasks, REPORT_REQUEST=signal))
        pc = load_mcp_module("pc_server")
        self.assertEqual(pc.mcp.tools, {"pc_task_list", "pc_task_claim", "pc_task_done"})
        self.assertIn("#1", pc.pc_task_list())
        pc.pc_task_claim(1, "PC")
        self.assertEqual(pc_queue.read_tasks()[0]["status"], "claimed")
        pc.pc_task_done(1, "Completed")
        self.assertEqual(pc_queue.read_tasks()[0]["result"], "Completed")
        self.assertTrue(signal.exists())

    def test_history_query_limits_reads_to_the_owner_origin(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        db = home / "astrbot.db"
        owner = "qq:FriendMessage:owner-test"
        with sqlite3.connect(db) as conn:
            conn.execute("create table conversations (platform_id, user_id, content)")
            conn.executemany("insert into conversations values (?, ?, ?)", [
                ("qq", owner, "Expected message"),
                ("qq", "qq:FriendMessage:other-test", "Other message"),
                ("webchat", owner, "Dashboard message"),
            ])
        server = load_mcp_module("server")
        with patch.object(server, "ASTRBOT_DB", db), patch.object(server, "require_owner_session", return_value=owner):
            self.assertEqual(server._owner_history_rows(), [("Expected message",)])

    def test_reporter_only_requests_the_configured_report_for_completed_tasks(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        tasks = home / "tasks.json"
        db = home / "astrbot.db"
        add_cron_job(db, "task-report", "电脑任务汇报")
        self.enterContext(patch.object(pc_queue, "PC_TASKS", tasks))
        watchdog = load_mcp_module("watchdog", jwt=types.ModuleType("jwt"))
        watchdog.ASTRBOT_DB = db
        watchdog.require_owner_session = Mock()
        watchdog.run_job_now = Mock()
        tasks.write_text('[{"status": "claimed"}]')
        watchdog.report_pc_tasks()
        watchdog.run_job_now.assert_not_called()
        tasks.write_text('[{"status": "done", "reported": false}]')
        watchdog.report_pc_tasks()
        watchdog.run_job_now.assert_called_once_with("task-report")


if __name__ == "__main__":
    unittest.main()
