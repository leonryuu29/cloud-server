"""Read the mailbox account and app password from stdin, then verify and save."""

import json
import re
import sys

from mail_imap import connect_mail, require_ok, scan_mail, write_private_json
from runtime_paths import CONFIG


def utf7(name: str) -> str:
    def dec(m):
        s = m.group(1)
        return "&" if not s else ("+" + s.replace(",", "/") + "-").encode().decode("utf-7")
    return re.sub(r"&([^-]*)-", dec, name)


HOSTS = {"qq.com": "imap.qq.com", "foxmail.com": "imap.qq.com", "web.de": "imap.web.de",
         "gmx.de": "imap.gmx.net", "gmx.net": "imap.gmx.net", "163.com": "imap.163.com"}


def configure_mail(user, password):
    host = HOSTS.get(user.rsplit("@", 1)[-1].lower())
    if not host:
        raise ValueError("不支持该邮箱域名")
    mail = {"host": host, "user": user, "password": password}
    with connect_mail(mail) as mailbox:
        folders = []
        for raw in require_ok(mailbox.list(), "LIST"):
            if raw is None:
                continue
            name = raw.decode().rsplit(' "/" ', 1)[-1].strip().strip('"')
            folders.append((name, utf7(name)))
    mail["folders"] = list(dict.fromkeys(["INBOX"] + [name for name, label in folders if "gmail" in label.lower()]))
    cfg = json.loads(CONFIG.read_text(encoding="utf-8")) if CONFIG.exists() else {}
    scan_mail(mail, initialize=True)
    cfg["mail"] = mail
    write_private_json(CONFIG, cfg)


def main():
    lines = sys.stdin.read().splitlines()
    if len(lines) != 2 or not all(line.strip() for line in lines):
        print("请输入两行：邮箱地址和授权码", file=sys.stderr)
        return 1
    try:
        configure_mail(lines[0].strip(), lines[1].strip().replace(" ", ""))
    except Exception as error:
        print(f"邮箱验证或配置失败（{type(error).__name__}）", file=sys.stderr)
        return 1
    print("邮箱已验证，监控位置和配置已保存。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
