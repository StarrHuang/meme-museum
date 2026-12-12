"""免费 Wikimedia 页面浏览量采集、不可变周榜和便携快照导入。"""

from __future__ import annotations

import argparse
import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, time as clock, timezone, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

from flask import current_app

from museum.models import Entry, db
from museum.catalog import catalog_by_slug, init_catalog


DATA_DIR = Path(__file__).parent / "data"
SNAPSHOT_PATH = DATA_DIR / "pageviews_20261123_20261206.json"
API_ROOT = "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article"
USER_AGENT = "MemeMuseum/1.0 (https://trends-world.com/memes/; weekly cultural archive)"
LANGUAGE_EDITIONS = {
    "en": "en.wikipedia", "zh": "zh.wikipedia", "es": "es.wikipedia",
    "pt": "pt.wikipedia", "fr": "fr.wikipedia", "ja": "ja.wikipedia",
    "ko": "ko.wikipedia",
}
REGION_CHOICES = ("global",)
# 旧版没有保存分母。沿用原始快照随附的 37 组映射，不受以后增删档案影响。
LEGACY_TRACKED = {"en": 6, "zh": 5, "es": 6, "pt": 5, "fr": 6, "ja": 5, "ko": 4}
_next_request = 0.0
_paused_until = 0.0


class WeeklyBatch(db.Model):
    """暂存记录不进公开榜。发布时固定当周映射，保留历史覆盖分母。"""
    __tablename__ = "weekly_batches"
    week_start = db.Column(db.Date, primary_key=True)
    targets = db.Column(db.JSON, nullable=False)
    staged = db.Column(db.JSON, nullable=False, default=list)


class WeeklyBaseline(db.Model):
    """榜单冻结后新入馆页面的逐日基数，不加入历史排名或覆盖分母。"""
    __tablename__ = "weekly_baselines"
    week_start = db.Column(db.Date, primary_key=True)
    slug = db.Column(db.String(160), db.ForeignKey("entry.slug"), primary_key=True)
    locale = db.Column(db.String(8), primary_key=True)
    page_title = db.Column(db.String(300), primary_key=True)
    views = db.Column(db.Integer, nullable=False)
    daily_views = db.Column(db.JSON, nullable=False)
    source_url = db.Column(db.String(1000), nullable=False)
    observed_at = db.Column(db.DateTime(timezone=True), nullable=False)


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
    """返回给定日期所在周的周一。"""
    return d - timedelta(days=d.weekday())


def _api_url(locale: str, title: str, start: date, end: date) -> str:
    """构造单个语言版页面的用户访问量查询地址。"""
    article = urllib.parse.quote(title.replace(" ", "_"), safe="()!,'")
    return f"{API_ROOT}/{LANGUAGE_EDITIONS[locale]}/all-access/user/{article}/daily/{start:%Y%m%d}/{end:%Y%m%d}"


def _request_json(url: str, timeout: int) -> dict:
    """单进程串行请求每秒最多一次。限流时暂停本轮，遵守服务端重试时间。"""
    global _next_request, _paused_until
    if time.time() < _paused_until:
        return {}
    delay = _next_request - time.monotonic()
    if delay > 0:
        time.sleep(delay)
    _next_request = time.monotonic() + 1
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.load(resp)
            return payload if isinstance(payload, dict) else {}
    except urllib.error.HTTPError as exc:
        if exc.code in (429, 503):
            retry = (exc.headers or {}).get("Retry-After", "")
            _paused_until = time.time() + 60
            try:
                until = time.time() + int(retry) if retry.isdecimal() else parsedate_to_datetime(retry).timestamp()
                _paused_until = max(_paused_until, until)
            except (TypeError, ValueError, OverflowError):
                pass
    except (OSError, http.client.HTTPException, ValueError):
        pass
    return {}


def _fetch_daily(locale: str, title: str, start: date, end: date, timeout: int = 10) -> tuple[list[dict[str, Any]] | None, str]:
    """读取并验证完整逐日记录；日期重复、缺失、超出窗口都不接受。"""
    url = _api_url(locale, title, start, end)
    items = _request_json(url, timeout).get("items")
    if not isinstance(items, list) or len(items) != 7 or (end - start).days != 6:
        return None, url
    expected = {(start + timedelta(days=i)).strftime("%Y%m%d00") for i in range(7)}
    metadata = {"project": LANGUAGE_EDITIONS[locale], "article": title.replace(" ", "_"),
                "granularity": "daily", "access": "all-access", "agent": "user"}
    daily = []
    for row in items:
        if not isinstance(row, dict) or any(row.get(k, v) != v for k, v in metadata.items()):
            return None, url
        stamp, views = str(row.get("timestamp")), row.get("views")
        if stamp not in expected or type(views) is not int or views < 0:
            return None, url
        expected.remove(stamp)
        daily.append({"date": stamp[:8], "views": views})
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
    payload = _request_json(api, timeout)
    pages = payload.get("query", {}).get("pages", [])
    if len(pages) != 1 or pages[0].get("missing") or pages[0].get("ns") != 0 or not pages[0].get("title"):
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


