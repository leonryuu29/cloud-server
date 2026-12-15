"""追番门铃：系统 cron 跑（北京时间凌晨，脚本自己判断是不是德国 18 点），不用 AI。
今天有主人在追的番更新 → 叫醒大肥鱼的「今日新番」任务（enabled=0）；没有就什么都不做，不花 token。
刹车：一天只叫醒一次。"""
import datetime as dt
import json
import pathlib
import sqlite3
import sys
from zoneinfo import ZoneInfo

sys.path.insert(0, "/root/dafeiyu-mcp")
import anime                              # noqa: E402
from watchdog import run_job_now, trim   # noqa: E402  复用本机令牌

HOME = pathlib.Path("/root/dafeiyu-mcp")
STATE = HOME / "anime_bell_state.json"
LOG = HOME / "anime_bell.log"
JOB_NAME = "今日新番"
BELL_HOUR = 18


def log(msg: str):
    line = f"{dt.datetime.now(ZoneInfo('Europe/Berlin')):%Y-%m-%d %H:%M} {msg}"
    print(line)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
    trim(LOG)


def main(force: bool = False):
    now = dt.datetime.now(ZoneInfo("Europe/Berlin"))
    if not force and now.hour != BELL_HOUR:
        return                     # cron 在北京时间跑两次，只有德国 18 点那次真干活（自动适应夏令时）
    today = now.strftime("%Y-%m-%d")
    st = json.loads(STATE.read_text()) if STATE.exists() else {}
    if st.get("day") == today and not force:
        return
    s = anime.today_summary(top=0)
    STATE.write_text(json.dumps({"day": today, "mine": [anime.title(i) for i in s["mine"]]}, ensure_ascii=False))
    if not s["mine"]:
        log(f"追番门铃：在追 {s['follow_count']} 部，今天没有更新，不叫醒")
        return
    con = sqlite3.connect("file:/root/astrbot/data/data_v4.db?mode=ro", uri=True)
    row = con.execute("select job_id from cron_jobs where name=?", (JOB_NAME,)).fetchone()
    con.close()
    if not row:
        log("追番门铃：找不到「今日新番」任务（见 docs/02 怎么建）")
        return
    run_job_now(row[0])
    log(f"追番门铃：今天更新 {len(s['mine'])} 部，已叫醒大肥鱼")


if __name__ == "__main__":
    try:
        main(force="--force" in sys.argv)
    except Exception as e:      # noqa: BLE001
        log(f"追番门铃出错：{type(e).__name__}: {str(e)[:150]}")
