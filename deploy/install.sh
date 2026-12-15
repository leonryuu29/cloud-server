#!/usr/bin/env bash
# 一键部署 / 升级大肥鱼工具箱（在服务器上以 root 跑）。
# 用法（电脑上）：ssh ecs "curl -fsSL --retry 3 https://raw.githubusercontent.com/leonryuu29/cloud-server/main/deploy/install.sh | bash"
#   指定分支：... | bash -s -- <分支名>
# 国内服务器连不上 GitHub 时：电脑上先下好源码包 scp 过去，用 TGZ=/路径 指定本地包（见 docs/03）
# 做的事：下载代码 → 离线测试 → 备份 → 替换 *.py/*.sh → 装 cron（自动更新、追番门铃）→ 重启 AstrBot → MCP 没连上就回滚
set -euo pipefail
REF="${1:-main}"
REPO="leonryuu29/cloud-server"
PY=/root/.local/share/uv/tools/astrbot/bin/python
H=/root/dafeiyu-mcp
TS=$(date +%Y%m%d-%H%M%S)
TMP=$(mktemp -d /tmp/dafeiyu-install-XXXX)
trap 'rm -rf "$TMP"' EXIT

if [ -n "${TGZ:-}" ]; then
  echo "== 1/6 用本地源码包 $TGZ"
  cp "$TGZ" "$TMP/src.tar.gz"
else
  echo "== 1/6 下载 $REPO@$REF"
  curl -fsSL --retry 3 --retry-delay 5 --connect-timeout 15 --max-time 120 -o "$TMP/src.tar.gz" "https://codeload.github.com/$REPO/tar.gz/$REF"
fi
tar -xzf "$TMP/src.tar.gz" -C "$TMP"
SRC=$(find "$TMP" -mindepth 1 -maxdepth 1 -type d | head -1)
test -f "$SRC/dafeiyu-mcp/server.py"

echo "== 2/6 离线测试"
(cd "$SRC" && "$PY" -m compileall -q dafeiyu-mcp && "$PY" -m unittest discover -s tests 2>&1 | tail -3)
(cd "$SRC" && "$PY" -m unittest discover -s tests >/dev/null 2>&1) || { echo "测试没过，什么都没改"; exit 1; }

echo "== 3/6 备份当前代码到 $H/backups-code/$TS"
mkdir -p "$H/backups-code/$TS"
cp -p "$H"/*.py "$H"/*.sh "$H/backups-code/$TS/" 2>/dev/null || true

echo "== 4/6 替换代码（不碰 config/state/data/images/登录态）"
for f in "$SRC"/dafeiyu-mcp/*.py "$SRC"/dafeiyu-mcp/*.sh "$SRC"/dafeiyu-mcp/requirements.txt; do
  install -m 644 "$f" "$H/.$(basename "$f").new" && mv -f "$H/.$(basename "$f").new" "$H/$(basename "$f")"
done
chmod +x "$H"/*.sh
for c in dafeiyu-update dafeiyu-anime; do install -m 644 "$SRC/deploy/$c" "/etc/cron.d/$c"; done

echo "== 5/6 重启 AstrBot，等 MCP 连上"
SINCE=$(date '+%Y-%m-%d %H:%M:%S')
systemctl restart astrbot
ok=0
for i in $(seq 1 18); do
  sleep 5
  if journalctl -u astrbot --since "$SINCE" --no-pager | grep -q "Connected to MCP server dafeiyu"; then ok=1; break; fi
done
if [ "$ok" != 1 ]; then
  echo "!! 90 秒内 MCP 没连上，回滚到备份"
  cp -p "$H/backups-code/$TS/"* "$H/"
  systemctl restart astrbot
  exit 1
fi
journalctl -u astrbot --since "$SINCE" --no-pager | grep "MCP server dafeiyu" | tail -1

# 记下部署的提交号，免得自动更新以为还没部署、再装一遍（codeload 的包头里带着提交号）
"$PY" - "$TMP/src.tar.gz" "$H/update_state.json" <<'PYEOF' || true
import json, sys, tarfile, datetime
sha = tarfile.open(sys.argv[1]).pax_headers.get("comment", "")
if len(sha) == 40:
    try:
        st = json.load(open(sys.argv[2]))
    except Exception:
        st = {}
    st.update(deployed=sha, at=datetime.datetime.now().isoformat(timespec="minutes"), title="手动部署 install.sh", result="ok")
    json.dump(st, open(sys.argv[2], "w"), ensure_ascii=False, indent=1)
    print("记下版本", sha[:7])
PYEOF

echo "== 6/6 检查"
"$PY" "$H/self_update.py" --check || true
bash "$H/acceptance.sh" | tail -5 || true
echo "部署完成：$REPO@$REF"