def load_catalog_for_tracking(session=None) -> list[dict[str, Any]]:
    """合并种子及公开条目的页面映射，下架条目不参与新榜。"""
    items = catalog_by_slug()
    session = session or db.session
    for entry in session.query(Entry).order_by(Entry.slug):
        if entry.status not in ("basic", "published"):
            items.pop(entry.slug, None)
            continue
        items[entry.slug] = {"slug": entry.slug, "details": entry.details or {}}
    return [item for item in items.values() if item.get("details", {}).get("article_titles")]


def _tracking_targets(session, locales) -> dict[str, dict[str, str]]:
    """同一语言版页面只归属首个档案，避免重复取数和重复上榜。"""
    targets = {locale: {} for locale in locales}
    seen = set()
    for item in load_catalog_for_tracking(session):
        for locale, title in item["details"]["article_titles"].items():
            if locale not in targets or not isinstance(title, str):
                continue
            title = title.strip().replace("_", " ")
            if title and (locale, title) not in seen:
                targets[locale][item["slug"]] = title
                seen.add((locale, title))
    return targets


def _tracked_count(batch, locale="all") -> int:
    """按本次发布时的语言版映射计数，不读取后来新增的条目。"""
    counts = {lang: len(items) for lang, items in batch.targets.items()} if batch else LEGACY_TRACKED
    return sum(counts.values()) if locale == "all" else counts.get(locale, 0)


def _baseline_file(week, end):
    """只接受相同周、同一实体和官方接口的完整七日用户阅读量。"""
    path = Path(current_app.config["DATA_DIR"]) / "weekly-baselines" / f"{week.isoformat()}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    expected = {"week_start": week.isoformat(), "week_end": end.isoformat(),
                "access": "all-access", "agent": "user", "granularity": "daily"}
    if not isinstance(data, dict) or any(data.get(k) != v for k, v in expected.items()):
        return {}
    rows = data.get("records")
    result = {}
    for row in rows if isinstance(rows, list) else []:
        try:
            lang, title, qid = row["locale"], row["page_title"], row["qid"]
            observed = datetime.fromisoformat(row["observed_at"])
            daily = row["daily_views"]
            if (not all(isinstance(s, str) and s for s in (lang, title, qid))
                    or lang not in LANGUAGE_EDITIONS or row["slug"] != qid.lower()
                    or row["region"] != "global" or row["week_start"] != week.isoformat()
                    or row["week_end"] != end.isoformat() or not observed.tzinfo
                    or observed.astimezone(timezone.utc).date() <= end
                    or row["source_url"] != _api_url(lang, title, week, end)
                    or not isinstance(daily, list) or len(daily) != 7
                    or any(d["date"] != (week + timedelta(days=i)).strftime("%Y%m%d")
                           or type(d["views"]) is not int or d["views"] < 0 for i, d in enumerate(daily))
                    or type(row["views"]) is not int or row["views"] != sum(d["views"] for d in daily)):
                continue
            key = qid, lang, title
            result[key] = (daily, row["source_url"], observed) if key not in result else None
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    return result


def supplement(week: date, entries: list[Entry]) -> dict[str, int]:
    """只给已冻结榜外的新档案补齐基数。缺任一映射时缓存有效日值，暂不返回该档案总量。"""
    end = week + timedelta(days=6)
    if week.weekday() or end >= datetime.now(timezone.utc).date() or not entries:
        return {}
    frozen = {slug for slug, in db.session.query(Trend.slug).filter_by(region="global", week_start=week)}
    if not frozen:
        return {}
    batch = db.session.get(WeeklyBatch, week)
    if batch:
        frozen.update(slug for titles in batch.targets.values() for slug in titles)
    else:
        frozen.update(slug for slug, item in catalog_by_slug().items() if item["details"].get("article_titles"))
    wanted = {}
    for entry in entries:
        details = entry.details or {}
        titles = details.get("article_titles")
        if (entry.slug in frozen or entry.status not in ("basic", "published") or entry.owner_id is not None
                or entry.kind not in ("character", "template") or not isinstance(titles, dict) or not titles
                or any(k not in LANGUAGE_EDITIONS or not isinstance(v, str) or not v.strip() for k, v in titles.items())):
            continue
        wanted[entry.slug] = (details.get("qid") or entry.slug.upper(), titles)
    if not wanted:
        return {}
    values = {(r.slug, r.locale, r.page_title): r.views for r in WeeklyBaseline.query.filter_by(week_start=week)}
    db.session.commit()
    local = _baseline_file(week, end)
    totals = {}
    for slug, (qid, titles) in wanted.items():
        counts = []
        for locale, raw_title in titles.items():
            title = raw_title.strip().replace("_", " ")
            key = slug, locale, title
            if key not in values:
                saved = local.get((qid, locale, title))
                if saved:
                    daily, url, observed = saved
                else:
                    daily, url = _fetch_daily(locale, title, week, end)
                    observed = datetime.now(timezone.utc)
                if daily is None:
                    continue
                values[key] = sum(d["views"] for d in daily)
                db.session.add(WeeklyBaseline(week_start=week, slug=slug, locale=locale, page_title=title,
                                              views=values[key], daily_views=daily, source_url=url, observed_at=observed))
            counts.append(values[key])
        if len(counts) == len(titles):
            totals[slug] = sum(counts)
    db.session.commit()
    return totals


