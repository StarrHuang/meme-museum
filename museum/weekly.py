"""把有来源的新角色带入下期周榜。周榜、地区热词与发现信号分别计量。"""
from datetime import date, datetime, timedelta, timezone
import fcntl
import json
import sys
from pathlib import Path
from urllib.parse import quote

import click
from flask import current_app
from flask.cli import with_appcontext

from . import LOCALES
from .discovery import QID, TOP, classify, discover_week
from .models import db, Entry
from .regions import RegionDay, key
from .trends import ingest_weekly
from .weekly_drafts import prepare_drafts, text_map

MAX_NEW = 12
MAX_SCREENS = 3
ATTEMPTS = 3


class WeeklyRun(db.Model):
    """保存每周的采集范围、真实消耗和处理结果，供重试和审计。"""
    __tablename__ = "weekly_runs"
    week = db.Column(db.Date, primary_key=True)
    result = db.Column(db.JSON, nullable=False)
    touched = db.Column(db.DateTime(timezone=True), nullable=False)


def last_week(now):
    """周一中午 UTC 前仍补采上一批，避免周日观测尚未就绪。"""
    day = (now - timedelta(hours=12)).date()
    return day - timedelta(days=day.weekday() + 7)


def _identity(candidate, entries):
    """仅靠稳定标识或同语言精确条目合并。名字碰撞和私有稿一律隔离。"""
    qid = candidate["qid"]
    titles = candidate["titles"]
    names = {key(n) for n in candidate["names"].values()}
    matched, collisions = [], []
    for e in entries:
        info = e.details or {}
        pages = info.get("article_titles", {})
        if e.slug == qid.lower() or info.get("qid") == qid or any(
                pages.get(lang) == title for lang, title in titles.items()):
            matched.append(e)
        elif names.intersection(key(n) for n in (e.names or {}).values()):
            collisions.append(e)
    if len(matched) > 1 or (not matched and collisions):
        return None, "ambiguous"
    if not matched:
        return None, "new"
    e = matched[0]
    if (e.status not in ("basic", "published") or e.kind != candidate["kind"]
            or (e.details or {}).get("qid", qid) != qid or e.owner_id is not None):
        return None, "conflict"
    return e, "known"


def admit(candidate, signal, entries):
    """从已核验的上榜页面建立最小档案，不导入任意人物照片、简介或许可。"""
    qid = candidate["qid"]
    types = set(candidate["claims"].get("P31", []))
    if (not QID.fullmatch(qid) or not candidate["names"] or not candidate["titles"]
            or classify(types, candidate.get("descriptions")) != candidate["kind"]):
        return None, "excluded"
    entry, status = _identity(candidate, entries)
    if status not in ("known", "new"):
        return None, status
    titles = {k: t for k, t in candidate["titles"].items() if k in LOCALES and t}
    links = {k: f"https://{k}.wikipedia.org/wiki/{quote(t.replace(' ', '_'), safe='()')}" for k, t in titles.items()}
    if not links:
        return None, "excluded"
    if entry:
        details = dict(entry.details or {})
        if any(title != titles[lang] for lang, title in details.get("article_titles", {}).items() if lang in titles):
            return None, "mapping_conflict"
        entry.details = {**details, "qid": qid, "article_titles": {**titles, **details.get("article_titles", {})},
                         "article_sources": {**links, **details.get("article_sources", {})}}
        return entry, status
    names = candidate["names"]
    summary = text_map("Fictional character", "虚拟角色", "Personaje ficticio", "Personagem fictícia",
                       "Personnage fictif", "架空のキャラクター", "가공의 캐릭터") if candidate["kind"] == "character" else text_map(
        "Meme template", "表情模板", "Plantilla de meme", "Modelo de meme", "Modèle de mème", "ミームのテンプレート", "밈 템플릿")
    original = names.get("en") or next(iter(names.values()))
    summaries = {k: " · ".join(dict.fromkeys((names.get(k, original), original, v))) for k, v in summary.items()}
    refs = [{"title": "Wikidata · " + qid, "url": "https://www.wikidata.org/wiki/" + qid},
            {"title": signal["title"] + " · " + signal["date"], "url": signal["url"]}]
    refs += [{"title": f"Wikipedia ({k}) · {titles[k]}", "url": url} for k, url in links.items()]
    entry = Entry(slug=qid.lower(), status="basic", kind=candidate["kind"], names=names, summaries=summaries,
                  sources=refs, details={"qid": qid, "article_titles": titles, "article_sources": links,
                  "discovery": signal, "depicts_real_people": candidate["kind"] == "template",
                  "allow_remix": False, "allow_ai": False})
    db.session.add(entry)
    entries.append(entry)
    return entry, status


