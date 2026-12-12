"""独立核对建档主图。正文、模型板、作品与改编许可均不受这条队列影响。"""
from hashlib import sha256
from html import unescape
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

import click
from flask import current_app
from flask.cli import with_appcontext
from PIL import Image
import requests

from .covers import editions, eligible, set_cover
from .models import db, Entry
from .reference_leads import _bounded_get, _safe_url, find_art

LIMIT = 12
WIKI_CDNS = {"upload.wikimedia.org", "thumb.wikimedia.org"}


class CoverReview(db.Model):
    """每个角色独立保留封面核验材料。原件变化后旧决定无效。"""
    __tablename__ = "cover_reviews"
    slug = db.Column(db.String(160), db.ForeignKey("entry.slug"), primary_key=True)
    qid = db.Column(db.String(30), nullable=False)
    week = db.Column(db.Date, nullable=False)
    state = db.Column(db.String(24), nullable=False, index=True)
    candidate = db.Column(db.JSON, nullable=False)
    note = db.Column(db.Text)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("user.id"))

    def digest(self):
        """将初审结果与同一角色、同一周次、同一候选绑定。"""
        return sha256(json.dumps([self.slug, self.qid, self.week.isoformat(), self.candidate],
                                 sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def collect_cover(entry, item, leads, week):
    """每个同一周次只查询一次。维基候选不直接填入公开展图。"""
    if not eligible(entry) or item.get("qid") != entry.details.get("qid"):
        return "present" if entry.details.get("catalog_hero") else "excluded"
    row = db.session.get(CoverReview, entry.slug)
    if row and (row.week >= week or row.state in ("pending", "approved", "unregistered", "rejected") or row.qid != item["qid"]):
        return row.state
    if row is None:
        row = CoverReview(slug=entry.slug, qid=item["qid"])
        db.session.add(row)
    found = find_art(item, leads)
    row.week, row.candidate = week, found[0] if found else {}
    row.state = "inspect" if found else "missing"
    row.note, row.reviewed_by = None, None
    return row.state


def _publisher_pairs():
    """仅已登记的出版社和图床可由服务器回源。新域名必须由经营者独立配置。"""
    pairs = {(urlsplit(c["hero"]["url"]).hostname, urlsplit(c["hero"]["src"]).hostname)
             for c in editions().values()}
    path = Path(current_app.config["DATA_DIR"]) / "cover-publishers.json"
    if path.is_file():
        for site, images in json.loads(path.read_text()).items():
            pairs.update((site, host) for host in images)
    return pairs


def _validate_source(candidate):
    """验证受信出版社原页中实际存在图片链接，按原字节比对哈希并复查格式尺寸。"""
    image, url = candidate["image"], candidate["url"]
    if not _safe_url(url) or not _safe_url(image):
        raise ValueError("图片和原页均须使用 HTTPS")
    site, cdn = urlsplit(url), urlsplit(image)
    if candidate["rights_status"] == "publisher":
        if (site.hostname, cdn.hostname) not in _publisher_pairs():
            raise ValueError("未登记原站与图床的对应关系")
        body, content_type = _bounded_get(url, 4_000_000)
        html = unescape(body.decode("utf-8", "replace")).replace(r"\/", "/")
        paths = [image]
        if site.netloc == cdn.netloc:
            paths.append(image.removeprefix("https://" + cdn.netloc))
        if content_type != "text/html" or not any(re.search(
                r"""(?:src|href|content|data-src)\s*=\s*["']""" + re.escape(p) + r"""["']""", html, re.I) for p in paths):
            raise ValueError("原页中找不到同一张图片")
    elif candidate["rights_status"] != "open_candidate" or cdn.hostname not in WIKI_CDNS:
        raise ValueError("缺乏可用展示依据")
    raw, mime = _bounded_get(image, 4_000_000)
    if sha256(raw).hexdigest() != candidate["sha256"]:
        raise ValueError("原图指纹已变更")
    with Image.open(BytesIO(raw), formats=["JPEG", "PNG", "WEBP"]) as im:
        if (Image.MIME[im.format] != mime or min(im.size) < 128 or im.width * im.height > 10_000_000
                or getattr(im, "is_animated", False)):
            raise ValueError("主图尺寸或类型不符合要求")
        im.load()
        return im.size


def install_cover(entry, candidate):
    """复读原图后，独立更新基础档案和署名。出现重复主图时保留已有版本。"""
    if (not eligible(entry) or entry.details.get("qid") != candidate["qid"] or
            not candidate.get("credit") or not candidate.get("version")):
        raise ValueError("角色归属或图像信息不符")
    taken = [e.slug for e in Entry.query.filter(Entry.slug != entry.slug)
             if (e.details.get("catalog_hero") or {}).get("reviewed_media_sha256") == candidate["sha256"]]
    if taken:
        raise ValueError("同图已用于其他角色")
    width, height = _validate_source(candidate)
    publisher = candidate["rights_status"] == "publisher"
    hero = dict(src=candidate["image"], url=candidate["url"], origin="publisher" if publisher else "open",
                credit=candidate["credit"], version={"en": candidate["version"]},
                width=width, height=height, reviewed_media_sha256=candidate["sha256"],
                framing="tall" if height > width else "landscape")
    if publisher:
        hero["original_url"] = hero["src"]
    else:
        hero.update(license=candidate["license"], license_url=candidate["license_url"])
    if not set_cover(entry, hero):
        raise ValueError("档案已变更")


def _field(obj, key, limit=250):
    """不给网页正文、无界输入或空署名进入元数据的机会。"""
    value = obj.get(key)
    if not isinstance(value, str) or not 0 < len(value.strip()) <= limit or any(ord(c) < 32 for c in value):
        raise ValueError(f"无效字段 {key}")
    return value.strip()


def _apply(row, entry, decision):
    """记录对实图的视觉核验。受限制的来源只能作线索，不能从维基说明自动放行。"""
    if (not eligible(entry) or row.qid != entry.details.get("qid") or row.qid != decision.get("qid")
            or row.digest() != decision.get("digest") or row.state not in ("inspect", "missing")):
        raise ValueError("候选已变更")
    row.note = _field(decision, "note", 420)
    mode = decision.get("decision")
    if mode in ("missing", "rejected", "uncertain"):
        row.state = "rejected" if mode == "rejected" else "deferred"
        _stamp_visual_decision(row, decision, mode)
        return
    if (decision.get("subject") != "character" or decision.get("real_person") is not False
            or decision.get("viewed") is not True or decision.get("safe") is not True):
        raise ValueError("缺少视觉核验结论")
    version = _field(decision, "version", 150)
    digest = _field(decision, "sha256", 64)
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("指纹不完整")
    if mode == "open":
        src = row.candidate
        if (src.get("rights_status") != "open_candidate" or src.get("sha256") != digest
                or not src.get("credit") or not src.get("license_url")):
            raise ValueError("不具备开放许可与署名依据")
        row.candidate = dict(src, version=version)
        row.state = "pending"
    elif mode == "publisher":
        src = dict(qid=row.qid, version=version, credit=_field(decision, "credit"),
                   image=_field(decision, "image", 2048), url=_field(decision, "url", 2048),
                   rights_status="publisher", sha256=digest)
        if not _safe_url(src["image"]) or not _safe_url(src["url"]):
            raise ValueError("原图链接无效")
        pair = (urlsplit(src["url"]).hostname, urlsplit(src["image"]).hostname)
        if pair not in _publisher_pairs():
            row.candidate, row.state = src, "unregistered"
            _stamp_visual_decision(row, decision, mode)
            return
        install_cover(entry, src)
        row.candidate, row.state = src, "approved"
    else:
        raise ValueError("未知的核图结论")
    _stamp_visual_decision(row, decision, mode)


def _stamp_visual_decision(row, decision, mode):
    """将视觉复核者和 UTC 时间写入该候选的不可变历史。"""
    from datetime import datetime, timezone

    reviewer = decision.get("reviewer")
    if not isinstance(reviewer, str) or not reviewer.strip():
        reviewer = os.getenv("MUSEUM_REVIEWER") or f"local-cli:{os.getenv('USER', 'operator')}"
    reviewer = " ".join(reviewer.split())[:160]
    audit = {"reviewer": reviewer, "reviewed_at": datetime.now(timezone.utc).isoformat(),
             "decision": str(mode)[:24], "note": row.note or ""}
    candidate = dict(row.candidate or {})
    history = candidate.get("visual_review_history")
    history = list(history) if isinstance(history, list) else []
    history.append(audit)
    candidate["visual_review_history"] = history[-20:]
    row.candidate = candidate


def _inbox(limit):
    """按批次输出待核图像。失败或缺图的旧条目下周重试，避免反复交给模型。"""
    rows = CoverReview.query.filter(CoverReview.state.in_(("inspect", "missing"))).order_by(
        CoverReview.week, CoverReview.slug)
    result = []
    for row in rows:
        entry = db.session.get(Entry, row.slug)
        if not entry or not eligible(entry) or entry.details.get("qid") != row.qid:
            continue
        result.append(dict(slug=row.slug, qid=row.qid, digest=row.digest(),
                           name=entry.names.get("en") or next(iter(entry.names.values())),
                           zh=entry.names.get("zh"), candidate=row.candidate))
        if len(result) >= limit:
            break
    return result


@click.command("weekly-covers")
@click.option("--apply", is_flag=True, help="从标准输入接收一组带指纹的核图结果")
@click.option("--status", is_flag=True, help="只读查看封面状态")
@with_appcontext
def cover_command(apply, status):
    """独立于每周文字初审的找图、核图与展示，不更改展页及创作权限。"""
    if status:
        counts = db.session.query(CoverReview.state, db.func.count()).group_by(CoverReview.state).all()
        click.echo(json.dumps(dict(counts)))
        return
    inbox = _inbox(LIMIT)
    if not apply:
        click.echo(json.dumps(inbox, ensure_ascii=False))
        return
    allowed = {item["slug"] for item in inbox}
    try:
        decisions = json.loads(sys.stdin.read(65537))
        if not isinstance(decisions, list) or not 1 <= len(decisions) <= LIMIT:
            raise ValueError("核图批次数量不符")
        result = {}
        for decision in decisions:
            slug = decision["slug"]
            allowed.remove(slug)
            entry = db.session.get(Entry, slug, populate_existing=True, with_for_update=True)
            row = db.session.get(CoverReview, slug, populate_existing=True, with_for_update=True)
            _apply(row, entry, decision)
            result[slug] = row.state
        db.session.commit()
    except (ValueError, TypeError, KeyError, AttributeError, OSError, requests.RequestException,
            Image.DecompressionBombError) as exc:
        db.session.rollback()
        raise click.ClickException("核验失败，未写入该批图片，请复查原页、指纹与候选状态") from exc
    click.echo(json.dumps(result))


def retry_covers(week, current):
    """即使上周文字稿已经送审，仍会为缺图档案单独补查，不消耗文字额度。"""
    from .reference_leads import find_leads
    rows = CoverReview.query.filter(CoverReview.week < week,
                                   CoverReview.state.in_(("deferred", "missing"))).order_by(CoverReview.week).limit(3)
    retried = []
    for row in rows:
        if row.slug in current:
            continue
        entry = db.session.get(Entry, row.slug)
        if not entry or not eligible(entry) or entry.details.get("qid") != row.qid:
            continue
        item = {"qid": row.qid, "kind": entry.kind, "names": entry.names,
                "titles": entry.details.get("article_titles", {})}
        collect_cover(entry, item, find_leads(item), week)
        retried.append(row.slug)
    return retried