def _collect_missing(targets, staged, previous, start, end):
    """只请求缺失的页面。优先复用上期相同标题的实测值，缺基期时不算环比。"""
    prev_start, prev_end = start - timedelta(days=7), start - timedelta(days=1)
    records = []
    for locale, entries in targets.items():
        for slug, title in entries.items():
            key = (locale, slug, title)
            if key in staged:
                continue
            daily, url = _fetch_daily(locale, title, start, end)
            if daily is None:
                continue
            views = sum(row["views"] for row in daily)
            base = previous.get(key)
            if base is None:
                baseline, _ = _fetch_daily(locale, title, prev_start, prev_end)
                if baseline is not None:
                    base = sum(row["views"] for row in baseline)
            records.append({"region": "global", "locale": locale, "slug": slug, "page_title": title,
                            "week_start": start.isoformat(), "week_end": end.isoformat(), "views": views,
                            "daily_views": daily, "previous_views": base,
                            "change_pct": (views - base) / base * 100 if base else None,
                            "source_url": url, "observed_at": datetime.now(timezone.utc).isoformat()})
    return records


def ingest_weekly(start_date: date, end_date: date, locales=None, session=None,
                  snapshot_path: Path | None = None, *, now: datetime | None = None) -> dict[str, Any]:
    """按 UTC 自然周重试未发布数据。周四起允许至少两档且覆盖过半或一半的部分榜。"""
    session = session or db.session
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    if _monday(start_date) != start_date or (end_date - start_date).days != 6:
        raise ValueError("仅支持一个完整自然周；start_date 必须是星期一，end_date 必须是其后第六天。")
    if end_date >= now.date():
        raise ValueError("Only completed UTC weeks may be published")
    deadline = datetime.combine(end_date + timedelta(days=4), clock.min, timezone.utc)
    expires = deadline + timedelta(days=4)
    published = session.query(Trend.id).filter_by(region="global", week_start=start_date)
    batch = session.get(WeeklyBatch, start_date)
    result = {"week_start": start_date.isoformat(), "week_end": end_date.isoformat(),
              "fetched": 0, "inserted": 0, "deadline": deadline.isoformat(), "expires": expires.isoformat()}
    observed = published.count()
    if observed:
        tracked = max(observed, _tracked_count(batch))
        return dict(result, status="published", observed=observed, tracked=tracked, partial=observed < tracked)

    languages = set(locales or LANGUAGE_EDITIONS)
    if not languages.issubset(LANGUAGE_EDITIONS):
        raise ValueError("Unsupported locale")
    if batch:
        languages.update(batch.targets)
    targets = _tracking_targets(session, [lang for lang in LANGUAGE_EDITIONS if lang in languages])
    if not batch:
        batch = WeeklyBatch(week_start=start_date, targets=targets, staged=[])
        session.add(batch)
    staged = {(r["locale"], r["slug"], r["page_title"]) for r in batch.staged}
    previous_week = start_date - timedelta(days=7)
    previous = {(r.locale, r.slug, r.page_title): r.views for r in session.query(
        WeeklyBaseline.locale, WeeklyBaseline.slug, WeeklyBaseline.page_title, WeeklyBaseline.views
    ).filter_by(week_start=previous_week)}
    previous.update({(r.locale, r.slug, r.page_title): r.views for r in session.query(
        Trend.locale, Trend.slug, Trend.page_title, Trend.views
    ).filter_by(region="global", week_start=previous_week)})
    # 网络请求期间不持有数据库事务。提交时重新读暂存区，以免覆盖另一轮补采。
    session.commit()
    new_records = _collect_missing(targets, staged, previous, start_date, end_date)
    batch = session.query(WeeklyBatch).filter_by(week_start=start_date).populate_existing().with_for_update().one()
    observed = published.count()
    if observed:
        tracked = _tracked_count(batch)
        session.commit()
        return dict(result, status="published", observed=observed, tracked=tracked, partial=observed < tracked)
    batch.targets = targets
    records = {}
    for row in batch.staged + new_records:
        key = row["locale"], row["slug"]
        if targets.get(key[0], {}).get(key[1]) == row["page_title"]:
            records.setdefault(key, row)
    tracked, observed = _tracked_count(batch), len(records)
    partial = observed < tracked
    result.update(fetched=len(new_records), observed=observed, tracked=tracked,
                  partial=partial, locales=len(targets))
    enough = len({slug for _, slug in records}) >= 2 and 2 * observed >= tracked
    if not observed or (partial and not (now >= deadline and enough)):
        batch.staged = list(records.values())
        session.commit()
        return dict(result, status="expired" if now >= expires else "pending")

    # 暂存状态、公开明细和分母同时提交。空榜及严重缺失的周次不替换上期。
    batch.staged = []
    release = list(records.values())
    inserted = _store_records(release, session)
    if snapshot_path:
        _write_snapshot(snapshot_path, release, start_date, end_date, targets)
    return dict(result, status="published", inserted=inserted)


