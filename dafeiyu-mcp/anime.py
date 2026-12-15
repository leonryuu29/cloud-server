"""追番接口（只读 B 站公开番剧时间表）+ 在追列表。

- 北京服务器连不上 Bangumi（api.bgm.tv 被墙），所以数据源用 B 站：
  https://api.bilibili.com/pgc/web/timeline?types=1&before=6&after=6 （前后各 6 天的每日更新，不用登录）
- 时间表缓存 6 小时；拉不到就用旧缓存
- 「今天」按德国日期算：每一集有准确的上线时间戳 pub_ts，直接换成德国时间判断是不是今天
- 只能追 B 站上有的番；番剧编号是 B 站的 season_id（bilibili.com/bangumi/play/ss<id>）
- 在追列表存在 anime_follow.json（只碰自己目录），读改写加文件锁
"""
import datetime as dt
import fcntl
import json
import os
import pathlib
import re
import urllib.request
from zoneinfo import ZoneInfo

HOME = pathlib.Path(os.environ.get("DAFEIYU_HOME", "/root/dafeiyu-mcp"))
CACHE = HOME / "anime_timeline.json"
FOLLOW = HOME / "anime_follow.json"
API = "https://api.bilibili.com/pgc/web/timeline?types=1&before=6&after=6"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
BERLIN = ZoneInfo("Europe/Berlin")
WEEK_CN = "一二三四五六日"


