#!/usr/bin/env bash
set -euo pipefail
cd /opt/dafeiyu-mcp
PY=/opt/astrbot-venv/bin/python
sudo -u astrbot "$PY" -c 'from owner_access import require_owner_session; require_owner_session()'
sudo -u astrbot "$PY" - <<'EOF'
import json
import shutil
from mail_imap import write_private_json
from runtime_paths import ASTRBOT_DATA

p = ASTRBOT_DATA / "mcp_server.json"
d = {}
if p.exists():
    d = json.loads(p.read_text(encoding="utf-8-sig"))
    shutil.copy2(p, p.with_suffix(".json.bak"))
d.setdefault("mcpServers", {})["dafeiyu"] = {
    "command": "/opt/astrbot-venv/bin/python",
    "args": ["/opt/dafeiyu-mcp/server.py"],
    "active": True,
}
write_private_json(p, d)
EOF
systemctl restart astrbot
sleep 20
systemctl is-active astrbot
journalctl -u astrbot --since '-1 min' --no-pager | grep -iE 'mcp|dafeiyu|ERRO' | cut -c60-300 | tail -12
