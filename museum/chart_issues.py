"""可复算的 Meme Charts 刊期。只在编辑制刊时匹配题名，网页只读经过复核的结果。"""
from __future__ import annotations

import calendar
import csv
import json
import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from functools import lru_cache
from io import StringIO
from pathlib import Path

from . import english, social
from .x_archive import CALENDAR_REGIONS, calendar_url

ROOT = Path(__file__).with_name("data") / "charts"
BOARDS = {**social.BOARDS, **english.BOARDS}
PLATFORMS = {"douyin": "Douyin", "xiaohongshu": "RedNote", "bilibili": "Bilibili",
             "weibo": "Weibo", "kuaishou": "Kuaishou", "zhihu": "Zhihu", "x": "X",
             "threads": "Threads", "tiktok": "TikTok"}
ARCHIVES = {"douyin": "SnailDev/douyin-hot-hub", "weibo": "justjavac/weibo-trending-hot-search",
            "zhihu": "justjavac/zhihu-trending-top-search"}
AD = re.compile(r"#(?:ad|sponsored|\w*partner)\b|\b(?:paid partnership|sponsored by|partnered with)\b|#广告|商业推广|付费合作", re.I)
# 单独出现时常指国名、真人姓名或普通名词。保留完整作品语境的匹配。
CONTEXT = {
    "rica": r"rat queen|ratqueen|routine",
    "rowan": r"owlelight",
    "cyclops": r"marvel|x.?men|scott summers",
    "rogue": r"marvel|x.?men|anna marie",
    "gambit": r"marvel|x.?men|remy lebeau",
    "dandy": r"dandy.s world|dandysworld",
    "hikaru": r"yoshiki|summer hikaru died",
    "yuri": r"ddlc|doki doki|literature club",
}


def interval(kind, end):
    """周刊取含截止日的七天，月刊取当月一日至截止日。"""
    if kind not in ("weekly", "monthly") or date.fromisoformat(end).isoformat() != end:
        raise ValueError("period")
    day = date.fromisoformat(end)
    start = day - timedelta(days=6) if kind == "weekly" else day.replace(day=1)
    return start.isoformat(), end


def provisional(issue):
    """以真实月末判断是否为月内快照，日期跨闰年也不改历史标题。"""
    d = date.fromisoformat(issue["end"])
    return issue["kind"] == "monthly" and d.day != calendar.monthrange(d.year, d.month)[1]


def source(key, provider):
    """仅由受支持的榜名、日期、来源标识生成引用地址。"""
    board, stamp = key.rsplit("/", 1)
    day = date.fromisoformat(stamp)
    if board not in BOARDS or stamp != day.isoformat():
        raise ValueError("board/date")
    if provider == "Trend Calendar" and board in CALENDAR_REGIONS:
        return calendar_url(board, day)
    if provider == "GitHub" and board in ARCHIVES:
        return f"https://github.com/{ARCHIVES[board]}/blob/master/archives/{stamp}.md"
    if provider == "DataX" and board in social.BOARDS:
        return social.ROOT + key + "/"
    if provider == "OKData" and board in english.BOARDS:
        return english.ROOT + key + "/"
    raise ValueError("source")


def build(entries, daily, kind, end):
    """冻结题名命中与出处。排除小时样本、广告、错误日期、非连续列表和歧义短名。"""
    start, end = interval(kind, end)
    entries = list(entries)
    by_id = {e.slug: e for e in entries}
    cn, en = social.aliases(entries), english.index_names(entries)
    pages, hits, rejected = {}, [], Counter()
    paid = {u for p in daily.values() for u in p.get("paid_videos", ())}
    for key, page in sorted(daily.items()):
        board, day = page["board"], page["day"]
        if board not in BOARDS or not start <= day <= end or not page.get("rows") or page.get("sample"):
            continue
        provider = page.get("provider") or ("DataX" if board in social.BOARDS else "OKData")
        source(key, provider)
        rows = page["rows"]
        if (key != f"{board}/{day}" or not re.fullmatch(r"[0-9a-f]{64}", page.get("sha", ""))
                or [r[0] for r in rows] != list(range(1, len(rows) + 1))):
            raise ValueError("invalid page " + key)
        pages[key] = [provider, len(rows), page["sha"]]
        for pos, title, _ in rows:
            slugs = social.matches(title, cn) if board in social.BOARDS else english.identify(title, en)
            if not slugs:
                continue
            if (page.get("videos", {}).get(str(pos)) in paid or AD.search(title)
                    or pos in page.get("masked", ())):
                rejected["promotion_or_masked"] += 1
                continue
            for slug in slugs:
                if (board in social.BOARDS and by_id[slug].names.get("zh") == "平头哥"
                        and re.search(r"估值|芯片|阿里|港股|上市|半导体|训练模型|集团", title)):
                    rejected["ambiguous"] += 1
                    continue
                hint = CONTEXT.get(by_id[slug].names.get("en", "").lower())
                if board in english.BOARDS and hint and not re.search(hint, title, re.I):
                    rejected["ambiguous"] += 1
                    continue
                hits.append([slug, key, pos, title])
    result = dict(version=1, kind=kind, start=start, end=end, tracked=len(by_id), boards=list(BOARDS),
                  pages=pages, hits=sorted(hits), rejected=dict(rejected))
    validate(result)
    return result


