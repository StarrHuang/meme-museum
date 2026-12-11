"""免费 Wikimedia 页面浏览量采集、不可变周榜和便携快照导入。"""

from __future__ import annotations

import argparse
import json
import urllib.error
import urllib.parse
import urllib.request
import urllib.parse
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from typing import Any

from museum.models import Entry, db
from museum.catalog import catalog_by_slug, init_catalog


DATA_DIR = Path(__file__).parent / "data"
SNAPSHOT_PATH = DATA_DIR / "pageviews_20261123_20261206.json"
API_ROOT = "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article"
SOURCE_ROOT = "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article"
LANGUAGE_EDITIONS = {
    "en": "en.wikipedia", "zh": "zh.wikipedia", "es": "es.wikipedia",
    "pt": "pt.wikipedia", "fr": "fr.wikipedia", "ja": "ja.wikipedia",
    "ko": "ko.wikipedia",
}
REGION_CHOICES = ("global",)


class Trend(db.Model):
    """每个语言版、档案条目和自然周的首次有效观测；已存记录不可覆盖。"""
    __tablename__ = "trends"
    id = db.Column(db.Integer, primary_key=True)
    region = db.Column(db.String(16), nullable=False, default="global", index=True)
    locale = db.Column(db.String(8), nullable=False, index=True)
    slug = db.Column(db.String(160), db.ForeignKey("entry.slug"), nullable=False)
    page_title = db.Column(db.String(300), nullable=False)
    week_start = db.Column(db.Date, nullable=False, index=True)
    week_end = db.Column(db.Date, nullable=False)
    views = db.Column(db.Integer, nullable=False)
    daily_views = db.Column(db.JSON, nullable=True)
    previous_views = db.Column(db.Integer, nullable=True)
    change_pct = db.Column(db.Float, nullable=True)
    source_url = db.Column(db.String(1000), nullable=False)
    observed_at = db.Column(db.DateTime(timezone=True), nullable=False)
    __table_args__ = (db.UniqueConstraint("region", "locale", "slug", "week_start", name="uq_trend_week_entry"),)


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _api_url(locale: str, title: str, start: date, end: date) -> str:
    article = urllib.parse.quote(title.replace(" ", "_"), safe="()!,')")
    return f"{API_ROOT}/{LANGUAGE_EDITIONS[locale]}/all-access/user/{article}/daily/{start:%Y%m%d}/{end:%Y%m%d}"


