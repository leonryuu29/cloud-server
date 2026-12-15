"""网易云听歌周报：只读 music_snapshot.py 攒的两个 csv，代码把数全算好，AI 只负责点评。

data/week_record.csv      每天一份「最近一周听歌排行」快照（date, rank, song_id, name, artists, album, plays）
data/daily_recommend.csv  每天的每日推荐（date, idx, song_id, name, artists, album, reason）

不用 pandas：csv + Counter 足够，2G 小机器省内存（R6：能用代码算的不让 AI 算）。
"""
import collections
import csv
import datetime as dt
import pathlib
import re

DATA = pathlib.Path("/root/dafeiyu-mcp/data")


def lang(name: str, artists: str, album: str = "") -> str:
    t = name + artists + album
    if re.search(r"[぀-ヿ]", t):
        return "日语"
    if re.search(r"[가-힯]", t):
        return "韩语"
    if re.search(r"[一-鿿]", t):
        return "中文"
    return "英文/纯音乐"


def _read(path: pathlib.Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _snapshots(rows: list[dict]) -> dict[str, dict[str, dict]]:
    """{日期: {song_id: 行}}"""
    out: dict[str, dict[str, dict]] = collections.defaultdict(dict)
    for r in rows:
        out[r["date"]][r["song_id"]] = r
    return out


def _plays(r: dict) -> int:
    try:
        return int(float(r.get("plays") or 0))
    except ValueError:
        return 0


def _nearest_on_or_before(dates: list[str], target: str) -> str | None:
    older = [d for d in dates if d <= target]
    return older[-1] if older else None


def weekly(data: pathlib.Path | None = None, end: str | None = None) -> dict:
    data = data or DATA
    snaps = _snapshots(_read(data / "week_record.csv"))
    dates = sorted(snaps)
    if not dates:
        raise RuntimeError("还没有听歌快照（music_snapshot.py 每天德国 23:10 存一份）")
    end = _nearest_on_or_before(dates, end) if end else dates[-1]
    if end is None:
        raise RuntimeError("这一天之前没有快照")
    prev = _nearest_on_or_before(dates, (dt.date.fromisoformat(end) - dt.timedelta(days=7)).isoformat())
    cur, last = snaps[end], snaps.get(prev, {}) if prev else {}

    songs = sorted(cur.values(), key=_plays, reverse=True)
    artists = collections.Counter()
    for r in songs:
        for a in r["artists"].split(" / "):
            if a:
                artists[a] += _plays(r)
    langs = collections.Counter()
    for r in songs:
        langs[lang(r["name"], r["artists"], r.get("album", ""))] += _plays(r)
    total = sum(_plays(r) for r in songs)
    new = [r for r in songs if r["song_id"] not in last] if last else []
    dropped = sorted((r for sid, r in last.items() if sid not in cur), key=_plays, reverse=True)

    # 每日推荐命中率：过去 7 天推荐的歌，推荐当天及以后的快照里出现过 = 主人真的听了
    rec = _read(data / "daily_recommend.csv")
    start = (dt.date.fromisoformat(end) - dt.timedelta(days=6)).isoformat()
    window = [r for r in rec if start <= r["date"] <= end]
    heard_after = collections.defaultdict(set)          # song_id -> 出现过的快照日期
    for d in dates:
        for sid in snaps[d]:
            heard_after[sid].add(d)
    def hit(r):
        seen = heard_after.get(r["song_id"], set())
        before = _nearest_on_or_before(dates, (dt.date.fromisoformat(r["date"]) - dt.timedelta(days=1)).isoformat())
        return any(d >= r["date"] for d in seen) and before not in seen   # 推荐前就在听的不算
    hits = [r for r in window if hit(r)]

    return {
        "end": end, "prev": prev, "days_of_data": len(dates),
        "total_plays": total, "prev_total_plays": sum(_plays(r) for r in last.values()) if last else None,
        "song_count": len(songs),
        "top_songs": [(r["name"], r["artists"], _plays(r)) for r in songs[:10]],
        "top_artists": artists.most_common(8),
        "lang": {k: round(v * 100 / max(1, total)) for k, v in langs.most_common()},
        "new": [(r["name"], r["artists"], _plays(r)) for r in new[:8]],
        "new_count": len(new),
        "dropped": [(r["name"], r["artists"]) for r in dropped[:5]],
        "rec_total": len(window), "rec_hits": [(r["name"], r["artists"]) for r in hits],
    }


def hit_rate(w: dict) -> int | None:
    return round(len(w["rec_hits"]) * 100 / w["rec_total"]) if w["rec_total"] else None


def format_weekly(w: dict) -> str:
    def trend():
        if w["prev_total_plays"] is None:
            return "（没有上周数据可比）"
        diff = w["total_plays"] - w["prev_total_plays"]
        return f"（上周 {w['prev_total_plays']}，{'多' if diff >= 0 else '少'} {abs(diff)}）"
    hr = hit_rate(w)
    lines = [
        f"听歌周报（截至 {w['end']}，已攒 {w['days_of_data']} 天快照）",
        f"本周播放 {w['total_plays']} 次{trend()}，听了 {w['song_count']} 首",
        "本周最常听: " + "; ".join(f"{n} - {a}（{p}次）" for n, a, p in w["top_songs"][:8]),
        "本周最常听的歌手: " + ", ".join(f"{a}({p}次)" for a, p in w["top_artists"]),
        f"语种（按播放次数 %）: {w['lang']}",
    ]
    if w["prev"]:
        lines.append(f"新上榜 {w['new_count']} 首: " + ("; ".join(f"{n} - {a}" for n, a, _ in w["new"]) or "无"))
        lines.append("掉出榜单: " + ("; ".join(f"{n} - {a}" for n, a in w["dropped"]) or "无"))
    if hr is not None:
        lines.append(f"每日推荐命中率: 过去 7 天推荐 {w['rec_total']} 首，主人后来真的听了 {len(w['rec_hits'])} 首（{hr}%）"
                     + ("：" + "; ".join(f"{n} - {a}" for n, a in w["rec_hits"][:6]) if w["rec_hits"] else ""))
    return "\n".join(lines)