def _intake(week, found):
    """核对来源日期及语种，合并同周地区榜线索，保留每个候选的去向。"""
    entries = Entry.query.all()
    candidates, outcomes, seen = [], [], set()
    for item in found["candidates"]:
        if item["qid"] in seen:
            continue
        seen.add(item["qid"])
        evidence = [r for r in item["evidence"] if r["lang"] in item["titles"] and
                    week <= date.fromisoformat(r["date"]) < week + timedelta(days=7) and
                    r["url"] == f"{TOP}/{r['lang']}.wikipedia/all-access/{r['date'].replace('-', '/')}" and
                    1 <= r["rank"] <= 1000 and r["views"] > 0]
        if not evidence:
            continue
        best = min(evidence, key=lambda r: (r["rank"], r["date"]))
        signal = {**best, "title": f"Wikimedia · {best['lang']} · #{best['rank']}"}
        entry, state = admit(item, signal, entries)
        outcomes.append({"qid": item["qid"], "status": state, "slug": entry.slug if entry else None,
                         "name": item["names"].get("zh") or item["names"].get("en"), "observations": len(evidence)})
        if entry and entry.details.get("discovery"):
            candidates.append((entry, item))
    regional = RegionDay.query.filter(RegionDay.day >= week, RegionDay.day < week + timedelta(days=7)).all()
    for day in regional:
        for row in day.items:
            item = row.get("candidate")
            if not item or item["qid"] in seen:
                continue
            entry = db.session.get(Entry, row["slug"])
            if (entry and entry.status in ("basic", "published") and entry.details.get("discovery")
                    and entry.details.get("qid") == item["qid"] and entry.owner_id is None):
                candidates.append((entry, item))
                seen.add(item["qid"])
                outcomes.append(dict(qid=item["qid"], slug=entry.slug, status="regional", name=row["title"]))
    # 已入馆但未获初审额度的上一批次稿件可继续竞争，不增加发现请求。
    previous = db.session.get(WeeklyRun, week - timedelta(days=7))
    if previous:
        backlog = {d["slug"]: d["revision"] for d in previous.result.get("drafts", ())
                   if d["status"] == "ai_blocked" and d["ai"] == "unavailable"}
        for saved in previous.result.get("queue", ()):
            item = saved["item"]
            if saved["slug"] not in backlog or item["qid"] in seen:
                continue
            entry = db.session.get(Entry, saved["slug"])
            if entry and entry.status == "basic" and entry.owner_id is None and entry.details.get("qid") == item["qid"]:
                candidates.append((entry, item))
                seen.add(item["qid"])
                outcomes.append(dict(qid=item["qid"], slug=entry.slug, status="backlog"))
    db.session.flush()
    return candidates, outcomes


