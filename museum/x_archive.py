"""读取 Trend Calendar 的 X 日榜和 Trends24 实时榜。"""

from __future__ import annotations

from datetime import date, datetime, timezone
from html import unescape
import re
from urllib.parse import unquote, urlsplit
from zoneinfo import ZoneInfo


CALENDAR_REGIONS = {
    "x/gb": ("uk", "UK"),
    "x/us": ("us", "US"),
}
LIVE_REGIONS = {
    "x/us": "https://trends24.in/united-states/",
    "x/gb": "https://trends24.in/united-kingdom/",
    "x/ca": "https://trends24.in/canada/",
    "x/au": "https://trends24.in/australia/",
}


def calendar_url(board: str, day: date) -> str:
    """生成指定地区和日期的 Trend Calendar 公开日榜地址。"""
    if board not in CALENDAR_REGIONS:
        raise ValueError("board")
    if not isinstance(day, date) or isinstance(day, datetime):
        raise ValueError("day")
    host, _ = CALENDAR_REGIONS[board]
    return f"https://{host}.trend-calendar.com/trend/{day.isoformat()}.html"


def _page_text(body: str) -> str:
    """把 HTML 片段转换为用于校验的规范可见文本。"""
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]*>", " ", body))).strip()


def _calendar_section(body: str) -> str:
    """只截取 X 榜容器，避免把后续 Google 搜索榜混入解析。"""
    start = re.search(r'<div\s+id=["\']twitter["\']\s*>', body, re.I)
    end = re.search(r'<div\s+id=["\']google["\']\s*>', body, re.I)
    if not start or not end or end.start() <= start.end():
        raise ValueError("x section")
    return body[start.end():end.start()]


def _calendar_rows(section: str, expected_since: str, expected_until: str) -> list[list[int | str | None]]:
    """解析 X 搜索链接，并校验每条记录的当地日期边界。"""
    row_pattern = re.compile(
        r'<div\s+class=["\']readmoretable_line["\'][^>]*>\s*'
        r'<div[^>]*>\s*(\d+)\.\s*(?:&nbsp;|\s)*</div>\s*'
        r'<div[^>]*>\s*<a\s+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
        re.I | re.S,
    )
    rows: list[list[int | str | None]] = []
    titles: set[str] = set()
    for raw_rank, href, raw_title in row_pattern.findall(section):
        query = unquote(href)
        parsed = urlsplit(href)
        if parsed.scheme != "https" or parsed.netloc.lower() not in {"twitter.com", "www.twitter.com", "x.com", "www.x.com"}:
            raise ValueError("x link")
        if expected_since not in query or expected_until not in query:
            raise ValueError("since/until")
        title = unescape(re.sub(r"<[^>]*>", "", raw_title)).strip()
        rank = int(raw_rank)
        if rank != len(rows) + 1 or not title or title in titles:
            raise ValueError("rows")
        rows.append([rank, title, None])
        titles.add(title)
    if len(rows) != 50 or [row[0] for row in rows] != list(range(1, 51)):
        raise ValueError("rows")
    return rows


def parse_calendar(body: str, board: str, day: date) -> list[list[int | str | None]]:
    """验证 Trend Calendar 日期、地区与 X 独立榜后返回连续 50 条。"""
    if board not in CALENDAR_REGIONS:
        raise ValueError("board")
    if not isinstance(day, date) or isinstance(day, datetime):
        raise ValueError("day")
    _, country = CALENDAR_REGIONS[board]
    stamp = f"{day.strftime('%B')} {day.day}, {day.year}"
    text = _page_text(body)
    title_match = re.search(r"<title[^>]*>(.*?)</title>", body, re.I | re.S)
    h1_match = re.search(r"<h1\b[^>]*>(.*?)</h1>", body, re.I | re.S)
    h2_match = re.search(r"<h2\b[^>]*>(.*?)</h2>", body, re.I | re.S)
    message_match = re.search(r'<p\s+id=["\']message["\'][^>]*>(.*?)</p>', body, re.I | re.S)
    title = _page_text(title_match.group(1)) if title_match else ""
    h1 = _page_text(h1_match.group(1)) if h1_match else ""
    h2 = _page_text(h2_match.group(1)) if h2_match else ""
    message = _page_text(message_match.group(1)) if message_match else ""
    if stamp not in title or stamp not in h1 or stamp not in h2 or stamp not in message:
        raise ValueError("date")
    if not title.endswith(f"Trend Calendar {country}") or f"X (Twitter) trending keywords in the {country} for" not in message:
        raise ValueError("region")
    if not h2.startswith("X (Twitter) Trends for"):
        raise ValueError("x section")
    if "Google Trending Searches for" not in text:
        raise ValueError("google boundary")
    section = _calendar_section(body)
    zone = ZoneInfo("Europe/London" if country == "UK" else "America/New_York")
    next_day = date.fromordinal(day.toordinal() + 1)
    expected_since = f"since:{day.isoformat()}_00:00:00_{datetime.combine(day, datetime.min.time(), zone).tzname()}"
    expected_until = f"until:{next_day.isoformat()}_00:00:00_{datetime.combine(next_day, datetime.min.time(), zone).tzname()}"
    return _calendar_rows(section, expected_since, expected_until)


def parse_live(body: str, board: str, day: date) -> tuple[str, list[list[int | str | None]]]:
    """读取 Trends24 指定 UTC 日期的最后一张完整 50 条地区榜。"""
    if board not in LIVE_REGIONS:
        raise ValueError("board")
    if not isinstance(day, date) or isinstance(day, datetime):
        raise ValueError("day")
    country = {
        "x/us": "United States",
        "x/gb": "United Kingdom",
        "x/ca": "Canada",
        "x/au": "Australia",
    }[board]
    headings = re.findall(r"<h1\b[^>]*>(.*?)</h1>", body, re.I | re.S)
    visible_headings = [_page_text(value) for value in headings]
    if not any(re.search(rf"\b{re.escape(country)}\s+X\s*\(Twitter\)\s+Trends for last 24 hours\b", value, re.I) for value in visible_headings):
        raise ValueError("region")

    pattern = re.compile(
        r'data-timestamp=["\']?([0-9]+(?:\.[0-9]+)?)["\']?[^>]*>.*?'
        r'<ol\s+class=["\']?trend-card__list["\']?[^>]*>(.*?)</ol>', re.I | re.S
    )
    candidates = []
    for raw_timestamp, block in pattern.findall(body):
        moment = datetime.fromtimestamp(float(raw_timestamp), timezone.utc)
        if moment.date() != day:
            continue
        names = [unescape(name).strip() for name in re.findall(r'class=["\']?trend-link["\']?>([^<]+)</a>', block, re.I)]
        if len(names) == 50 and len(set(names)) == 50:
            candidates.append((moment, names))
    if not candidates:
        raise ValueError("no snapshot")
    moment, names = max(candidates, key=lambda value: value[0])
    return moment.isoformat(), [[rank, title, None] for rank, title in enumerate(names, 1)]
