"""追番接口：放送表用 AniList，中文名用 bangumi-data 补。在追列表存本地。

为什么是这两个（2026-12-15 在北京服务器上实测）：
- Bangumi（api.bgm.tv）被墙；B 站番剧时间表在大陆几乎没有日本新番；MyAnimeList（Jikan）超时
- AniList GraphQL（graphql.anilist.co）能通：每一集的准确播出时间 airingAt 和集数，但只有日文名 / 罗马音
- bangumi-data 走 jsDelivr（cdn.jsdelivr.net）能通：带中文译名，每周拉一次做「日文名 → 中文名」对照表

- 放送表：前 2 天到后 7 天的每一集，缓存 6 小时；拉不到就用旧缓存
- 「今天」按德国日期算：把每集的 airingAt 换成德国时间
- 只看日本、非成人的番；番剧编号是 AniList 的 media id（anilist.co/anime/<id>）
- 在追列表存在 anime_follow.json（只碰自己目录），读改写加文件锁
"""
import datetime as dt
import fcntl
import json
import os
import pathlib
import re
import time
import urllib.request
from zoneinfo import ZoneInfo

HOME = pathlib.Path(os.environ.get("DAFEIYU_HOME", "/root/dafeiyu-mcp"))
CACHE = HOME / "anime_schedule.json"
NAMES = HOME / "anime_names.json"
FOLLOW = HOME / "anime_follow.json"
ANILIST = "https://graphql.anilist.co"
BANGUMI_DATA = "https://cdn.jsdelivr.net/npm/bangumi-data@0.3/dist/data.json"
UA = "Mozilla/5.0 (X11; Linux x86_64) dafeiyu-mcp"
BERLIN = ZoneInfo("Europe/Berlin")
WEEK_CN = "一二三四五六日"
QUERY = """query($a:Int,$b:Int,$p:Int){Page(page:$p,perPage:50){pageInfo{hasNextPage}
airingSchedules(airingAt_greater:$a,airingAt_lesser:$b,sort:TIME){airingAt episode
media{id popularity isAdult countryOfOrigin title{native romaji}}}}}"""
SEASON = re.compile(r"\s*(?:第\s*(\d+)\s*期|第?\s*(\d+)\s*クール|(\d+)(?:st|nd|rd|th)\s*season|season\s*(\d+)|\(tv\)|（tv）)\s*$", re.I)


