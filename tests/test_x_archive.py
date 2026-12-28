from datetime import date, datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

import pytest

from museum.x_archive import LIVE_REGIONS, calendar_url, parse_calendar, parse_live


def _calendar_page(day=date(2026, 12, 22), region="UK", wrong_since=False):
    """构造包含 50 条 X 榜和独立 Google 榜的测试页面。"""
    zone = ZoneInfo("Europe/London" if region == "UK" else "America/New_York")
    next_day = date.fromordinal(day.toordinal() + 1)
    since = f"since:{day.isoformat()}_00:00:00_{datetime.combine(day, datetime.min.time(), zone).tzname()}"
    until = f"until:{next_day.isoformat()}_00:00:00_{datetime.combine(next_day, datetime.min.time(), zone).tzname()}"
    if wrong_since:
        since = "since:2026-12-21_00:00:00_GMT"
    rows = []
    for rank in range(1, 51):
        title = f"Trend {rank} &amp; topic"
        href = quote(f"https://twitter.com/search?q=Trend{rank}%20{since}%20{until}", safe=":/?=&%")
        rows.append(f'<div class="readmoretable_line"><div>{rank}.&nbsp;</div><div><a href="{href}">{title}</a></div></div>')
    stamp = f"{day.strftime('%B')} {day.day}, {day.year}"
    return f"""<html><head><title>Trending Topics for {stamp} | Trend Calendar {region}</title></head>
    <body><h1>Trending Topics for {stamp}</h1>
    <h2>X (Twitter) Trends for {stamp}</h2>
    <p id="message">X (Twitter) trending keywords in the {region} for {stamp}.</p>
    <div id="twitter">{''.join(rows)}</div>
    <h2>Google Trending Searches for {stamp}</h2><p id="message">Google trending searches in the {region} for {stamp}.</p>
    <div id="google"><a href="https://www.google.com/search?q=wrong">Wrong Google row</a></div></body></html>"""


def _live_page(country="United States", timestamp="1798419859.385", rank_count=50):
    """构造带两个日期样本的 Trends24 测试页面。"""
    rows = "".join(f"<li><a href=\"https://twitter.com/search?q=Trend{i}\" class=trend-link>Trend {i}</a></li>" for i in range(1, rank_count + 1))
    prior = "".join(f"<li><a class=trend-link>Prior {i}</a></li>" for i in range(1, 51))
    return f"<h1>{country} X (Twitter) Trends for last 24 hours</h1><div class=list-container><h3 class=title data-timestamp={timestamp}>Mon Dec 28 2026</h3><ol class=trend-card__list>{rows}</ol><h3 class=title data-timestamp=1798333459.385>Sun Dec 27 2026</h3><ol class=trend-card__list>{prior}</ol></div>"


def test_calendar_url_maps_board_and_date():
    """验证归档地址严格按地区和日期生成。"""
    assert calendar_url("x/gb", date(2026, 12, 22)) == "https://uk.trend-calendar.com/trend/2026-12-22.html"
    assert calendar_url("x/us", date(2026, 12, 22)) == "https://us.trend-calendar.com/trend/2026-12-22.html"
    with pytest.raises(ValueError, match="board"):
        calendar_url("x/ca", date(2026, 12, 22))


def test_calendar_parser_keeps_exactly_50_x_rows_and_excludes_google():
    """验证榜单行来自 X 容器且保留原题名实体。"""
    rows = parse_calendar(_calendar_page(), "x/gb", date(2026, 12, 22))
    assert len(rows) == 50
    assert rows[0] == [1, "Trend 1 & topic", None]
    assert rows[-1][0] == 50
    assert all("Wrong Google row" not in row[1] for row in rows)


def test_calendar_parser_rejects_wrong_date_region_and_link_window():
    """验证错日期、错地区和链接时间窗不通过。"""
    with pytest.raises(ValueError, match="date"):
        parse_calendar(_calendar_page(day=date(2026, 12, 23)), "x/gb", date(2026, 12, 22))
    with pytest.raises(ValueError, match="region"):
        parse_calendar(_calendar_page(region="US"), "x/gb", date(2026, 12, 22))
    with pytest.raises(ValueError, match="since/until"):
        parse_calendar(_calendar_page(wrong_since=True), "x/gb", date(2026, 12, 22))


def test_calendar_parser_uses_country_local_timezone_seasonally():
    """验证美国冬夏时间和英国夏令时间均按当地时区校验。"""
    assert len(parse_calendar(_calendar_page(date(2026, 7, 15), "US"), "x/us", date(2026, 7, 15))) == 50
    assert len(parse_calendar(_calendar_page(date(2026, 7, 15), "UK"), "x/gb", date(2026, 7, 15))) == 50


def test_live_parser_returns_last_complete_utc_sample_and_english_compat_shape():
    """验证实时榜保留 UTC 样本时间并返回旧解析器兼容的行结构。"""
    body = _live_page()
    sample, rows = parse_live(body, "x/us", date(2026, 12, 28))
    assert sample == "2026-12-28T01:04:19.385000+00:00"
    assert len(rows) == 50
    assert rows[0] == [1, "Trend 1", None]
    assert len(LIVE_REGIONS) == 4
    with pytest.raises(ValueError, match="region"):
        parse_live(body, "x/gb", date(2026, 12, 28))


def test_live_parser_rejects_incomplete_sample():
    """榜单条数不足时拒绝作为完整样本。"""
    with pytest.raises(ValueError, match="no snapshot"):
        parse_live(_live_page(rank_count=49), "x/us", date(2026, 12, 28))
