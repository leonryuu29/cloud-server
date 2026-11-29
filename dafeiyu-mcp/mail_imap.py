"""IMAP transport and the local mailbox cursor shared by setup and polling."""

import datetime as dt
import email
import email.header
import email.utils
import fcntl
import imaplib
import json
import logging
import re
import ssl
import tempfile
from contextlib import contextmanager
from pathlib import Path

from runtime_paths import HOME, STATE

MAIL_STATE = HOME / "mail_state.json"
MAIL_LOCK = HOME / "mail.lock"


@contextmanager
def connect_mail(cfg):
    context = ssl.create_default_context()
    with imaplib.IMAP4_SSL(cfg["host"], 993, ssl_context=context, timeout=30) as mailbox:
        mailbox.login(cfg["user"], cfg["password"])
        yield mailbox


def require_ok(result, operation):
    status, data = result
    if status != "OK":
        raise RuntimeError(f"IMAP {operation} 失败")
    return data


def folder_uids(mailbox, folder):
    escaped = folder.replace("\\", "\\\\").replace('"', '\\"')
    require_ok(mailbox.select(f'"{escaped}"', readonly=True), "SELECT")
    _, uidvalidity = mailbox.response("UIDVALIDITY")
    if not uidvalidity or not uidvalidity[0] or not uidvalidity[0].isdigit():
        raise RuntimeError("IMAP 未返回有效的 UIDVALIDITY")
    data = require_ok(mailbox.uid("search", None, "ALL"), "UID SEARCH")
    if not data or data[0] is None:
        raise RuntimeError("IMAP 未返回 UID SEARCH 结果")
    return uidvalidity[0].decode("ascii"), [int(uid) for uid in data[0].split()]


def write_private_json(path, value):
    temp = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    pending = Path(temp.name)
    try:
        with temp:
            json.dump(value, temp, ensure_ascii=False, indent=1)
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def load_cursors():
    if MAIL_STATE.exists():
        return json.loads(MAIL_STATE.read_text(encoding="utf-8"))
    if STATE.exists():
        # Reuse the cursor from deployments that shared state with Bilibili.
        return json.loads(STATE.read_text(encoding="utf-8")).get("mail_pos", {})
    return {}


def scan_mail(cfg, *, advance=False, initialize=False, require_cursor=False, max_count=15, recent_hours=48):
    if max_count < 1:
        raise ValueError("max_count must be positive")
    with MAIL_LOCK.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        pos = load_cursors()
        previous = {key: cursor.copy() for key, cursor in pos.items()}
        found, skipped = _scan(cfg, pos, advance, initialize, require_cursor, max_count, recent_hours)
        if (advance or initialize) and (pos != previous or not MAIL_STATE.exists()):
            write_private_json(MAIL_STATE, pos)
        return found, skipped


def _dec(s) -> str:
    out = ""
    for part, enc in email.header.decode_header(s or ""):
        out += part.decode(enc or "utf-8", "replace") if isinstance(part, bytes) else part
    return out


def _body(msg) -> str:
    for part in msg.walk():
        if part.get_content_type() == "text/plain":
            payload = part.get_payload(decode=True) or b""
            return payload.decode(part.get_content_charset() or "utf-8", "replace")
    for part in msg.walk():
        if part.get_content_type() == "text/html":
            html = (part.get_payload(decode=True) or b"").decode(part.get_content_charset() or "utf-8", "replace")
            return re.sub(r"<[^>]+>", " ", html)
    return ""


def _scan(cfg, pos, advance, initialize, require_cursor, max_count, recent_hours):
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=recent_hours)
    found, skipped = [], 0
    with connect_mail(cfg) as M:
        for folder in cfg.get("folders", ["INBOX"]):
            validity, all_uids = folder_uids(M, folder)
            key = f"{cfg['user']}/{folder}"
            rec = pos.get(key)
            if not rec:
                if require_cursor:
                    raise RuntimeError("邮件游标尚未初始化")
                if advance or initialize:
                    pos[key] = {"validity": validity, "uid": max(all_uids, default=0)}
                continue
            if rec["validity"] != validity:
                if require_cursor:
                    raise RuntimeError("邮箱 UIDVALIDITY 已变，等待门铃重建游标")
                if not (advance or initialize):
                    continue
                logging.warning("邮箱 UIDVALIDITY 已变，重新检查近期邮件")
                rec = pos[key] = {"validity": validity, "uid": 0}
            uids = [u for u in all_uids if u > rec["uid"]]
            if uids:
                hd = require_ok(M.uid("fetch", ",".join(map(str, uids[-500:])),
                                      "(UID BODY.PEEK[HEADER.FIELDS (DATE)])"), "UID FETCH")
                recent = []
                for part in hd:
                    if not isinstance(part, tuple):
                        continue
                    uid = int(re.search(rb"UID (\d+)", part[0]).group(1))
                    date_s = email.message_from_bytes(part[1])["Date"]
                    try:
                        when = email.utils.parsedate_to_datetime(date_s)
                        when = when if when.tzinfo else when.replace(tzinfo=dt.timezone.utc)
                    except Exception:
                        when = None
                    if when is None or when >= cutoff:
                        recent.append(uid)
                    else:
                        skipped += 1
                todo = sorted(recent)[:max_count]       # 从早到晚，一次最多 max_count 封
                for uid in todo:
                    md = require_ok(M.uid("fetch", str(uid), "(BODY.PEEK[])"), "UID FETCH")
                    msg = email.message_from_bytes(md[0][1])
                    found.append({"folder": folder, "validity": validity, "uid": uid,
                                  "from": _dec(msg["From"]), "subject": _dec(msg["Subject"]),
                                  "date": msg["Date"], "snippet": re.sub(r"\s+", " ", _body(msg))[:300]})
                if advance:
                    # 全处理完 → 推进到最新；还有剩的 → 只推进到处理过的最后一封，剩下的下次处理
                    rec["uid"] = max(uids) if len(recent) <= max_count else todo[-1]
    return found, skipped