def run_week(week, *, scheduled=False, refresh=False, now=None):
    """单机互斥。先入库再算榜，冻结后新增资料仅影响今后的榜单。"""
    now = now or datetime.now(timezone.utc)
    if week.weekday() or week + timedelta(days=7) > now.date():
        raise ValueError("需要已结束的 UTC 自然周周一")
    with (Path(current_app.config["DATA_DIR"]) / "weekly.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"status": "busy"}
        run = db.session.get(WeeklyRun, week)
        prev = run.result if run else {}
        if run and not refresh:
            if prev.get("done"):
                return {**prev, "reused": True}
            if scheduled and (now - run.touched.replace(tzinfo=timezone.utc)) < timedelta(hours=12):
                return {"status": "waiting"}
        report = dict(prev, week=week.isoformat())
        if not prev.get("discovered"):
            found = discover_week(week, limit=MAX_NEW, request_budget=100)
            coverage = found["coverage"]
            attempts = prev.get("attempts", 0) + 1
            ready = coverage["observed_days"] == coverage["expected_days"] and not coverage["errors"] and not coverage["skipped"]
            report.update(coverage=coverage, attempts=attempts, requests=prev.get("requests", 0) + found["requests"],
                          discovered=ready or attempts >= ATTEMPTS, partial_discovery=not ready)
            if report["discovered"]:
                candidates, outcomes = _intake(week, found)
                report.update(candidates=outcomes, queue=[{"slug": e.slug, "item": c} for e, c in candidates])
        if run is None:
            run = WeeklyRun(week=week)
            db.session.add(run)
        run.touched, run.result = now, report
        db.session.commit()
        if not report["discovered"]:
            return report
        metrics = ingest_weekly(week, week + timedelta(days=6), now=now)
        report = dict(report, metrics=metrics)
        report["done"] = metrics.get("status") in ("published", "expired")
        if report["done"] and metrics.get("status") == "published" and not metrics["inserted"] and "supplement" not in report:
            from .trends import supplement
            entries = [db.session.get(Entry, c["slug"]) for c in report["queue"]]
            report["supplement"] = supplement(week, [e for e in entries if e and e.status in ("basic", "published")])
        if report["done"] or not report.get("drafts"):
            quota = MAX_SCREENS - report.get("screens", 0) if metrics.get("status") == "published" else 0
            drafts, calls = prepare_drafts(report["queue"], max(0, quota), week, supplement=report.get("supplement", {}), refresh=refresh)
            from .cover_queue import retry_covers
            report.update(drafts=drafts, screens=report.get("screens", 0) + calls,
                          cover_retries=retry_covers(week, {e["slug"] for e in drafts}))
        run.result = report
        db.session.commit()
        return report


@click.command("weekly")
@click.option("--week", type=click.DateTime(formats=["%Y-%m-%d"]))
@click.option("--status", is_flag=True, help="只读取本周运行记录")
@click.option("--refresh", is_flag=True, help="重新核对资料包，保留榜单和本周初审预算")
@with_appcontext
def weekly_command(week, status, refresh):
    """运行完整周任务或只读查看运行结果。"""
    monday = week.date() if week else last_week(datetime.now(timezone.utc))
    if status:
        row = db.session.get(WeeklyRun, monday)
        report = row.result if row else {"status": "absent"}
    else:
        try:
            report = run_week(monday, refresh=refresh)
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps({k: v for k, v in report.items() if k != "queue"}, ensure_ascii=False, default=str))


def _review_batch(report):
    """仅输出本周剩余额度内的短文本核对包，图像必须走多模态通道。"""
    from .community import WikiRevision
    from .weekly_drafts import _payload
    if not report.get("done") or report.get("metrics", {}).get("status") != "published":
        return []
    packets = []
    for draft in report.get("drafts", []):
        if len(packets) >= MAX_SCREENS - report.get("screens", 0):
            break
        row = db.session.get(WikiRevision, draft["revision"])
        if draft.get("views") is None or not row or row.status != "ai_blocked" or row.ai_status != "unavailable" or row.record_mode != "weekly":
            continue
        entry = db.session.get(Entry, row.entry_slug)
        model = row.changes.get("model")
        if (not entry or entry.status not in ("basic", "published") or entry.owner_id or
                (model and model["state"] != "missing") or not row.changes["sections"]):
            continue
        packet = _payload(entry, row.changes)
        if len(json.dumps(packet, ensure_ascii=False).encode()) > 4096:
            continue
        packets.append({**packet, "revision": row.id, "digest": row.changes["digest"],
                        "leads": row.changes["leads"], "missing": draft["missing"]})
    return packets