def _fetch_daily(locale: str, title: str, start: date, end: date, timeout: int = 30) -> tuple[list[dict[str, Any]] | None, str]:
    """读取并验证完整逐日记录；日期重复、缺失、超出窗口都不接受。"""
    url = _api_url(locale, title, start, end)
    req = urllib.request.Request(url, headers={"User-Agent": "MemeMuseum/0.1 (open-source cultural trend archive)"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError):
        return None, url
    items = payload.get("items", [])
    expected = {(start + timedelta(days=i)).strftime("%Y%m%d") for i in range(7)}
    dates = [str(row.get("timestamp", ""))[:8] for row in items]
    actual = set(dates)
    if len(items) != 7 or len(actual) != 7 or actual != expected:
        return None, url
    try:
        daily = [{"date": day, "views": int(row["views"])} for day, row in zip(dates, items)]
    except (KeyError, TypeError, ValueError):
        return None, url
    if any(row["views"] < 0 for row in daily):
        return None, url
    return sorted(daily, key=lambda row: row["date"]), url


def _fetch_views(locale: str, title: str, start: date, end: date, timeout: int = 30) -> tuple[int | None, str]:
    """求和完整周的逐日浏览量；不完整窗口返回 None。"""
    daily, url = _fetch_daily(locale, title, start, end, timeout)
    return (sum(row["views"] for row in daily), url) if daily is not None else (None, url)


def verify_article_title(locale: str, title: str, timeout: int = 20) -> dict[str, str] | None:
    """用 Wikipedia 官方 API 校验页面存在并解析重定向后的规范标题。"""
    if locale not in LANGUAGE_EDITIONS:
        raise ValueError(f"Unsupported locale: {locale}")
    project = LANGUAGE_EDITIONS[locale]
    api = f"https://{project.split('.')[0]}.wikipedia.org/w/api.php?" + urllib.parse.urlencode({
        "action": "query", "titles": title, "redirects": 1, "format": "json", "formatversion": 2,
    })
    req = urllib.request.Request(api, headers={"User-Agent": "MemeMuseum/0.1 (open-source cultural trend archive)"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError):
        return None
    pages = payload.get("query", {}).get("pages", [])
    if not pages or pages[0].get("missing"):
        return None
    canonical = pages[0]["title"]
    page_url = f"https://{project}.org/wiki/{urllib.parse.quote(canonical.replace(' ', '_'), safe='()') }"
    return {"title": canonical, "url": page_url}


def add_article_mapping(slug: str, locale: str, title: str, session=None) -> dict[str, str]:
    """验证新语言版页面后加入档案映射，使采集可扩展到新增条目。"""
    session = session or db.session
    entry = session.get(Entry, slug)
    if entry is None:
        raise ValueError(f"Unknown catalog slug: {slug}")
    verified = verify_article_title(locale, title)
    if verified is None:
        raise ValueError(f"Wikipedia page not found or could not be verified: {locale}/{title}")
    details = dict(entry.details or {})
    titles = dict(details.get("article_titles", {})); titles[locale] = verified["title"]
    article_sources = dict(details.get("article_sources", {})); article_sources[locale] = verified["url"]
    details["article_titles"], details["article_sources"] = titles, article_sources
    entry.details = details
    session.commit()
    return verified


def ingest_weekly(start_date: date, end_date: date, locales=None, session=None, snapshot_path: Path | None = None) -> dict[str, int]:
    """采集完整自然周及前一周；数据库里已存在的周观测永不更新。"""
    session = session or db.session
    locales = locales or list(LANGUAGE_EDITIONS)
    if _monday(start_date) != start_date or (end_date - start_date).days != 6:
        raise ValueError("仅支持一个完整自然周；start_date 必须是星期一，end_date 必须是其后第六天。")
    if end_date >= datetime.now(timezone.utc).date():
        raise ValueError("Only completed UTC weeks may be published")
    already=session.query(Trend.id).filter_by(region="global",week_start=start_date).first()
    if already:
        return {"fetched":0,"inserted":0,"status":"published","week_start":start_date.isoformat(),"week_end":end_date.isoformat()}
    previous_start, previous_end = start_date - timedelta(days=7), start_date - timedelta(days=1)
    records = []
    for item in load_catalog_for_tracking(session):
        for locale in locales:
            title = item.get("details", {}).get("article_titles", {}).get(locale)
            if not title or locale not in LANGUAGE_EDITIONS:
                continue
            daily, url = _fetch_daily(locale, title, start_date, end_date)
            if daily is None:
                continue
            views = sum(row["views"] for row in daily)
            previous_daily, _ = _fetch_daily(locale, title, previous_start, previous_end)
            previous = sum(row["views"] for row in previous_daily) if previous_daily is not None else None
            change = ((views - previous) / previous * 100) if previous else None
            records.append({"region": "global", "locale": locale, "slug": item["slug"], "page_title": title,
                            "week_start": start_date.isoformat(), "week_end": end_date.isoformat(), "views": views, "daily_views": daily,
                            "previous_views": previous, "change_pct": change, "source_url": url,
                            "observed_at": datetime.now(timezone.utc).isoformat()})
    inserted = _store_records(records, session)
    if snapshot_path:
        _write_snapshot(snapshot_path, records, start_date, end_date)
    return {"fetched": len(records), "inserted": inserted, "locales": len(locales), "week_start": start_date.isoformat(), "week_end": end_date.isoformat()}


def load_catalog_for_tracking(session=None) -> list[dict[str, Any]]:
    """返回静态种子与数据库档案中已有语言版页面映射，支持新增档案。"""
    items = catalog_by_slug()
    session = session or db.session
    for entry in session.query(Entry).filter(Entry.status.in_(("basic","published"))):
        item = items.get(entry.slug, {"slug": entry.slug, "kind": entry.kind, "names": entry.names or {}, "summaries": entry.summaries or {}, "sources": entry.sources or [], "details": {}})
        item["details"] = entry.details or item.get("details", {})
        items[entry.slug] = item
    return [item for item in items.values() if item.get("details", {}).get("article_titles")]


def _store_records(records: list[dict[str, Any]], session) -> int:
    inserted = 0
    for row in records:
        key = (row["region"], row["locale"], row["slug"], date.fromisoformat(row["week_start"]))
        exists = session.query(Trend).filter_by(region=key[0], locale=key[1], slug=key[2], week_start=key[3]).first()
        if exists:
            continue
        _ensure_archive_entry(key[2], key[3], session)
        session.add(Trend(region=row["region"], locale=row["locale"], slug=row["slug"], page_title=row["page_title"],
                          week_start=key[3], week_end=date.fromisoformat(row["week_end"]), views=row["views"],
                          daily_views=row.get("daily_views"), previous_views=row.get("previous_views"),
                          change_pct=row.get("change_pct"), source_url=row["source_url"],
                          observed_at=datetime.fromisoformat(row["observed_at"])))
        inserted += 1
    if inserted:
        session.commit()
    return inserted


def _ensure_archive_entry(slug: str, first_week: date, session) -> None:
    """首次有趋势数据时创建基础档案，并把日期标成馆藏首次观测。"""
    entry = session.get(Entry, slug)
    if entry is None:
        seed = catalog_by_slug().get(slug)
        if seed is None:
            return
        details = dict(seed.get("details", {}))
        details["first_appearance"] = first_week.isoformat()
        details["first_appearance_basis"] = "first observed in this archive; available weekly history begins 2026-11-23"
        entry = Entry(slug=slug, kind=seed["kind"], status="basic", names=seed["names"], summaries=seed["summaries"],
                      sources=seed["sources"], owner_id=None, details=details)
        session.add(entry)
        return
    details = dict(entry.details or {})
    current = details.get("first_appearance")
    if current is None or first_week.isoformat() < current:
        details["first_appearance"] = first_week.isoformat()
        details["first_appearance_basis"] = "first observed in this archive; available weekly history begins 2026-11-23"
        entry.details = details


def _write_snapshot(path: Path, records: list[dict[str, Any]], start: date, end: date) -> None:
    """写入可随部署打包的 JSON 原始周快照。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"source": "Wikimedia REST API pageviews", "method": "sum daily all-access user pageviews; language edition is not geography",
            "region": "global", "week_start": start.isoformat(), "week_end": end.isoformat(), "records": records}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def ingest_snapshot(path: Path = SNAPSHOT_PATH, session=None) -> dict[str, int]:
    """从已验证快照导入历史周数据，部署时无需访问 Wikimedia。"""
    session = session or db.session
    payload = json.loads(path.read_text(encoding="utf-8"))
    return {"fetched": len(payload["records"]), "inserted": _store_records(payload["records"], session)}


def weekly_rankings(region: str = "global", locale: str = "all", week_start: date | str | None = None, session=None) -> dict[str, Any]:
    """返回聚合周榜、原语言版数据、环比和明确的覆盖分母。"""
    session = session or db.session
    query = session.query(Trend).filter_by(region=region)
    if locale != "all":
        if locale not in LANGUAGE_EDITIONS:
            raise ValueError(f"Unsupported locale: {locale}")
        query = query.filter_by(locale=locale)
    tracked_catalog = load_catalog_for_tracking(session)
    tracked = sum(len(item.get("details", {}).get("article_titles", {})) for item in tracked_catalog) if locale == "all" else sum(1 for item in tracked_catalog if item.get("details", {}).get("article_titles", {}).get(locale))
    if week_start:
        week = date.fromisoformat(week_start) if isinstance(week_start, str) else week_start
        query = query.filter_by(week_start=week)
    else:
        latest_query = session.query(db.func.max(Trend.week_start)).filter_by(region=region)
        if locale != "all":
            latest_query = latest_query.filter_by(locale=locale)
        latest = latest_query.scalar()
        if latest is None:
            return {"region": region, "locale": locale, "week_start": None, "week_end": None, "rankings": [], "coverage": {"observed": 0, "tracked": tracked}, "source": "Wikimedia pageviews"}
        query = query.filter_by(week_start=latest)
    rows = query.order_by(Trend.views.desc()).all()
    grouped: dict[str, dict[str, Any]] = {}
    for row in rows:
        item = grouped.setdefault(row.slug, {"slug": row.slug, "title": row.page_title, "views": 0, "previous_views": 0, "editions": [], "sources": []})
        item["views"] += row.views
        if row.previous_views is not None:
            item["previous_views"] += row.previous_views
        item["editions"].append({"locale": row.locale, "views": row.views, "previous_views": row.previous_views, "source_url": row.source_url})
        item["sources"].append(row.source_url)
    ordered = sorted(grouped.values(), key=lambda item: item["views"], reverse=True)
    for rank, item in enumerate(ordered, 1):
        item["rank"] = rank
        previous_values = [edition["previous_views"] for edition in item["editions"]]
        base = sum(value for value in previous_values if value is not None)
        item["previous_views"] = base if all(value is not None for value in previous_values) else None
        item["change_pct"] = ((item["views"] - base) / base * 100) if base and item["previous_views"] is not None else None
    week_start_value = rows[0].week_start.isoformat() if rows else None
    return {"region": region, "locale": locale, "week_start": week_start_value,
            "week_end": rows[0].week_end.isoformat() if rows else None,
            "rankings": ordered,
            "coverage": {"observed": len(rows), "tracked": tracked, "editions_observed": len({row.locale for row in rows}), "editions_available": len(LANGUAGE_EDITIONS), "definition": "observed tracked page-edition pairs / catalog page-edition pairs"},
            "method": "Wikimedia all-access daily pageviews summed over Monday–Sunday; language editions are not geographic regions. Aggregate is a sum of observed editions, with raw per-edition values retained."}


def available_regions() -> list[str]:
    """返回当前数据源确实支持的榜单区域；语言版不伪装成地理区域。"""
    return list(REGION_CHOICES)


def available_weeks(region: str = "global", locale: str = "all", session=None) -> list[dict[str, str]]:
    """返回数据库中真实留存的周次，供页面日期筛选使用。"""
    session = session or db.session
    query = session.query(Trend.week_start, Trend.week_end).filter_by(region=region)
    if locale != "all":
        query = query.filter_by(locale=locale)
    pairs = query.distinct().order_by(Trend.week_start.desc()).all()
    return [{"week_start": start.isoformat(), "week_end": end.isoformat()} for start, end in pairs]


def seed_first_appearance(session=None) -> int:
    """对首次有真实观测的条目补充基础档案，保留原有人工内容。"""
    session = session or db.session
    inserted = init_catalog(session)
    for entry in session.query(Entry).filter(Entry.status.in_(("basic","published"))):
        first = session.query(db.func.min(Trend.week_start)).filter_by(slug=entry.slug).scalar()
        if first is None:
            continue
        details = dict(entry.details or {})
        if details.get("first_appearance") != first.isoformat():
            details["first_appearance"] = first.isoformat()
            details["first_appearance_basis"] = "first observed in this archive; available weekly history begins 2026-11-23"
            entry.details = details
    session.commit()
    return inserted


def seed_portable_data(session=None) -> dict[str, int]:
    """确定性初始化来源档案并导入随包历史趋势快照。"""
    trends = ingest_snapshot(session=session)["inserted"]
    catalog = seed_first_appearance(session)
    return {"catalog": catalog, "trends": trends}


def _cli() -> None:
    parser = argparse.ArgumentParser(description="Meme Museum trend data"); parser.add_argument("action", choices=("sync", "seed"))
    parser.add_argument("--week", help="week start date, any date within week (YYYY-MM-DD)")
    args = parser.parse_args()
    from museum import create_app
    app = create_app()
    with app.app_context():
        db.create_all()
        if args.action == "seed":
            print(json.dumps(seed_portable_data(), ensure_ascii=False))
        else:
            d = _monday(date.fromisoformat(args.week)) if args.week else _monday(date.today()) - timedelta(days=7)
            print(json.dumps(ingest_weekly(d, d + timedelta(days=6), snapshot_path=DATA_DIR / f"pageviews_{d:%Y%m%d}.json"), ensure_ascii=False))


if __name__ == "__main__":
    _cli()
