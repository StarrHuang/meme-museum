"""为存量展图登记首个可验证的指纹，保留旧版和原有修订。"""
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import urlsplit

import click
from flask.cli import with_appcontext

from .models import db, Entry, now
from .reference_leads import _bounded_get
from .scout import DATA, catalogue


@lru_cache
def portraits():
    """只信任与发布版本共同审阅过的登记表。"""
    return json.loads((DATA / "portrait-upgrades.json").read_text())


def trusted_hosts():
    """周巡检仅增加已登记的展示域名，不扩大投稿上传的范围。"""
    return {urlsplit(row["src"]).hostname for row in [*portraits(), *catalogue()]}


def apply_proof(*, replace=False):
    """验证原文件、当前生效版本与指纹；编辑者后续改图和未通过回源的新版均不覆盖。"""
    from .radar import RadarImageAudit, RadarJob, enqueue_job, _utc_week
    from .heritage import capture_entry_version
    result = {}
    upgrades = {item["slug"]: item for item in portraits()} if replace else {}
    for old in json.loads((DATA / "original-baselines.json").read_text()):
        slug = old["slug"]
        entry = db.session.get(Entry, slug)
        if not entry or entry.owner_id or entry.status not in ("basic", "published"):
            continue
        details = entry.details or {}
        hero = details.get("catalog_hero") or {}
        if hero.get("src") != old["src"] or hero.get("reviewed_media_sha256") not in (None, old["sha"]):
            continue
        file = Path(__file__).parent / old["src"].removeprefix("/memes/")
        if sha256(file.read_bytes()).hexdigest() != old["sha"]:
            raise ValueError("基准图片已变化 " + slug)
        pinned = {**hero, "reviewed_media_sha256": old["sha"]}
        item = upgrades.get(slug)
        if not item and hero == pinned:
            continue
        if item:
            raw, mime = _bounded_get(item["src"], 4_000_000)
            if sha256(raw).hexdigest() != item["sha"] or mime not in {"image/jpeg", "image/png"}:
                raise ValueError("待复核新版 " + slug)
            replacement = {key: item[key] for key in ("src", "url", "credit", "width", "height")}
            pinned = {**replacement, "reviewed_media_sha256": item["sha"], "alt": entry.names,
                      "original_url": item["src"], "origin": "publisher",
                      "framing": "tall" if item["height"] > item["width"] else "square"}
            details = {**details, "object_study": {**hero, "reviewed_media_sha256": old["sha"]}}
            if not any(s.get("url") == item["url"] for s in entry.sources):
                entry.sources = [*entry.sources, {"title": item["credit"], "url": item["url"]}]
        entry.details = {**details, "catalog_hero": pinned}
        result[slug] = "portrait" if item else "pinned"
        if replace:
            capture_entry_version(entry, change_type="publication")
        week = _utc_week()
        audit = RadarImageAudit.query.filter_by(slug=slug, week_start=week).first()
        if not (audit and audit.source_state == "unfingerprinted" and audit.public_state == "match"
                and audit.actual_sha256 == old["sha"] and urlsplit(audit.source_url).path == old["src"]):
            continue
        job = RadarJob.query.filter_by(dedupe_key=f"cover-backfill:{week}:{slug}", status="pending_review").first()
        if job:
            job.result = {"prior": job.result, "sha256": old["sha"], "state": result[slug],
                          "original_url": audit.source_url, "checked_at": audit.checked_at.isoformat()}
            job.status, job.completed_at = "done", now()
        audit.expected_sha256, audit.source_state = old["sha"], "ok"
        audit.message = "首次建立基准，与本周实测及原版本一致。"
        if item:
            enqueue_job("image_audit", dict(slug=slug, week_start=str(week)), f"portrait-audit:{week}:{slug}:{item['sha']}")
    db.session.commit()
    return result


@click.command("verified-visuals")
@with_appcontext
def proof_command():
    """核实首个基准，回源比对后启用五张有署名的新版肖像。"""
    click.echo(json.dumps(apply_proof(replace=True)))