@click.command("weekly-screen")
@click.option("--week", type=click.DateTime(formats=["%Y-%m-%d"]))
@click.option("--apply", is_flag=True, help="从标准输入读取带原稿指纹的外部 AI 初审结果")
@with_appcontext
def screen_command(week, apply):
    """自托管者可用隔离的本地模型初审文本，命令无发布权限。"""
    from .community import WikiRevision
    from .reference_leads import _safe_url
    from .weekly_drafts import _digest, text_map
    monday = week.date() if week else last_week(datetime.now(timezone.utc))
    run = db.session.get(WeeklyRun, monday, with_for_update=apply)
    if not run:
        raise click.ClickException("Missing weekly run")
    report = run.result
    batch = _review_batch(report)
    if not apply:
        click.echo(json.dumps({"week": str(monday), "done": report.get("done", False),
                               "packets": batch}, ensure_ascii=False))
        return
    allowed = {p["revision"]: p["digest"] for p in batch}
    titles = {"design": text_map("Design", "形象设计", "Diseño", "Design", "Conception", "デザイン", "디자인"),
              "meme": text_map("Meme", "流行梗", "Meme", "Meme", "Mème", "ミーム", "밈")}
    try:
        decisions = json.loads(sys.stdin.read(65537))
        if not isinstance(decisions, list) or not 1 <= len(decisions) <= len(batch):
            raise ValueError
        drafts = [dict(d) for d in report["drafts"]]
        for answer in decisions:
            rid = answer["revision"]
            row = db.session.get(WikiRevision, rid, with_for_update=True, populate_existing=True)
            if (allowed.pop(rid) != answer["digest"] or row.changes["digest"] != answer["digest"]
                    or row.status != "ai_blocked" or row.ai_status != "unavailable"):
                raise ValueError
            state, reason = answer["decision"], answer["reason"]
            if (state not in ("passed", "flagged", "prohibited") or not isinstance(reason, str)
                    or not 1 <= len(reason.strip()) <= 600):
                raise ValueError
            extras = answer.get("supplement", {})
            if not isinstance(extras, dict) or set(extras) - titles.keys():
                raise ValueError
            doc = dict(row.changes)
            sections = list(doc["sections"])
            for prop, part in extras.items():
                texts = part["text"]
                url = part["url"]
                if (not isinstance(url, str) or not _safe_url(url) or set(texts) != LOCALES.keys()
                        or not all(isinstance(t, str) and 0 < len(t.strip()) <= 250 for t in texts.values())):
                    raise ValueError
                sections.append({"property": prop, "title": titles[prop], "text": texts,
                                 "url": url, "source": url.split("/")[2]})
                row.sources = [*row.sources, {"url": url, "title": url.split("/")[2]}]
            if extras:
                doc["source_digest"] = doc.pop("digest")
                doc["sections"] = sections
                doc["digest"] = _digest(doc)
                row.changes = doc
            row.ai_status, row.ai_reason = state, reason
            row.status = "pending" if state != "prohibited" else "ai_blocked"
            for draft in drafts:
                if draft["revision"] == rid:
                    draft.update(ai=state, status=row.status, facts=len(sections))
        run.result = dict(report, drafts=drafts, screens=report["screens"] + len(decisions))
        db.session.commit()
    except (ValueError, TypeError, KeyError, AttributeError, IndexError) as exc:
        db.session.rollback()
        raise click.ClickException("Invalid or stale review batch") from exc
    click.echo(json.dumps({"week": str(monday), "screened": len(decisions), "published": 0}))
