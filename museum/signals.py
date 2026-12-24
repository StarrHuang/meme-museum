"""采集并呈现可复查的馆藏外部流行信号。"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
import json
import re
import time as sleep_clock
from urllib.parse import urlencode
import xml.etree.ElementTree as ET
from urllib.parse import quote

import click
import requests
from flask import current_app
from flask.cli import with_appcontext
from sqlalchemy import UniqueConstraint

from .models import Entry, db, now

GOOGLE_NEWS_BASE = "https://news.google.com/rss/search"
HN_SEARCH_BASE = "https://hn.algolia.com/api/v1/search_by_date"
SIGNAL_LOCALES = (
    ("en-US", "US", "en"),
    ("zh-TW", "TW", "zh-TW"),
    ("ja-JP", "JP", "ja"),
    ("es-ES", "ES", "es"),
)
SOURCE_FAMILIES = ("google-news", "hacker-news", "wikimedia-en")
WIKIMEDIA_API_ROOT = "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article"
WIKIMEDIA_PROJECT = "en.wikipedia"
MAX_RSS_BYTES = 2_000_000
HN_HITS_PER_PAGE = 1000
HN_MAX_PAGES = 10
MAX_SIGNAL_HTTP_CALLS_PER_UTC_WEEK = 250
USER_AGENT = "MemeMuseum/1.0 (https://trends-world.com/memes/; public trend signal sampling)"
_google_next_request = 0.0
_google_paused = False
_wikimedia_next_request = 0.0


class RadarSignalSnapshot(db.Model):
    """保存一次采集中的单条目、单平台与单语言版观测。"""

    __tablename__ = "radar_signal_snapshots"
    __table_args__ = (UniqueConstraint("capture_id", "slug", "source_family", "scope",
                                      name="uq_radar_signal_capture"),)

    id = db.Column(db.Integer, primary_key=True)
    capture_id = db.Column(db.String(40), nullable=False, index=True)
    slug = db.Column(db.String(160), db.ForeignKey("entry.slug"), nullable=False, index=True)
    source_family = db.Column(db.String(32), nullable=False, index=True)
    scope = db.Column(db.String(32), nullable=False, default="global")
    week_start = db.Column(db.Date, nullable=False, index=True)
    schedule_week = db.Column(db.Date, nullable=False, index=True)
    window_start = db.Column(db.DateTime(timezone=True), nullable=False)
    window_end = db.Column(db.DateTime(timezone=True), nullable=False)
    captured_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now, index=True)
    state = db.Column(db.String(24), nullable=False)
    metric_value = db.Column(db.Integer)
    metric_label = db.Column(db.String(120), nullable=False)
    source_url = db.Column(db.Text, nullable=False)
    query_aliases = db.Column(db.JSON, nullable=False, default=list)
    detail = db.Column(db.JSON, nullable=False, default=dict)


class _TextOnly(HTMLParser):
    """从公开 RSS 摘要中去掉标签，供本地精确别名核验。"""

    def __init__(self):
        """初始化文本收集器。"""
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        """收集标签外的文本片段。"""
        self.parts.append(data)


def _strip_html(value):
    """把 RSS 摘要转换为纯文本。"""
    parser = _TextOnly()
    parser.feed(value or "")
    return unescape(" ".join(parser.parts))


def _clean_aliases(values):
    """去重并过滤过短或可能造成大量误匹配的别名。"""
    if isinstance(values, str):
        values = [values]
    cleaned, seen = [], set()
    pending = list(values or [])
    flattened = []
    while pending:
        value = pending.pop(0)
        if isinstance(value, (list, tuple, set)):
            pending[0:0] = list(value)
        else:
            flattened.append(value)
    for value in flattened:
        if not isinstance(value, str):
            continue
        candidate = re.sub(r"\s+", " ", value).strip().strip('"')
        if len(candidate) < (2 if re.search("[一-龥]",candidate) else 4) or candidate.casefold() in seen:
            continue
        seen.add(candidate.casefold())
        cleaned.append(candidate[:100])
    return cleaned[:6]


def _entry_aliases(entry):
    """读取馆藏语言名、文章标题和人工核准别名。"""
    details = entry.details if isinstance(entry.details, dict) else {}
    manual = details.get("signal_aliases") if isinstance(details.get("signal_aliases"), dict) else {}
    names = entry.names if isinstance(entry.names, dict) else {}
    titles = details.get("article_titles") if isinstance(details.get("article_titles"), dict) else {}

    by_locale = {}
    for locale, _country, feed_lang in SIGNAL_LOCALES:
        base = feed_lang.split("-")[0]
        candidates = []
        for key in (locale, base, "en"):
            candidates.extend((manual.get(key), titles.get(key), names.get(key)))
        candidates.extend((manual.get("default"), titles.get("en"), names.get("en")))
        # 常见的“官方名 / 另一个常用名”写法拆分，避免把斜杠当成待匹配文本。
        display = names.get(base) or names.get("en")
        if isinstance(display, str):
            candidates.extend(part.strip() for part in display.split("/") if part.strip())
        aliases = _clean_aliases(candidates)
        if aliases:
            by_locale[locale] = aliases

    hn_alias = manual.get("hn") or manual.get("en") or titles.get("en") or names.get("en")
    if isinstance(hn_alias, str) and "/" in hn_alias:
        hn_alias = hn_alias.split("/", 1)[0].strip()
    hn_aliases = _clean_aliases([hn_alias])
    if not hn_aliases:
        hn_aliases = by_locale.get("en-US", [])[:1]
    exclusions = _clean_aliases(details.get("signal_exclusions", []))
    return by_locale, hn_aliases[:1], exclusions


def _contains_alias(text, aliases):
    """核验源返回标题或摘要是否真的出现目标别名。"""
    normalized = re.sub(r"\s+", " ", text or "").casefold()
    for alias in aliases:
        needle = re.sub(r"\s+", " ", alias).casefold()
        if re.fullmatch(r"[a-z0-9][a-z0-9 ._'-]*", needle):
            if re.search(r"(?<![\w])" + re.escape(needle) + r"(?![\w])", normalized):
                return True
        elif needle in normalized:
            return True
    return False


def _excluded(text, exclusions):
    """若命中人工列明的歧义排除词，则不计入观测。"""
    normalized = re.sub(r"\s+", " ", text or "").casefold()
    return any(item.casefold() in normalized for item in exclusions)


def _google_news_query(aliases, start, end):
    """构造带安全时间围栏的 Google News RSS 检索式。"""
    terms = " OR ".join(f'"{alias.replace(chr(34), "")}"' for alias in aliases)
    # RSS 的日期运算只用于缩小返回集；实际纳入仍按 pubDate 精确筛选。
    q_start = (start.date() - timedelta(days=1)).isoformat()
    q_end = (end.date() + timedelta(days=1)).isoformat()
    return f"{terms} after:{q_start} before:{q_end}"


def _date_from_rss(value):
    """解析 RSS 发布时刻并统一转换为 UTC。"""
    parsed = parsedate_to_datetime(value or "")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def fetch_google_news(aliases, locale, country, feed_language, start, end, exclusions=()):
    """抓取并筛选某个 Google News RSS 语言版的精确时窗结果。"""
    global _google_next_request, _google_paused
    if _google_paused and sleep_clock.monotonic() < _google_paused:
        raise RuntimeError("google_news_rate_limited_for_capture")
    _google_paused = False
    delay = _google_next_request - sleep_clock.monotonic()
    if delay > 0:
        sleep_clock.sleep(delay)
    query = _google_news_query(aliases, start, end)
    params = {"q": query, "hl": locale, "gl": country, "ceid": f"{country}:{feed_language}"}
    url = f"{GOOGLE_NEWS_BASE}?{urlencode(params)}"
    response = requests.get(url, timeout=(4, 18), headers={"User-Agent": USER_AGENT})
    _google_next_request = sleep_clock.monotonic() + 2.0
    if response.status_code in (429, 503):
        retry = getattr(response, "headers", {}).get("Retry-After", "")
        try:
            delay = float(retry) if retry.isdigit() else parsedate_to_datetime(retry).timestamp()-sleep_clock.time()
        except (ValueError, TypeError, OverflowError):
            delay = 0
        _google_paused = sleep_clock.monotonic() + max(21600, delay)
    response.raise_for_status()
    if len(response.content) > MAX_RSS_BYTES:
        raise ValueError("rss_too_large")
    root = ET.fromstring(response.content)
    hits = {}
    returned = 0
    for item in root.findall("./channel/item"):
        returned += 1
        title = _strip_html(item.findtext("title", default=""))
        description = _strip_html(item.findtext("description", default=""))
        text = f"{title} {description}"
        try:
            published = _date_from_rss(item.findtext("pubDate", default=""))
        except (TypeError, ValueError, OverflowError):
            continue
        if not start <= published < end:
            continue
        if not _contains_alias(text, aliases) or _excluded(text, exclusions):
            continue
        link = item.findtext("link", default="").strip()
        guid = item.findtext("guid", default="").strip()
        key = link or guid or sha256(f"{published.isoformat()}\0{title}".encode()).hexdigest()
        hits[key] = {"title": title[:240], "published_at": published.isoformat(), "url": link or guid}
    return {"state": "observed" if hits else "empty", "metric_value": len(hits),
            "metric_label": "Google News RSS items returned in the exact window; not total web coverage",
            "source_url": url, "aliases": aliases, "detail": {"rss_items_returned": returned,
                "exact_window_items": len(hits), "cap_warning": returned >= 100,
                "items": list(hits.values())[:100]}}


def fetch_hacker_news(aliases, start, end, exclusions=(), *, max_pages=HN_MAX_PAGES):
    """用 HN Algolia 的创建时刻过滤计数论坛公开故事。"""
    if not aliases:
        return {"state": "no-alias", "metric_value": None, "metric_label": "HN Algolia exact-window stories",
                "source_url": HN_SEARCH_BASE, "aliases": [], "detail": {}}
    alias = aliases[0]
    params = {"query": f'"{alias}"', "tags": "story",
              "numericFilters": f"created_at_i>={int(start.timestamp())},created_at_i<{int(end.timestamp())}",
              "hitsPerPage": HN_HITS_PER_PAGE, "page": 0}
    all_hits, total_hits, source_url = {}, 0, ""
    page_count = 0
    max_pages = max(1, min(HN_MAX_PAGES, int(max_pages)))
    for page_no in range(max_pages):
        params["page"] = page_no
        url = f"{HN_SEARCH_BASE}?{urlencode(params)}"
        response = requests.get(url, timeout=(4, 18), headers={"User-Agent": USER_AGENT})
        response.raise_for_status()
        payload = response.json()
        source_url = url
        total_hits = int(payload.get("nbHits") or 0)
        page_hits = payload.get("hits") or []
        page_count += 1
        for hit in page_hits:
            try:
                created = datetime.fromtimestamp(int(hit.get("created_at_i")), tz=timezone.utc)
            except (TypeError, ValueError, OSError):
                continue
            text = f"{hit.get('title') or ''} {hit.get('story_text') or ''}"
            if not start <= created < end:
                continue
            if _contains_alias(text, aliases) and not _excluded(text, exclusions):
                all_hits[str(hit.get("objectID") or hit.get("url") or len(all_hits))] = {
                    "title": (hit.get("title") or "")[:240], "created_at": created.isoformat(),
                    "url": hit.get("url") or f"https://news.ycombinator.com/item?id={hit.get('objectID')}"}
        pages = int(payload.get("nbPages") or 0)
        if page_no + 1 >= pages:
            break
    truncated = total_hits > HN_HITS_PER_PAGE * max_pages
    value = None if truncated else len(all_hits)
    return {"state": "truncated" if truncated else ("observed" if value else "empty"),
            "metric_value": value, "metric_label": "HN Algolia exact-window story count",
            "source_url": source_url, "aliases": aliases,
            "detail": {"algolia_nb_hits": total_hits, "exact_window_items": len(all_hits),
                       "pages_fetched": page_count, "truncated": truncated,
                       "items": list(all_hits.values())[:100]}}


def fetch_wikimedia_en(title, start, end):
    """读取英语维基百科完全相同七个 UTC 日的用户页面浏览量。"""
    global _wikimedia_next_request
    from .trends import _api_url, _fetch_daily

    if not isinstance(title, str) or not title.strip():
        return {"state": "no-alias", "metric_value": None,
                "metric_label": "English Wikipedia all-access user pageviews over seven full UTC days",
                "source_url": WIKIMEDIA_API_ROOT, "aliases": [], "detail": {}}
    if (end - start) != timedelta(days=7) or start.time() != time.min or end.time() != time.min:
        raise ValueError("wikimedia_requires_seven_full_utc_days")
    delay = _wikimedia_next_request - sleep_clock.monotonic()
    if delay > 0:
        sleep_clock.sleep(delay)
    daily, source_url = _fetch_daily("en", title, start.date(), (end - timedelta(days=1)).date(), timeout=18)
    _wikimedia_next_request = sleep_clock.monotonic() + 1.0
    if daily is None:
        return {"state": "error", "metric_value": None,
                "metric_label": "English Wikipedia all-access user pageviews over seven full UTC days",
                "source_url": source_url, "aliases": [title], "detail": {"complete_daily_series": False}}
    value = sum(row["views"] for row in daily)
    return {"state": "observed" if value else "empty", "metric_value": value,
            "metric_label": "English Wikipedia all-access user pageviews over seven full UTC days",
            "source_url": source_url, "aliases": [title],
            "detail": {"complete_daily_series": True, "daily_views": daily}}


def _utc(value):
    """将输入时刻统一转换为带时区 UTC。"""
    if value is None:
        return datetime.now(timezone.utc)
    if isinstance(value, date) and not isinstance(value, datetime):
        value = datetime.combine(value, time.min, tzinfo=timezone.utc)
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def live_schedule_week(clock):
    """沿用原建档服务的周一 UTC 12 时切换点，给上周最后一天的日统计留出时间。"""
    from .weekly import last_week
    return last_week(_utc(clock)) + timedelta(days=7)


def _request_budget(session, schedule_week):
    """返回本 UTC 周外部流行信号的剩余免费请求数。"""
    from .radar import RadarCall

    start = datetime.combine(schedule_week, time.min, tzinfo=timezone.utc)
    used = session.query(db.func.coalesce(db.func.sum(RadarCall.units), 0)).filter(
        RadarCall.operation == "signal_capture", RadarCall.created_at >= start,
        RadarCall.cost_usd == 0.0).scalar() or 0
    return max(0, MAX_SIGNAL_HTTP_CALLS_PER_UTC_WEEK - int(used))


def _entry_request_count(entry):
    """估算某条档案完成三平台观测所需的最少请求数。"""
    details = entry.details if isinstance(entry.details, dict) else {}
    by_locale, hn_aliases, _exclusions = _entry_aliases(entry)
    count = sum(bool(by_locale.get(locale)) for locale, _country, _lang in SIGNAL_LOCALES)
    count += bool(hn_aliases)
    count += bool((details.get("article_titles") or {}).get("en"))
    return count


def _record_call(session, capture_id, family, slug, scope, result, units=1, captured_at=None):
    """将公开接口调用记入免费额度账本。"""
    from urllib.parse import urlsplit

    from .radar import RadarCall

    url = result.get("source_url", "")
    host = urlsplit(url).hostname or ""
    session.add(RadarCall(job_id=None, operation="signal_capture", provider=family,
        target_host=host[:255], units=max(1, int(units)), cost_usd=0.0,
        outcome=str(result.get("state") or "unknown")[:24],
        detail={"capture_id": capture_id, "slug": slug, "scope": scope},
        created_at=captured_at or now()))


def capture_external_signals(*, entries=None, as_of=None, force=False, max_entries=40,
                             commit=True, session=None):
    """采集最近七个完整 UTC 日的同窗信号，并追加保存不可变观测。"""
    from uuid import uuid4

    from .radar import _utc_week

    session = session or db.session
    clock = _utc(as_of)
    schedule_week = _utc_week(clock.date())
    window_end = datetime.combine(clock.date(), time.min, tzinfo=timezone.utc)
    window_start = window_end - timedelta(days=7)
    period_start = window_start.date()
    previous = {}
    if not force:
        if schedule_week > live_schedule_week(clock):
            return {"status": "waiting-for-weekly-data", "http_calls": 0, "observations": 0}
        existing = RadarSignalSnapshot.query.filter_by(schedule_week=schedule_week).order_by(
            RadarSignalSnapshot.captured_at.desc()).first()
        if existing:
            latest = RadarSignalSnapshot.query.filter_by(capture_id=existing.capture_id).all()
            attempts = session.query(RadarSignalSnapshot.capture_id).filter_by(schedule_week=schedule_week).distinct().count()
            # 每六小时只补失败项，按同一周的总预算封顶，遵守上游较长的重试时间。
            resume=max((float((r.detail or {}).get("resume_after",0)) for r in latest if r.state=="error"),default=0)
            if (clock.timestamp()<resume or attempts >= 24 or clock < _utc(existing.captured_at)+timedelta(hours=6)
                    or not any(r.state=="error" for r in latest)):
                return {"status":"already-captured-this-week","capture_id":existing.capture_id,
                        "captured_at":existing.captured_at.isoformat(),"http_calls":0,"observations":0}
            previous = {(r.slug,r.source_family,r.scope):r for r in latest}
            entries = Entry.query.filter(Entry.slug.in_({r.slug for r in latest}),
                     Entry.status.in_(("basic","published"))).order_by(Entry.slug).all()
            window_start,window_end,period_start = _utc(existing.window_start),_utc(existing.window_end),existing.week_start
    if entries is None:
        # 首次覆盖优先，已采集馆藏按最久未采集轮换，避免始终只看到新档案。
        last = db.session.query(RadarSignalSnapshot.slug,
            db.func.max(RadarSignalSnapshot.captured_at).label("last_seen")
        ).group_by(RadarSignalSnapshot.slug).subquery()
        candidates = Entry.query.outerjoin(last, Entry.slug == last.c.slug).filter(
            Entry.status.in_(("basic", "published"))).order_by(
            last.c.last_seen.asc().nulls_first(), Entry.created_at.desc(), Entry.slug.asc()
        ).limit(max(0, int(max_entries))).all()
    else:
        candidates = list(entries)[:max(0, int(max_entries))]
    if not candidates:
        return {"status": "no-tracked-entries", "capture_id": None, "http_calls": 0, "observations": 0}

    remaining = _request_budget(session, schedule_week)
    selected, skipped_for_budget = [], 0
    for entry in candidates:
        if previous:
            selected.append(entry)
            continue
        needed = _entry_request_count(entry)
        if needed <= remaining:
            selected.append(entry)
            remaining -= needed
        else:
            skipped_for_budget += 1
    if not selected or (previous and remaining<=0):
        return {"status": "weekly-free-request-budget-exhausted", "capture_id": None,
                "http_calls": 0, "observations": 0, "tracked_entries": len(candidates),
                "skipped_for_budget": len(candidates), "budget_remaining": _request_budget(session, schedule_week)}

    capture_id = uuid4().hex
    captured_at = clock
    output = []
    calls = 0
    def reuse(entry,family,scope):
        """恢复批次只补原窗口内的失败格，保留原采集时间与成功记录。"""
        orig=previous.get((entry.slug,family,scope))
        if not orig or (orig.state=="error" and calls<remaining):
            return False
        record={col.name:getattr(orig,col.name) for col in orig.__table__.columns if col.name not in ("id","capture_id","captured_at")}
        record["detail"]={**orig.detail,"first_seen":orig.detail.get("first_seen",orig.captured_at.isoformat())}
        output.append(dict(record,capture_id=capture_id,captured_at=captured_at))
        return True
    # 每个站点都按自己的公开数据源家族保存，不把同平台多个语言版重复算作独立来源。
    for entry in selected:
        details = entry.details if isinstance(entry.details, dict) else {}
        aliases_by_locale, hn_aliases, exclusions = _entry_aliases(entry)
        for locale, country, feed_language in SIGNAL_LOCALES:
            if reuse(entry,"google-news",locale):
                continue
            aliases = aliases_by_locale.get(locale, [])
            if not aliases:
                result = {"state": "no-alias", "metric_value": None,
                          "metric_label": "Google News RSS returned items in exact seven-day UTC window",
                          "source_url": f"{GOOGLE_NEWS_BASE}?hl={locale}&gl={country}",
                          "aliases": [], "detail": {}}
            else:
                request_made = True
                try:
                    result = fetch_google_news(aliases, locale, country, feed_language,
                                               window_start, window_end, exclusions)
                    calls += 1
                except Exception as exc:
                    request_made = not (type(exc).__name__ == "RuntimeError" and _google_paused)
                    result = {"state": "error", "metric_value": None,
                              "metric_label": "Google News RSS returned items in exact seven-day UTC window",
                              "source_url": GOOGLE_NEWS_BASE,
                              "aliases": aliases, "detail": {"error": type(exc).__name__}}
                    if _google_paused:
                        result["detail"]["resume_after"]=clock.timestamp()+max(21600,_google_paused-sleep_clock.monotonic())
                    calls += int(request_made)
                if request_made:
                    _record_call(session, capture_id, "google-news", entry.slug, locale, result, 1, captured_at)
            output.append(_snapshot_values(capture_id, entry.slug, "google-news", locale, period_start,
                                           schedule_week, window_start, window_end, captured_at, result))

        if not reuse(entry,"hacker-news","global"):
            if not hn_aliases:
                result = {"state": "no-alias", "metric_value": None, "metric_label": "HN Algolia stories in exact seven-day UTC window",
                          "source_url": HN_SEARCH_BASE, "aliases": [], "detail": {}}
            else:
                try:
                    available_pages = max(1, min(HN_MAX_PAGES, remaining-calls if previous else _request_budget(session, schedule_week)))
                    result = fetch_hacker_news(hn_aliases, window_start, window_end, exclusions,
                                               max_pages=available_pages)
                    request_count = int(result.get("detail", {}).get("pages_fetched", 1))
                    calls += request_count
                except Exception as exc:
                    result = {"state": "error", "metric_value": None,
                              "metric_label": "HN Algolia stories in exact seven-day UTC window",
                              "source_url": HN_SEARCH_BASE, "aliases": hn_aliases,
                              "detail": {"error": type(exc).__name__}}
                    request_count = 1
                    calls += request_count
                _record_call(session, capture_id, "hacker-news", entry.slug, "global", result,
                             request_count, captured_at)
            output.append(_snapshot_values(capture_id, entry.slug, "hacker-news", "global", period_start,
                                           schedule_week, window_start, window_end, captured_at, result))

        if reuse(entry,"wikimedia-en","en"):
            continue
        wiki_titles = details.get("article_titles") if isinstance(details.get("article_titles"), dict) else {}
        wiki_title = wiki_titles.get("en")
        if not wiki_title:
            result = {"state": "no-alias", "metric_value": None,
                      "metric_label": "English Wikipedia user pageviews over seven full UTC days",
                      "source_url": WIKIMEDIA_API_ROOT, "aliases": [], "detail": {}}
        else:
            try:
                result = fetch_wikimedia_en(wiki_title, window_start, window_end)
                calls += 1
            except Exception as exc:
                result = {"state": "error", "metric_value": None,
                          "metric_label": "English Wikipedia user pageviews over seven full UTC days",
                          "source_url": WIKIMEDIA_API_ROOT, "aliases": [wiki_title],
                          "detail": {"error": type(exc).__name__}}
                calls += 1
            _record_call(session, capture_id, "wikimedia-en", entry.slug, "en", result, 1, captured_at)
        output.append(_snapshot_values(capture_id, entry.slug, "wikimedia-en", "en", period_start,
                                       schedule_week, window_start, window_end, captured_at, result))

    for values in output:
        session.add(RadarSignalSnapshot(**values))
    if commit:
        session.commit()
    else:
        session.flush()
    return {"status": "captured", "capture_id": capture_id,
            "period_start": period_start.isoformat(), "schedule_week": schedule_week.isoformat(),
            "window_start": window_start.isoformat(), "window_end": window_end.isoformat(),
            "window_days": 7, "window_kind": "trailing seven complete UTC days",
            "captured_at": captured_at.isoformat(), "tracked_entries": len(candidates),
            "captured_entries": len(selected), "skipped_for_budget": skipped_for_budget,
            "budget_remaining": max(0, _request_budget(session, schedule_week)),
            "http_calls": calls, "observations": len(output),
            "source_families": list(SOURCE_FAMILIES)}


def _snapshot_values(capture_id, slug, family, scope, period_start, schedule_week,
                     start, end, captured_at, result):
    """统一构造不可变观测行。"""
    return {"capture_id": capture_id, "slug": slug, "source_family": family, "scope": scope,
            "week_start": period_start, "schedule_week": schedule_week,
            "window_start": start, "window_end": end,
            "captured_at": captured_at, "state": result["state"],
            "metric_value": result.get("metric_value"), "metric_label": result["metric_label"],
            "source_url": result["source_url"], "query_aliases": result.get("aliases", []),
            "detail": result.get("detail", {})}


def live_ranking(week=None, *, entries=None, at=None):
    """返回最近一批同窗三平台实测排名，并标出空窗、失败和陈旧观测。"""
    from .radar import _percentiles

    if entries is None:
        entry_map = {row.slug: row for row in Entry.query.filter(
            Entry.status.in_(("basic", "published"))).all()}
    else:
        entry_map = {row.slug: row for row in entries}
    selected_period = date.fromisoformat(week) if isinstance(week, str) else week
    query = RadarSignalSnapshot.query
    if selected_period:
        query = query.filter_by(week_start=selected_period)
    batch = query.order_by(RadarSignalSnapshot.captured_at.desc(), RadarSignalSnapshot.id.desc()).first()
    if not batch:
        return {"rows": [], "unranked_rows": [], "periods": [],
                "week_start": selected_period.isoformat() if selected_period else None,
                "week_end": None, "window_start": None, "window_end": None, "captured_at": None,
                "capture_id": None, "entries": entry_map, "fallback": False, "live": True, "freshness": "uncollected",
                "published": False, "coverage_stats": {"eligible_entries": 0,
                    "tracked_entries": len(entry_map), "fresh": 0, "empty": 0, "stale": 0,
                    "failed": 0, "unavailable": 0}, "coverage": "目前没有外部平台观测。",
                "method": _live_method_cn(), "indexable": False}

    rows = RadarSignalSnapshot.query.filter_by(capture_id=batch.capture_id).all()
    current = {(row.slug, row.source_family, row.scope): row for row in rows}
    previous_rows = RadarSignalSnapshot.query.filter(
        RadarSignalSnapshot.captured_at < batch.captured_at).order_by(
        RadarSignalSnapshot.captured_at.desc(), RadarSignalSnapshot.id.desc()).all()
    previous = {}
    for row in previous_rows:
        previous.setdefault((row.slug, row.source_family, row.scope), row)

    # 全部为零的来源家族没有可区分度，不能贡献一个虚假的中位百分位。
    source_scores, family_state = {}, {}
    for family in SOURCE_FAMILIES:
        family_rows = [row for row in rows if row.source_family == family
                       and row.state in {"observed", "empty"} and row.metric_value is not None]
        if family == "google-news":
            scope_scores, scope_rows = {}, {}
            for locale, _country, _lang in SIGNAL_LOCALES:
                scoped = [row for row in family_rows if row.scope == locale]
                values = {row.slug: float(row.metric_value) for row in scoped}
                if values and any(value > 0 for value in values.values()):
                    scope_scores[locale] = _percentiles(values)
                    scope_rows[locale] = scoped
            per_slug = {}
            for locale, scores in scope_scores.items():
                for slug, value in scores.items():
                    per_slug.setdefault(slug, []).append(value)
            source_scores[family] = {slug: sum(values) / len(values) for slug, values in per_slug.items()}
            family_state[family] = ("active" if source_scores[family] else
                "empty" if family_rows else "unavailable")
            family_state[family + "_scopes"] = scope_scores
        else:
            values = {row.slug: float(row.metric_value) for row in family_rows}
            source_scores[family] = _percentiles(values) if values and any(value > 0 for value in values.values()) else {}
            family_state[family] = ("active" if source_scores[family] else
                "empty" if family_rows else "unavailable")

    all_slugs = sorted(set(entry_map) | {row.slug for row in rows})
    ranked_rows, unranked_rows = [], []
    status_counts = {"fresh": 0, "empty": 0, "stale": 0, "failed": 0, "unavailable": 0}
    window_end = _utc(batch.window_end)
    stale_batch = selected_period is None and batch.schedule_week < live_schedule_week(at)
    for slug in all_slugs:
        if slug not in entry_map:
            continue
        detail, scored_families, sources = {}, [], []
        for family in SOURCE_FAMILIES:
            if family == "google-news":
                current_observations = [current.get((slug, family, locale)) for locale, _, _ in SIGNAL_LOCALES]
                current_observations = [item for item in current_observations if item]
                good = [item for item in current_observations if item.state in {"observed", "empty"}
                        and item.metric_value is not None]
                values = {item.scope: item.metric_value for item in good}
                scores = []
                for item in good:
                    percentile = family_state.get(family + "_scopes", {}).get(item.scope, {}).get(slug)
                    if percentile is not None:
                        scores.append(percentile)
                    sources.append(item.source_url)
                percentile = sum(scores) / len(scores) if scores else None
                if percentile is not None:
                    scored_families.append(family)
                observed_state = ("empty" if good and all(item.state == "empty" for item in good)
                                  else "observed" if good else None)
                stale_items = [previous.get((slug, family, locale)) for locale, _, _ in SIGNAL_LOCALES]
                stale_items = [item for item in stale_items if item and item.metric_value is not None
                               and item.state in {"observed", "empty"}]
                state = observed_state or ("stale" if stale_items else
                    "unavailable" if current_observations and all(item.state == "no-alias" for item in current_observations)
                    else "failed" if current_observations else "not-collected")
                detail[family] = {"percentile": round(percentile, 4) if percentile is not None else None,
                    "state": state, "source_family": family, "metric_label": "Google News RSS returned items per language edition",
                    "values": values, "observed_editions": [item.scope for item in good],
                    "states": {item.scope: item.state for item in current_observations},
                    "source_urls": {item.scope: item.source_url for item in good},
                    "stale_values": {item.scope: item.metric_value for item in stale_items},
                    "stale_captured_at": max((item.captured_at.isoformat() for item in stale_items), default=None),
                    "stale_window_start": min((item.window_start.isoformat() for item in stale_items), default=None),
                    "stale_window_end": max((item.window_end.isoformat() for item in stale_items), default=None),
                    "empty_source_family": family_state[family] == "empty"}
            else:
                scope = "global" if family == "hacker-news" else "en"
                observation = current.get((slug, family, scope))
                prior = previous.get((slug, family, scope))
                score = source_scores[family].get(slug)
                if observation and observation.state in {"observed", "empty"} and observation.metric_value is not None:
                    state = "empty" if observation.state == "empty" else "observed"
                    raw_value = observation.metric_value
                    source_url = observation.source_url
                    sources.append(source_url)
                else:
                    stale_prior = bool(prior and prior.metric_value is not None and prior.state in {"observed", "empty"})
                    state = "stale" if stale_prior else (observation.state if observation else "not-collected")
                    raw_value = prior.metric_value if stale_prior else None
                    source_url = prior.source_url if stale_prior else (observation.source_url if observation else None)
                    if stale_prior:
                        sources.append(source_url)
                if score is not None and observation and observation.state in {"observed", "empty"}:
                    scored_families.append(family)
                detail[family] = {"percentile": round(score, 4) if score is not None else None,
                    "state": state, "source_family": family, "metric_label": observation.metric_label if observation else family,
                    "value": raw_value, "stale_value": raw_value if state == "stale" else None,
                    "stale_captured_at": prior.captured_at.isoformat() if prior and state == "stale" else None,
                    "stale_window_start": prior.window_start.isoformat() if prior and state == "stale" else None,
                    "stale_window_end": prior.window_end.isoformat() if prior and state == "stale" else None,
                    "source_url": source_url, "empty_source_family": family_state[family] == "empty"}

        dimensions = [source_scores[family][slug] for family in scored_families
                      if slug in source_scores[family]]
        score = sum(dimensions) / len(dimensions) if len(dimensions) >= 2 else None
        status = "ranked" if score is not None else ("stale" if stale_batch else "insufficient-sources")
        result = {"slug": slug, "value": score,
            "display_value": f"{score:.1f} / 100" if score is not None else "—",
            "rank": None, "metric_label": "equal-weight percentile composite" if score is not None else status,
            "signals": detail, "independent_families": sorted(scored_families),
            "sources": list(dict.fromkeys(sources)), "state": status}
        (ranked_rows if score is not None else unranked_rows).append(result)
        states = [signal["state"] for signal in detail.values()]
        entry_observations = [item for item in rows if item.slug == slug
                              and item.state in {"observed", "empty"} and item.metric_value is not None]
        has_nonzero = any(item.metric_value > 0 for item in entry_observations)
        if stale_batch or (not entry_observations and "stale" in states):
            status_counts["stale"] += 1
        elif not stale_batch and has_nonzero:
            status_counts["fresh"] += 1
        elif entry_observations:
            status_counts["empty"] += 1
        elif any(state in {"failed", "error", "truncated"} for state in states):
            status_counts["failed"] += 1
        else:
            status_counts["unavailable"] += 1

    ranked_rows.sort(key=lambda item: (-item["value"], item["slug"]))
    for index, row in enumerate(ranked_rows, 1):
        row["rank"] = index
    active_families = [family for family in SOURCE_FAMILIES if family_state.get(family) == "active"]
    empty_families = [family for family in SOURCE_FAMILIES if family_state.get(family) == "empty"]
    periods = RadarSignalSnapshot.query.with_entities(RadarSignalSnapshot.week_start,
        db.func.max(RadarSignalSnapshot.window_end)).group_by(RadarSignalSnapshot.week_start).order_by(
        RadarSignalSnapshot.week_start.desc()).all()
    period_options = [{"week_start": item[0].isoformat(),
                       "week_end": (item[1].date() - timedelta(days=1)).isoformat()} for item in periods]
    captured_entries = {row.slug for row in rows}
    coverage = (f"{len(ranked_rows)} 条目达到至少两类有区分度的来源；本批采集 {len(captured_entries)} 条，"
                f"当前馆藏跟踪 {len(entry_map)} 条。全零家族已从综合分中剔除：{', '.join(empty_families) or '无'}。"
                "Google News 为四个公开语言版 RSS 返回项，HN 仅代表 Algolia 可检索的 Hacker News story，"
                "Wikimedia 为英语维基百科完整七日用户页面浏览量。")
    freshness = ("historical" if selected_period else "stale" if stale_batch else "current")
    return {"rows": ranked_rows, "unranked_rows": unranked_rows, "entries": entry_map, "periods": period_options,
            "week_start": batch.week_start.isoformat(),
            "week_end": (window_end.date() - timedelta(days=1)).isoformat(),
            "window_start": _utc(batch.window_start).isoformat(), "window_end": window_end.isoformat(),
            "captured_at": _utc(batch.captured_at).isoformat(), "capture_id": batch.capture_id,
            "fallback": False, "fallback_reason": "", "live": True, "freshness": freshness,
            "published": False,
            "coverage_stats": {"eligible_entries": len(ranked_rows), "tracked_entries": len(entry_map),
                "captured_entries": len(captured_entries), "fresh": status_counts["fresh"],
                "empty": status_counts["empty"], "stale": status_counts["stale"],
                "failed": status_counts["failed"], "unavailable": status_counts["unavailable"],
                "insufficient_sources": len(unranked_rows), "families": active_families,
                "empty_families": empty_families},
            "coverage": coverage, "method": _live_method_cn(),
            "indexable": len(ranked_rows) >= 2 and freshness in {"current", "historical"}}


def live_entry_cards(*, limit=None, lang="en"):
    """提供首页可直接展示的实时榜行列表与采集元数据。"""
    data = live_ranking()
    rows = [row for row in data["rows"] if row.get("value") is not None]
    if limit is not None:
        rows = rows[:max(0, int(limit))]
    for row in rows:
        entry = db.session.get(Entry, row["slug"])
        if entry:
            names = entry.names if isinstance(entry.names, dict) else {}
            summaries = entry.summaries if isinstance(entry.summaries, dict) else {}
            row["name"] = names.get(lang) or names.get("en") or entry.slug
            row["kind"] = entry.kind
            row["summary"] = summaries.get(lang) or summaries.get("en") or ""
            row["url"] = f"/memes/{lang}/wiki/{entry.slug}/"
    return {"captured_at": data.get("captured_at"), "window_start": data.get("window_start"),
            "window_end": data.get("window_end"), "rows": rows, "freshness": data.get("freshness"),
            "coverage": data.get("coverage"), "coverage_stats": data["coverage_stats"],
            "source_families": list(SOURCE_FAMILIES)}


def _live_method_cn():
    """给实时榜提供固定的中文方法口径。"""
    return ("本榜只对馆藏当前公开跟踪的条目作排序。观测窗为页面标示的最近七个完整 UTC 日，所有来源使用相同起止时间。"
            "Google News RSS 按英文美国、繁体中文台湾、日文日本、西班牙文西班牙四个版分别检索；每版只计 RSS 返回项，"
            "按项目语言名、文章标题和人工别名逐项核验，并按发布时刻筛入观测窗。RSS 可能截断，计数不代表 Google News 总量。"
            "Hacker News 通过 Algolia 按同一 UTC 窗口检索 story，并对标题和摘要做精确别名核验。Wikimedia 信号是英语维基百科"
            "all-access user 每日页面浏览量之和。Google News 语言版在平台内部等权平均；三个来源家族各自换算为馆藏内百分位后等权合成。"
            "某家族在本批条目全为零时不参与计分；排名至少需要两类有区分度的独立来源。缺测不补零，真实空结果、失败、"
            "无可用别名、未采集和陈旧观测分别标识。榜单不代表全网总体人气。")


@click.command("signals-capture")
@click.option("--force", is_flag=True, help="即使本 UTC 周已有采集，也追加一批实时观测。")
@click.option("--max-entries", default=40, type=click.IntRange(0, 200))
@with_appcontext
def signals_capture_command(force, max_entries):
    """手动或按计划采集本周外部信号，并输出可复核摘要。"""
    result = capture_external_signals(force=force, max_entries=max_entries)
    click.echo(json.dumps(result, ensure_ascii=False, sort_keys=True))


def _install_command(app):
    """将外部信号采集命令注册到 Flask CLI。"""
    if "signals-capture" not in app.cli.commands:
        app.cli.add_command(signals_capture_command)