def _post(url: str, body: dict):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={
        "User-Agent": UA, "Content-Type": "application/json", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def _get(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def _norm(s: str) -> str:
    return re.sub(r"[\s·・:：!！?？,，.。~～〜\-—_（）()「」『』\[\]【】/／&＆'\"’“”]", "", (s or "").lower())


def _base(s: str) -> tuple[str, str]:
    """'転生したら剣でした 第2期' → ('転生したら剣でした', '2')。"""
    m = SEASON.search(s or "")
    if not m:
        return s or "", ""
    return s[:m.start()], next((g for g in m.groups() if g), "")


def _cached(path: pathlib.Path, max_age: dt.timedelta, fetch):
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        cached = None
    if cached and dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(cached["at"]) < max_age:
        return cached["data"]
    try:
        data = fetch()
    except Exception:
        if cached:
            return cached["data"]
        raise
    path.write_text(json.dumps({"at": dt.datetime.now(dt.timezone.utc).isoformat(), "data": data},
                               ensure_ascii=False), encoding="utf-8")
    return data


def _slim_names(raw: dict) -> dict:
    """bangumi-data → {规范化日文名: 中文名}；同名的以开播晚的为准。"""
    out = {}
    for it in sorted(raw.get("items") or [], key=lambda i: i.get("begin") or ""):
        zh = ((it.get("titleTranslate") or {}).get("zh-Hans") or [None])[0]
        if zh and it.get("type") in ("tv", "web", "ova", None):
            out[_norm(it.get("title"))] = zh
    return out


def names() -> dict:
    """日文名 → 中文名对照表，每周拉一次。拉不到就没有中文名，不影响放送表。"""
    try:
        return _cached(NAMES, dt.timedelta(days=7), lambda: _slim_names(_get(BANGUMI_DATA)))
    except Exception:
        return {}


def zh_name(native: str, table: dict) -> str | None:
    n = _norm(native)
    if not n:
        return None
    if n in table:
        return table[n]
    base, season = _base(native)
    zh = table.get(_norm(base))
    if zh:
        return f"{zh} 第{season}季" if season and season != "1" else zh
    return None


def _fetch_schedule() -> list:
    now = int(time.time())
    rows, page = [], 1
    while page <= 10:
        d = _post(ANILIST, {"query": QUERY, "variables": {"a": now - 2 * 86400, "b": now + 7 * 86400, "p": page}})
        p = d["data"]["Page"]
        rows += p["airingSchedules"]
        if not p["pageInfo"]["hasNextPage"]:
            break
        page += 1
    return _slim(rows, names())


def _slim(rows: list, table: dict) -> list:
    out = []
    for s in rows:
        m = s.get("media") or {}
        if m.get("isAdult") or m.get("countryOfOrigin") != "JP":
            continue
        t = m.get("title") or {}
        out.append({"id": m.get("id"), "zh": zh_name(t.get("native"), table), "native": t.get("native") or "",
                    "romaji": t.get("romaji") or "", "ep": s.get("episode"), "ts": s.get("airingAt") or 0,
                    "heat": m.get("popularity") or 0})
    return out


def calendar(force: bool = False) -> list:
    """前 2 天到后 7 天的每一集 [{"id","zh","native","romaji","ep","ts","heat"}]。"""
    if force:
        CACHE.unlink(missing_ok=True)
    return _cached(CACHE, dt.timedelta(hours=6), _fetch_schedule)


def title(it: dict) -> str:
    return it.get("zh") or it.get("native") or it.get("romaji") or it.get("name") or f"#{it.get('id')}"


def heat(it: dict) -> int:
    return it.get("heat") or 0


def berlin_time(it: dict) -> dt.datetime:
    return dt.datetime.fromtimestamp(it.get("ts") or 0, BERLIN)


def today_berlin() -> dt.date:
    return dt.datetime.now(BERLIN).date()


def episodes_on(cal: list, day: dt.date) -> list:
    """德国日期 day 当天播出的集，同一部番只留一条（按播出时间排）。"""
    seen, out = set(), []
    for it in sorted(cal, key=lambda i: i.get("ts") or 0):
        if berlin_time(it).date() == day and it["id"] not in seen:
            seen.add(it["id"])
            out.append(it)
    return out


def all_seasons(cal: list) -> list:
    best = {}
    for it in cal:
        best.setdefault(it["id"], it)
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


def _names_of(it: dict) -> list:
    return [_norm(it.get(k)) for k in ("zh", "native", "romaji", "name") if it.get(k)]


def search(keyword: str) -> list:
    """在这一周的放送表里找（正在播的日本番都在里面），中文名、日文名、罗马音都行。"""
    k = _norm(keyword)
    if not k:
        return []
    return [it for it in all_seasons(calendar()) if any(k in n for n in _names_of(it))]


def follow(keyword: str) -> str:
    hits = search(keyword)
    if not hits:
        return (f"这一周的放送表里没找到「{keyword}」：可能这周没播，或者中文名对不上。"
                "换个叫法（中文名的一部分、日文名或罗马音）再试试。")
    exact = [h for h in hits if _norm(keyword) in _names_of(h)]
    pick = (exact or hits)[0]

    def add(cur):
        if any(f["id"] == pick["id"] for f in cur):
            return f"已经在追「{title(pick)}」了。"
        cur.append({"id": pick["id"], "name": title(pick), "native": pick.get("native", "")})
        return f"开始追「{title(pick)}」（anilist.co/anime/{pick['id']}）。"
    msg = _edit_follows(add)
    others = [title(h) for h in hits[1:4] if h is not pick]
    return msg + (f" 如果不是这部，还有：{'、'.join(others)}" if others else "")


def unfollow(keyword: str) -> str:
    k = _norm(keyword)

    def drop(cur):
        gone = [f for f in cur if k and any(k in n for n in _names_of(f))]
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
        nat = it.get("native") or ""
        jp = f"（{nat if len(nat) <= 20 else nat[:20] + '…'}）" if it.get("zh") and nat else ""
        ep = f" 第{it['ep']}话" if it.get("ep") else ""
        return f"- {title(it)}{jp}{ep}，德国 {berlin_time(it):%H:%M} 播出"
    out = [f"今天德国周{WEEK_CN[s['weekday'] - 1]}，有 {s['total_today']} 部日本番更新（AniList 放送表）。"]
    if s["mine"]:
        out += [f"主人在追的今天更新（{len(s['mine'])} 部）："] + [line(it) for it in s["mine"]]
    else:
        out.append(f"主人在追的 {s['follow_count']} 部今天都没有更新。" if s["follow_count"] else "主人还没有在追的番（可以用 anime_follow 加）。")
    if s["hot"]:
        out += ["今天其他热门："] + [line(it) for it in s["hot"]]
    return "\n".join(out)