def validate(issue):
    """刊期、榜单、行号和证据必须一致。拒绝无命中的空榜或不可信的外链。"""
    start, end = interval(issue["kind"], issue["end"])
    if (issue["version"] != 1 or start != issue["start"] or not issue["hits"]
            or not set(issue["boards"]) <= BOARDS.keys()
            or len(set(issue["boards"])) != len(issue["boards"])):
        raise ValueError("issue")
    for key, (provider, total, sha) in issue["pages"].items():
        source(key, provider)
        board, stamp = key.rsplit("/", 1)
        if (board not in issue["boards"] or not start <= stamp <= end
                or not 0 < total <= 10000 or not re.fullmatch(r"[0-9a-f]{64}", sha)):
            raise ValueError("source list")
    seen = set()
    for slug, key, n, title in issue["hits"]:
        if (not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,159}", slug) or not title or len(title) > 250
                or not 1 <= n <= issue["pages"][key][1] or (slug, key, n) in seen):
            raise ValueError("observation")
        seen.add((slug, key, n))


def score(issue):
    """同角色同平台同日计一次。榜单不同地区及频道合并，等分同名次。"""
    groups = defaultdict(lambda: defaultdict(list))
    for slug, key, pos, title in issue["hits"]:
        provider, total, _ = issue["pages"][key]
        board, day = key.rsplit("/", 1)
        slot = day, board.split("/")[0]
        groups[slug][slot].append(dict(day=day, board=board, pos=pos, total=total, provider=provider,
                                        title=title, url=source(key, provider)))
    rows = []
    for slug, group in groups.items():
        events = [dict(day=d, platform=b, evidence=group[d, b]) for d, b in sorted(group, reverse=True)]
        rows.append(dict(slug=slug, count=len(events), events=events))
    rows.sort(key=lambda r: (-r["count"], r["slug"]))
    for i, row in enumerate(rows):
        row["rank"] = rows[i-1]["rank"] if i and rows[i-1]["count"] == row["count"] else i + 1
    return rows


def coverage(issue):
    """沿用本期固定的榜单集合。缺榜没有观测，不能填成零热度。"""
    days = (date.fromisoformat(issue["end"]) - date.fromisoformat(issue["start"])).days + 1
    counts = Counter(key.rsplit("/", 1)[0] for key in issue["pages"])
    return dict(days=days, expected=days * len(issue["boards"]), observed=len(issue["pages"]),
                platforms=len({b.split("/")[0] for b in counts}),
                titles=sum(n for _, n, _ in issue["pages"].values()),
                boards={b: counts[b] for b in issue["boards"]})


@lru_cache(maxsize=1)
def catalogue():
    """一次只读入随版本发布的数据，不接收 URL 拼出的文件名。"""
    result = {}
    for path in sorted(ROOT.glob("*.json"), reverse=True):
        item = json.loads(path.read_text(encoding="utf-8"))
        validate(item)
        if path.stem != f"{item['kind']}-{item['end']}":
            raise ValueError("filename")
        result[item["kind"], item["end"]] = item
    return result


def visible(slugs):
    """已引用的角色有撤展时暂停整期输出，分享图、明细、排名和索引同步撤下。"""
    return {key: item for key, item in catalogue().items() if all(hit[0] in slugs for hit in item["hits"])}


def spreadsheet_cell(value):
    """公开字符串按文本导出，防止表格软件把用户内容当成公式。"""
    if isinstance(value, str) and value.lstrip(" \ufeff\t\r\n").startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
        return "'" + value
    return value


def csv_text(issue, names, url, *, manifest=False):
    """下载两张独立明细表。证据逐行列出，计数列只在同一平台日首次出现时为一。"""
    stream = StringIO(newline="")
    writer = csv.writer(stream)
    if manifest:
        writer.writerow(["board", "local_day", "provider", "rows", "url", "source_sha256", "issue"])
        for key, (provider, n, sha) in sorted(issue["pages"].items()):
            writer.writerow([*key.rsplit("/", 1), provider, n, source(key, provider), sha, url])
    else:
        writer.writerow(["rank", "slug", "name", "platform_days", "local_day", "platform",
                         "counted", "board", "source_row", "title", "url", "issue"])
        for row in score(issue):
            for event in row["events"]:
                for n, ev in enumerate(event["evidence"]):
                    writer.writerow([row["rank"], row["slug"], spreadsheet_cell(names[row["slug"]]),
                                     row["count"], ev["day"], event["platform"], int(n == 0), ev["board"],
                                     ev["pos"], spreadsheet_cell(ev["title"]), ev["url"], url])
    return "\ufeff" + stream.getvalue()