def _store_records(records: list[dict[str, Any]], session) -> int:
    """按周一次性导入。快照也不可向已发布周次补入新条目。"""
    if not records:
        return 0
    weeks = {date.fromisoformat(row["week_start"]) for row in records}
    frozen = set(session.query(Trend.region, Trend.week_start).filter(Trend.week_start.in_(weeks)).distinct())
    seen = set()
    inserted = 0
    for row in records:
        key = (row["region"], row["locale"], row["slug"], date.fromisoformat(row["week_start"]))
        if (key[0], key[3]) in frozen or key in seen:
            continue
        seen.add(key)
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


def _write_snapshot(path: Path, records: list[dict[str, Any]], start: date, end: date, targets: dict) -> None:
    """写入可随部署打包的 JSON 原始周快照。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"source": "Wikimedia REST API pageviews", "method": "sum daily all-access user pageviews; language edition is not geography",
            "region": "global", "week_start": start.isoformat(), "week_end": end.isoformat(), "records": records,
            "targets": targets}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def ingest_snapshot(path: Path = SNAPSHOT_PATH, session=None) -> dict[str, int]:
    """从已验证快照导入历史周数据，部署时无需访问 Wikimedia。"""
    session = session or db.session
    payload = json.loads(path.read_text(encoding="utf-8"))
    if "targets" in payload and payload["records"]:
        week = date.fromisoformat(payload["week_start"])
        if not session.query(Trend.id).filter_by(region="global", week_start=week).first():
            session.merge(WeeklyBatch(week_start=week, targets=payload["targets"], staged=[]))
    return {"fetched": len(payload["records"]), "inserted": _store_records(payload["records"], session)}


def weekly_rankings(region: str = "global", locale: str = "all", week_start: date | str | None = None, session=None) -> dict[str, Any]:
    """返回聚合周榜、原语言版数据、环比和明确的覆盖分母。"""
    session = session or db.session
    query = session.query(Trend).filter_by(region=region)
    if locale != "all":
        if locale not in LANGUAGE_EDITIONS:
            raise ValueError(f"Unsupported locale: {locale}")
        query = query.filter_by(locale=locale)
    if week_start:
        week = date.fromisoformat(week_start) if isinstance(week_start, str) else week_start
    else:
        week = query.with_entities(db.func.max(Trend.week_start)).scalar()
    rows = query.filter_by(week_start=week).order_by(Trend.views.desc(), Trend.slug, Trend.locale).all()
    batch = session.get(WeeklyBatch, week) if week else None
    tracked = max(len(rows), _tracked_count(batch, locale))
    grouped: dict[str, dict[str, Any]] = {}
    for row in rows:
        item = grouped.setdefault(row.slug, {"slug": row.slug, "title": row.page_title, "views": 0, "editions": [], "sources": []})
        item["views"] += row.views
        item["editions"].append({"locale": row.locale, "views": row.views, "previous_views": row.previous_views, "source_url": row.source_url})
        item["sources"].append(row.source_url)
    ordered = sorted(grouped.values(), key=lambda item: (-item["views"], item["slug"]))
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
            "coverage": {"observed": len(rows), "tracked": tracked, "partial": len(rows) < tracked,
                         "editions_observed": len({row.locale for row in rows}),
                         "editions_available": len(LANGUAGE_EDITIONS),
                         "definition": "observed page-edition pairs / tracked page-edition pairs at publication"},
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