def _get(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://www.bilibili.com/anime/timeline/",
                                               "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def _num(s) -> int:
    """'42.7万系列追番' → 427000；'-' → 0。"""
    m = re.search(r"([\d.]+)\s*(亿|万)?", str(s or ""))
    if not m:
        return 0
    return int(float(m.group(1)) * {"亿": 1e8, "万": 1e4}.get(m.group(2), 1))


def _slim(data: dict) -> list:
    """B 站返回按天分组；摊平成一集一条，只留要用的字段。"""
    out = []
    for day in data.get("result") or []:
        for e in day.get("episodes") or []:
            out.append({"id": e.get("season_id"), "name": e.get("title") or "", "ep": e.get("pub_index") or "",
                        "ts": e.get("pub_ts") or 0, "heat": _num(e.get("follows")),
                        "delay": bool(e.get("delay")), "delay_reason": e.get("delay_reason") or ""})
    return out


def calendar(force: bool = False) -> list:
    """返回前后 6 天的每一集 [{"id","name","ep","ts","heat","delay","delay_reason"}]。拉不到就用旧缓存。"""
    try:
        cached = json.loads(CACHE.read_text(encoding="utf-8"))
    except Exception:
        cached = None
    fresh = cached and dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(cached["at"]) < dt.timedelta(hours=6)
    if fresh and not force:
        return cached["data"]
    try:
        raw = _get(API)
        if raw.get("code") != 0:
            raise RuntimeError(f"B 站返回 code={raw.get('code')} {raw.get('message')}")
        data = _slim(raw)
    except Exception:
        if cached:
            return cached["data"]
        raise
    CACHE.write_text(json.dumps({"at": dt.datetime.now(dt.timezone.utc).isoformat(), "data": data},
                                ensure_ascii=False), encoding="utf-8")
    return data


def title(it: dict) -> str:
    return it.get("name") or f"ss{it.get('id')}"


def heat(it: dict) -> int:
    return it.get("heat") or 0


def berlin_time(it: dict) -> dt.datetime:
    return dt.datetime.fromtimestamp(it.get("ts") or 0, BERLIN)


def today_berlin() -> dt.date:
    return dt.datetime.now(BERLIN).date()


def episodes_on(cal: list, day: dt.date) -> list:
    """德国日期 day 当天上线的集，同一部番只留一条（按上线时间排）。"""
    seen, out = set(), []
    for it in sorted(cal, key=lambda i: i.get("ts") or 0):
        if berlin_time(it).date() == day and it["id"] not in seen:
            seen.add(it["id"])
            out.append(it)
    return out


def all_seasons(cal: list) -> list:
    """时间表里出现过的番（去重，热度高的在前）。"""
    best = {}
    for it in cal:
        if it["id"] not in best or heat(it) > heat(best[it["id"]]):
            best[it["id"]] = it
    return sorted(best.values(), key=heat, reverse=True)


def follows() -> list:
    try:
        return json.loads(FOLLOW.read_text(encoding="utf-8"))
    except Exception:
        return []


def _edit_follows(fn):
    with open(HOME / ".anime_follow.lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        cur = follows()
        out = fn(cur)
        FOLLOW.write_text(json.dumps(cur, ensure_ascii=False, indent=1), encoding="utf-8")
        return out


def _norm(s: str) -> str:
    return re.sub(r"[\s·・:：!！?？,，.。~～\-—（）()「」『』]", "", (s or "").lower())


def search(keyword: str) -> list:
    """在 B 站前后两周的放送表里找（正在连载的都在里面）。"""
    k = _norm(keyword)
    if not k:
        return []
    return [it for it in all_seasons(calendar()) if k in _norm(it.get("name"))]


def follow(keyword: str) -> str:
    hits = search(keyword)
    if not hits:
        return (f"B 站这两周的放送表里没找到「{keyword}」：可能没在连载，或者 B 站没有这部。"
                "换个叫法（中文名的一部分）再试试。")
    exact = [h for h in hits if _norm(keyword) == _norm(h.get("name"))]
    pick = (exact or hits)[0]

    def add(cur):
        if any(f["id"] == pick["id"] for f in cur):
            return f"已经在追「{title(pick)}」了。"
        cur.append({"id": pick["id"], "name": title(pick)})
        return f"开始追「{title(pick)}」（bilibili.com/bangumi/play/ss{pick['id']}）。"
    msg = _edit_follows(add)
    others = [title(h) for h in hits[1:4] if h is not pick]
    return msg + (f" 如果不是这部，还有：{'、'.join(others)}" if others else "")


def unfollow(keyword: str) -> str:
    k = _norm(keyword)

    def drop(cur):
        gone = [f for f in cur if k and k in _norm(f["name"])]
        cur[:] = [f for f in cur if f not in gone]
        return gone
    gone = _edit_follows(drop)
    return f"不追了：{'、'.join(f['name'] for f in gone)}" if gone else f"在追列表里没有「{keyword}」。"


def today_summary(top: int = 8, day: dt.date | None = None) -> dict:
    """代码先算好，只给 AI 一小段：今天（德国日期）在追的、今天热门的、在追总数。"""
    day = day or today_berlin()
    today = episodes_on(calendar(), day)
    ids = {f["id"] for f in follows()}
    mine = [it for it in today if it["id"] in ids]
    hot = sorted((it for it in today if it["id"] not in ids), key=heat, reverse=True)[:max(0, top)]
    return {"weekday": day.isoweekday(), "mine": mine, "hot": hot, "follow_count": len(ids), "total_today": len(today)}


def format_summary(s: dict) -> str:
    def line(it):
        when = berlin_time(it).strftime("%H:%M")
        if it.get("delay"):
            return f"- {title(it)}：本周停更" + (f"（{it['delay_reason']}）" if it.get("delay_reason") else "")
        extra = f"，{heat(it) / 1e4:.1f} 万人追" if heat(it) >= 1e4 else ""
        return f"- {title(it)} {it.get('ep', '')}（德国 {when} 上线{extra}）"
    out = [f"今天德国周{WEEK_CN[s['weekday'] - 1]}，B 站放送表上有 {s['total_today']} 部更新。"]
    if s["mine"]:
        out += [f"主人在追的今天更新（{len(s['mine'])} 部）："] + [line(it) for it in s["mine"]]
    else:
        out.append(f"主人在追的 {s['follow_count']} 部今天都没有更新。" if s["follow_count"] else "主人还没有在追的番（可以用 anime_follow 加）。")
    if s["hot"]:
        out += ["今天其他热门："] + [line(it) for it in s["hot"]]
    return "\n".join(out)
