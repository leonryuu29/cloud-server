"""追番接口（只读 Bangumi 公开 API）：每周放送表 + 在追列表。

- 放送表 https://api.bgm.tv/calendar 按日本播出日分 7 天；缓存 12 小时，一天最多拉两次
- 在追列表存在 anime_follow.json（只碰自己目录），读改写加文件锁
- 星期按德国日期算：日本深夜档（周二 25:00 = 周三 01:00 JST）≈ 德国周二下午，所以「德国今天」对得上「日本标的那天」
"""
import datetime as dt
import fcntl
import json
import os
import pathlib
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

HOME = pathlib.Path(os.environ.get("DAFEIYU_HOME", "/root/dafeiyu-mcp"))
CACHE = HOME / "anime_calendar.json"
FOLLOW = HOME / "anime_follow.json"
API = "https://api.bgm.tv"
UA = "leonryuu29/dafeiyu-mcp (https://github.com/leonryuu29/cloud-server)"
BERLIN = ZoneInfo("Europe/Berlin")
WEEK_CN = "一二三四五六日"


def _get(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def calendar(force: bool = False) -> list:
    """返回 [{"weekday": {"id": 1..7}, "items": [...]}]。拉不到就用旧缓存。"""
    try:
        cached = json.loads(CACHE.read_text(encoding="utf-8"))
    except Exception:
        cached = None
    fresh = cached and dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(cached["at"]) < dt.timedelta(hours=12)
    if fresh and not force:
        return cached["data"]
    try:
        data = _get(f"{API}/calendar")
    except Exception:
        if cached:
            return cached["data"]
        raise
    slim = [{"weekday": d["weekday"], "items": [
        {k: it.get(k) for k in ("id", "name", "name_cn", "rating", "collection")} for it in d.get("items", [])]}
        for d in data]
    CACHE.write_text(json.dumps({"at": dt.datetime.now(dt.timezone.utc).isoformat(), "data": slim},
                                ensure_ascii=False), encoding="utf-8")
    return slim


def title(it: dict) -> str:
    return it.get("name_cn") or it.get("name") or f"#{it.get('id')}"


def heat(it: dict) -> int:
    return (it.get("collection") or {}).get("doing", 0)


def score(it: dict) -> float:
    return (it.get("rating") or {}).get("score") or 0


def weekday_today() -> int:
    return dt.datetime.now(BERLIN).isoweekday()     # 1=周一 … 7=周日，和 Bangumi 的 weekday.id 一致


def items_on(cal: list, weekday: int) -> list:
    for d in cal:
        if d["weekday"]["id"] == weekday:
            return d["items"]
    return []


def all_items(cal: list) -> list:
    return [it for d in cal for it in d["items"]]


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


def _match(keyword: str, it: dict) -> bool:
    k = keyword.strip().lower()
    return bool(k) and (k in (it.get("name") or "").lower() or k in (it.get("name_cn") or "").lower())


def search(keyword: str) -> list:
    """先在本季放送表里找（最常用），找不到再问 Bangumi 搜索。"""
    hits = [it for it in all_items(calendar()) if _match(keyword, it)]
    if hits:
        return sorted(hits, key=heat, reverse=True)
    q = urllib.parse.quote(keyword.strip())
    res = _get(f"{API}/search/subject/{q}?type=2&responseGroup=small&max_results=5")
    return [{k: it.get(k) for k in ("id", "name", "name_cn")} for it in (res.get("list") or [])]


def follow(keyword: str) -> str:
    hits = search(keyword)
    if not hits:
        return f"Bangumi 上没找到「{keyword}」。"
    exact = [h for h in hits if keyword.strip() in (h.get("name"), h.get("name_cn"))]
    pick = (exact or hits)[0]

    def add(cur):
        if any(f["id"] == pick["id"] for f in cur):
            return f"已经在追「{title(pick)}」了。"
        cur.append({"id": pick["id"], "name": title(pick)})
        return f"开始追「{title(pick)}」（bgm.tv/subject/{pick['id']}）。"
    msg = _edit_follows(add)
    others = [title(h) for h in hits[1:4] if h is not pick]
    return msg + (f" 如果不是这部，还有：{'、'.join(others)}" if others else "")


def unfollow(keyword: str) -> str:
    def drop(cur):
        gone = [f for f in cur if keyword.strip() and keyword.strip().lower() in f["name"].lower()]
        cur[:] = [f for f in cur if f not in gone]
        return gone
    gone = _edit_follows(drop)
    return f"不追了：{'、'.join(f['name'] for f in gone)}" if gone else f"在追列表里没有「{keyword}」。"


def today_summary(top: int = 8, weekday: int | None = None) -> dict:
    """代码先算好，只给 AI 一小段：今天在追的、今天热门的、在追总数。"""
    wd = weekday or weekday_today()
    today = sorted(items_on(calendar(), wd), key=heat, reverse=True)
    ids = {f["id"] for f in follows()}
    mine = [it for it in today if it["id"] in ids]
    hot = [it for it in today if it["id"] not in ids][:max(0, top)]
    return {"weekday": wd, "mine": mine, "hot": hot, "follow_count": len(ids), "total_today": len(today)}


def format_summary(s: dict) -> str:
    def line(it):
        sc = score(it)
        return f"- {title(it)}" + (f"（{sc:.1f} 分，{heat(it)} 人在看）" if sc else f"（{heat(it)} 人在看）")
    out = [f"今天德国周{WEEK_CN[s['weekday'] - 1]}，Bangumi 放送表上有 {s['total_today']} 部更新。"]
    if s["mine"]:
        out += [f"主人在追的今天更新（{len(s['mine'])} 部）："] + [line(it) for it in s["mine"]]
    else:
        out.append(f"主人在追的 {s['follow_count']} 部今天都没有更新。" if s["follow_count"] else "主人还没有在追的番（可以用 anime_follow 加）。")
    if s["hot"]:
        out += ["今天其他热门："] + [line(it) for it in s["hot"]]
    return "\n".join(out)
