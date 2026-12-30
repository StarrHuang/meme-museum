"""多源文化榜单、公开证据队列与低成本图源巡检。"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
from html.parser import HTMLParser
import ipaddress
import json
import os
import re
from urllib.parse import parse_qsl, quote, urlsplit

import click
import requests
from flask import Blueprint, abort, current_app, flash, g, redirect, request, url_for
from flask.cli import with_appcontext
from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

from . import LOCALES
from .models import Entry, User, db, now

bp = Blueprint("radar", __name__)
BOARD_KEYS = ("global", "rising", "memes", "classic")
FREE_HTTP_CALLS_PER_UTC_DAY = 48
MAX_IMAGE_BYTES = 4_000_000
HEADERS = {"User-Agent": "MemeMuseum/1.0 (https://trends-world.com/memes/; weekly image audit)"}
METRIC_KINDS = {"public-dissemination", "meme-dissemination"}
_SCHEMA_EVENTS_REGISTERED = False


class RadarJob(db.Model):
    """保存可恢复的运营工作项及其去重键。"""

    __tablename__ = "radar_jobs"
    id = db.Column(db.Integer, primary_key=True)
    kind = db.Column(db.String(40), nullable=False, index=True)
    status = db.Column(db.String(20), nullable=False, default="queued", index=True)
    dedupe_key = db.Column(db.String(240), unique=True, nullable=False)
    payload = db.Column(db.JSON, nullable=False, default=dict)
    result = db.Column(db.JSON)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)
    due_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now, index=True)
    started_at = db.Column(db.DateTime(timezone=True))
    completed_at = db.Column(db.DateTime(timezone=True))


class RadarCall(db.Model):
    """记录外部调用额度、结果与零付费支出。"""

    __tablename__ = "radar_calls"
    id = db.Column(db.Integer, primary_key=True)
    job_id = db.Column(db.Integer, db.ForeignKey("radar_jobs.id"), index=True)
    operation = db.Column(db.String(60), nullable=False, index=True)
    provider = db.Column(db.String(80), nullable=False)
    target_host = db.Column(db.String(255), nullable=False, default="")
    units = db.Column(db.Integer, nullable=False, default=1)
    cost_usd = db.Column(db.Float, nullable=False, default=0.0)
    outcome = db.Column(db.String(24), nullable=False)
    detail = db.Column(db.JSON, nullable=False, default=dict)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now, index=True)


class RadarImageAudit(db.Model):
    """按角色和 UTC 周保存图源、指纹及公网分享图核查结果。"""

    __tablename__ = "radar_image_audits"
    id = db.Column(db.Integer, primary_key=True)
    slug = db.Column(db.String(160), db.ForeignKey("entry.slug"), nullable=False, index=True)
    week_start = db.Column(db.Date, nullable=False)
    checked_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)
    source_url = db.Column(db.Text, nullable=False)
    page_url = db.Column(db.Text, nullable=False)
    expected_sha256 = db.Column(db.String(64))
    actual_sha256 = db.Column(db.String(64))
    source_state = db.Column(db.String(24), nullable=False)
    public_state = db.Column(db.String(24), nullable=False)
    og_image = db.Column(db.Text)
    message = db.Column(db.String(500), nullable=False, default="")
    __table_args__ = (db.UniqueConstraint("slug", "week_start", name="uq_radar_image_week"),)


class RadarEvidence(db.Model):
    """接收并审核非维基公开来源的可比较观测。"""

    __tablename__ = "radar_evidence"
    id = db.Column(db.Integer, primary_key=True)
    slug = db.Column(db.String(160), db.ForeignKey("entry.slug"), nullable=False, index=True)
    source_kind = db.Column(db.String(32), nullable=False)
    source_host = db.Column(db.String(255), nullable=False, index=True)
    source_title = db.Column(db.String(240), nullable=False)
    source_url = db.Column(db.Text, nullable=False)
    metric_label = db.Column(db.String(120), nullable=False)
    scope = db.Column(db.String(120), nullable=False, default="global")
    observed_on = db.Column(db.Date, nullable=False, index=True)
    metric_value = db.Column(db.Float)
    rank_position = db.Column(db.Integer)
    note = db.Column(db.String(500), nullable=False, default="")
    digest = db.Column(db.String(64), unique=True, nullable=False)
    status = db.Column(db.String(16), nullable=False, default="pending", index=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    reviewed_at = db.Column(db.DateTime(timezone=True))
    review_note = db.Column(db.String(500), nullable=False, default="")


class VisualReviewAudit(db.Model):
    """为每次封面视觉判断保留操作者、时间和候选指纹。"""

    __tablename__ = "visual_review_audits"
    id = db.Column(db.Integer, primary_key=True)
    slug = db.Column(db.String(160), db.ForeignKey("entry.slug"), nullable=False, index=True)
    qid = db.Column(db.String(30), nullable=False)
    reviewer_identity = db.Column(db.String(160), nullable=False)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    reviewed_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)
    decision = db.Column(db.String(24), nullable=False)
    candidate_sha256 = db.Column(db.String(64))
    note = db.Column(db.String(500), nullable=False, default="")


class RadarRankingSnapshot(db.Model):
    """保存不可变的已发布周榜、输入指纹和统计口径版本。"""

    __tablename__ = "radar_ranking_snapshots"
    board = db.Column(db.String(20), primary_key=True)
    week_start = db.Column(db.Date, primary_key=True)
    published_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)
    method_version = db.Column(db.String(40), nullable=False)
    input_digest = db.Column(db.String(64), nullable=False)
    result = db.Column(db.JSON, nullable=False)


class _OpenGraphParser(HTMLParser):
    """仅提取公开页面中的 Open Graph 图片地址。"""

    def __init__(self):
        """初始化图片地址收集器。"""
        super().__init__(convert_charrefs=True)
        self.images = []

    def handle_starttag(self, tag, attrs):
        """收集 og:image 与 og:image:secure_url 标签。"""
        if tag.lower() != "meta":
            return
        values = {key.lower(): value for key, value in attrs if key and value}
        if values.get("property", "").lower() in {"og:image", "og:image:secure_url"}:
            self.images.append(values.get("content", "").strip())


def _audit_identity(candidate, reviewed_by=None):
    """返回可审计的后台账号标识，不写入个人凭据。"""
    if reviewed_by:
        return f"user:{reviewed_by}"
    data = candidate if isinstance(candidate, dict) else {}
    history = data.get("visual_review_history")
    prior = history[-1] if isinstance(history, list) and history else data.get("visual_review_audit") or {}
    explicit = prior.get("reviewer") if isinstance(prior, dict) else None
    return str(explicit or os.getenv("MUSEUM_REVIEWER") or f"local-cli:{os.getenv('USER', 'operator')}")[:160]


def _record_cover_review(session, row):
    """当封面审核状态变化时写入不可变审计记录。"""
    if row.__class__.__name__ != "CoverReview":
        return
    state_change = inspect(row).attrs.state.history.has_changes()
    candidate_change = inspect(row).attrs.candidate.history.has_changes()
    if not (state_change or candidate_change):
        return
    candidate = row.candidate if isinstance(row.candidate, dict) else {}
    history = candidate.get("visual_review_history")
    proof = history[-1] if isinstance(history, list) and history else {}
    reviewer_id = row.reviewed_by
    proof_time = proof.get("reviewed_at") if isinstance(proof, dict) else None
    try:
        reviewed_at = now() if reviewer_id else (datetime.fromisoformat(proof_time) if proof_time else now())
    except (TypeError, ValueError):
        reviewed_at = now()
    if reviewed_at.tzinfo is None:
        reviewed_at = reviewed_at.replace(tzinfo=timezone.utc)
    decision = row.state if reviewer_id else ((proof.get("decision") if isinstance(proof, dict) else None) or row.state)
    note = row.note or ((proof.get("note") if isinstance(proof, dict) else None) or "")
    candidate_sha = candidate.get("sha256") or candidate.get("reviewed_media_sha256")
    session.add(VisualReviewAudit(slug=row.slug, qid=row.qid,
        reviewer_identity=_audit_identity(candidate, reviewer_id), reviewed_by=reviewer_id,
        reviewed_at=reviewed_at, decision=str(decision)[:24],
        candidate_sha256=candidate_sha if isinstance(candidate_sha, str) and re.fullmatch(r"[a-f0-9]{64}", candidate_sha) else None,
        note=str(note)[:500]))


def _register_visual_review_audit():
    """注册一次封面复审事件监听器。"""
    global _SCHEMA_EVENTS_REGISTERED
    if _SCHEMA_EVENTS_REGISTERED:
        return
    from .cover_queue import CoverReview

    @event.listens_for(Session, "before_flush")
    def _capture_cover_reviews(session, flush_context, instances):
        """写入修改前可读取的复审身份和时间。"""
        for row in list(session.dirty):
            if isinstance(row, CoverReview):
                _record_cover_review(session, row)

    _SCHEMA_EVENTS_REGISTERED = True


def enqueue_job(kind, payload, dedupe_key, *, due_at=None):
    """按幂等键排入一项可恢复的后台任务。"""
    row = RadarJob.query.filter_by(dedupe_key=dedupe_key).first()
    if row:
        return row, False
    row = RadarJob(kind=kind, status="queued", dedupe_key=dedupe_key,
                   payload=payload or {}, due_at=due_at or now())
    db.session.add(row)
    db.session.flush()
    return row, True


def _log_call(job, operation, provider, url, outcome, *, units=1, detail=None):
    """写入免费外部调用账本，只保存主机名与无敏感摘要。"""
    host = urlsplit(url or "").hostname or ""
    db.session.add(RadarCall(job_id=job.id if job else None, operation=operation,
        provider=provider, target_host=host[:255], units=max(0, int(units)), cost_usd=0.0,
        outcome=outcome[:24], detail=detail or {}))


def _utc_week(day=None):
    """返回当前 UTC 日期所在周的周一。"""
    day = day or datetime.now(timezone.utc).date()
    return day - timedelta(days=day.weekday())


def ensure_weekly_image_jobs(day=None):
    """为所有有主图的公开档案建立每周一次的图源巡检任务。"""
    week = _utc_week(day)
    created = 0
    for entry in Entry.query.filter(Entry.status.in_(("basic", "published"))).all():
        hero = (entry.details or {}).get("catalog_hero") or {}
        if not hero.get("src"):
            continue
        _row, inserted = enqueue_job("image_audit", {"slug": entry.slug, "week_start": week.isoformat()},
                                     f"image-audit:{week.isoformat()}:{entry.slug}")
        created += int(inserted)
    return created


def _source_url(src):
    """仅为馆藏许可清单中的图源生成巡检地址。"""
    if not isinstance(src, str) or not src:
        return ""
    if src.startswith("/memes/") and not src.startswith("//"):
        return current_app.config["PUBLIC_ORIGIN"].rstrip("/") + src
    try:
        parts = urlsplit(src)
        if (parts.scheme != "https" or not parts.hostname or parts.username or parts.password
                or parts.port not in (None, 443)):
            return ""
        host = parts.hostname.lower().rstrip(".")
    except ValueError:
        return ""
    from .creator_intake import approved_image
    if approved_image(src):
        return src
    allowed = _approved_image_hosts()
    if host in ("zukan.pokemon.co.jp","www.southparkshop.com","www.paramountplus.com","haikyu.jp","frieren-anime.jp","www.tv-tokyo.co.jp","thespastudios.com","ddlc.plus","gkids.com","kasaneteto.jp","i.kym-cdn.com","burst.beyblade.com","www.marvelrivals.com","www.smashbros.com","swebtoon-phinf.pstatic.net","piapro.net","cmsapi-frontend.naruto-official.com","memestand.com","cdn.shopify.com"):
        from .intake import IMAGE
        return src if IMAGE.fullmatch(src) and '..' not in src else ""
    if host == "i.ytimg.com":
        from .collections import youtube_cover_id
        return src if youtube_cover_id(src) else ""
    return src if host in allowed else ""


def _approved_image_hosts():
    """只从馆藏封面、已核版次及运维许可配置生成图源域名白名单。"""
    from .visual_proof import trusted_hosts
    hosts = trusted_hosts()
    from .covers import editions as cover_editions
    from .editions import catalogue as verified_editions
    from .cover_queue import _publisher_pairs

    for item in cover_editions().values():
        try:
            host = urlsplit(item["hero"]["src"]).hostname
            if host:
                hosts.add(host.lower())
        except (KeyError, TypeError, ValueError):
            continue
    for item in verified_editions():
        try:
            host = urlsplit(item["src"]).hostname
            if host:
                hosts.add(host.lower())
        except (KeyError, TypeError, ValueError):
            continue
    for _site, image_host in _publisher_pairs():
        if image_host:
            hosts.add(image_host.lower())
    return hosts


def _safe_public_url(value):
    """只接受无凭据、无内网 IP 和无疑似令牌参数的公开 HTTPS 链接。"""
    if not isinstance(value, str) or not 1 <= len(value) <= 2048:
        return None
    try:
        parts = urlsplit(value.strip())
        port = parts.port
    except ValueError:
        return None
    if (parts.scheme != "https" or not parts.hostname or parts.username or parts.password
            or parts.fragment or port not in (None, 443)):
        return None
    host = parts.hostname.lower().rstrip(".")
    if host in {"localhost", "localhost.localdomain"} or host.endswith((".local", ".internal", ".test", ".localhost")):
        return None
    try:
        ip = ipaddress.ip_address(host)
        if not ip.is_global:
            return None
    except ValueError:
        if not re.fullmatch(r"[a-z0-9.-]+", host) or "." not in host:
            return None
    for key, _value in parse_qsl(parts.query, keep_blank_values=True):
        if re.search(r"token|secret|password|passwd|api.?key|signature|auth", key, re.I):
            return None
    return value.strip()


def _read_response(response, limit):
    """限制下载尺寸并返回字节与内容类型。"""
    length = response.headers.get("Content-Length", "")
    if length.isdecimal() and int(length) > limit:
        raise ValueError("response_too_large")
    chunks, total = [], 0
    for chunk in response.iter_content(64 * 1024):
        if not chunk:
            continue
        total += len(chunk)
        if total > limit:
            raise ValueError("response_too_large")
        chunks.append(chunk)
    return b"".join(chunks), response.headers.get("Content-Type", "").split(";", 1)[0].lower()


def _get_image_hash(job, url):
    """获取主图原字节并记录一次免费来源调用。"""
    response = None
    try:
        response = requests.get(url, headers=HEADERS, timeout=10, allow_redirects=False, stream=True)
        if response.status_code != 200:
            _log_call(job, "image_source_check", "public-image", url, f"http_{response.status_code}")
            return None, "unavailable", f"HTTP {response.status_code}"
        raw, mime = _read_response(response, MAX_IMAGE_BYTES)
        if not mime.startswith("image/") or not raw:
            _log_call(job, "image_source_check", "public-image", url, "invalid_content")
            return None, "invalid", "返回内容不是图片"
        digest = sha256(raw).hexdigest()
        slug = (job.payload or {}).get("slug") if job else None
        entry = db.session.get(Entry, slug) if slug else None
        hero = ((entry.details or {}).get("catalog_hero") or {}) if entry else {}
        if hero.get("src") == url and hero.get("reviewed_media_sha256") == digest:
            from .similarity import enroll_verified
            enroll_verified(slug, url, digest, raw)
        _log_call(job, "image_source_check", "public-image", url, "ok", detail={"bytes": len(raw), "mime": mime})
        return digest, "ok", ""
    except (requests.RequestException, ValueError, OSError) as exc:
        _log_call(job, "image_source_check", "public-image", url, "error", detail={"error": type(exc).__name__})
        return None, "error", str(exc)[:200]
    finally:
        if response is not None:
            response.close()


def _get_public_og(job, page_url, expected_image):
    """获取公开档案 HTML 并核对其 Open Graph 图片地址。"""
    response = None
    try:
        response = requests.get(page_url, headers=HEADERS, timeout=10, allow_redirects=False,
                               stream=True, params=None)
        if response.status_code != 200:
            _log_call(job, "public_og_check", "museum-public-site", page_url, f"http_{response.status_code}")
            return None, "unavailable", f"HTTP {response.status_code}"
        raw, mime = _read_response(response, 1_500_000)
        if mime not in {"text/html", "application/xhtml+xml"}:
            _log_call(job, "public_og_check", "museum-public-site", page_url, "invalid_content")
            return None, "invalid", "公开页未返回 HTML"
        parser = _OpenGraphParser()
        parser.feed(raw.decode("utf-8", "replace"))
        found = next((item for item in parser.images if item), None)
        expected_parts, found_parts = urlsplit(expected_image), urlsplit(found or "")
        matches = bool(found and (found == expected_image or
            (found_parts.scheme == expected_parts.scheme and found_parts.netloc == expected_parts.netloc and
             found_parts.path == expected_parts.path)))
        state = "match" if matches else "mismatch"
        _log_call(job, "public_og_check", "museum-public-site", page_url, state,
                  detail={"og_present": bool(found), "matches": matches})
        return found, state, "" if matches else "公网 og:image 与档案主图不一致"
    except (requests.RequestException, ValueError, OSError) as exc:
        _log_call(job, "public_og_check", "museum-public-site", page_url, "error", detail={"error": type(exc).__name__})
        return None, "error", str(exc)[:200]
    finally:
        if response is not None:
            response.close()


def audit_image_job(job):
    """检查一张公开主图的可用性、SHA-256 与公网 og:image。"""
    slug = (job.payload or {}).get("slug")
    week = date.fromisoformat((job.payload or {}).get("week_start", _utc_week().isoformat()))
    entry = db.session.get(Entry, slug)
    if not entry or entry.status not in ("basic", "published"):
        return {"state": "entry_unavailable", "slug": slug}
    hero = (entry.details or {}).get("catalog_hero") or {}
    src = _source_url(hero.get("src"))
    origin = current_app.config["PUBLIC_ORIGIN"].rstrip("/")
    page_url = f"{origin}/memes/en/wiki/{quote(entry.slug, safe='-')}/"
    if not src:
        source_state, actual, message = "unsupported_source", None, "主图地址不是受支持的公开 HTTPS 或馆内路径"
    else:
        actual, source_state, message = _get_image_hash(job, src)
    expected = hero.get("reviewed_media_sha256")
    if expected and (not isinstance(expected, str) or not re.fullmatch(r"[a-f0-9]{64}", expected)):
        expected = None
        source_state = "invalid_fingerprint"
        message = "馆藏指纹字段格式错误"
    elif expected and actual and expected != actual:
        source_state = "fingerprint_mismatch"
        message = "图源字节指纹与已审核版本不一致"
    elif not expected and source_state == "ok":
        source_state = "unfingerprinted"
        message = "馆藏没有已审核 SHA-256，已检查可用性但无法复核指纹"
    found, public_state, public_message = _get_public_og(job, page_url, src) if src else (None, "skipped", "无法生成图源地址")
    audit = db.session.query(RadarImageAudit).filter_by(slug=entry.slug, week_start=week).first()
    if audit is None:
        audit = RadarImageAudit(slug=entry.slug, week_start=week, source_url=src or str(hero.get("src", "")), page_url=page_url)
        db.session.add(audit)
    audit.checked_at, audit.source_url, audit.page_url = now(), src or str(hero.get("src", "")), page_url
    audit.expected_sha256, audit.actual_sha256 = expected, actual
    audit.source_state, audit.public_state, audit.og_image = source_state, public_state, found
    audit.message = "; ".join(item for item in (message, public_message) if item)[:500]
    failure = source_state not in {"ok"} or public_state != "match"
    if failure:
        backfill, inserted = enqueue_job("cover_backfill", {"slug": entry.slug, "week_start": week.isoformat(),
                    "reason": audit.message or source_state}, f"cover-backfill:{week.isoformat()}:{entry.slug}")
        if inserted:
            backfill.status = "pending_review"
            backfill.result = {"state": "human_replacement_needed", "reason": audit.message or source_state}
    return {"slug": entry.slug, "week_start": week.isoformat(), "source_state": source_state,
            "public_state": public_state, "failure": failure, "message": audit.message}


def _image_http_used(midnight):
    """图源巡检按天计数，独立源热榜采集另有周预算。执行与状态使用同一口径。"""
    return db.session.query(db.func.coalesce(db.func.sum(RadarCall.units), 0)).filter(
        RadarCall.created_at >= midnight, RadarCall.cost_usd == 0.0,
        RadarCall.operation != "signal_capture").scalar() or 0


def run_due_jobs(*, max_jobs=24, http_budget=None):
    """按每日免费请求上限推进队列，失败项保留结果供人工复核。"""
    day = datetime.now(timezone.utc).date()
    midnight = datetime.combine(day, time.min, tzinfo=timezone.utc)
    used = _image_http_used(midnight)
    remaining = max(0, min(FREE_HTTP_CALLS_PER_UTC_DAY - int(used),
                           FREE_HTTP_CALLS_PER_UTC_DAY if http_budget is None else int(http_budget)))
    now_utc = datetime.now(timezone.utc)
    jobs = RadarJob.query.filter_by(status="queued").filter(RadarJob.due_at <= now_utc).order_by(
        RadarJob.due_at, RadarJob.id).limit(max(0, int(max_jobs))).all()
    completed = failed = processed = spent = 0
    for job in jobs:
        # 图像核查需要预留一次图源和一次公网页面请求。
        required = 2 if job.kind == "image_audit" else 0
        if required > remaining:
            break
        job.status, job.started_at, job.attempts = "running", now_utc, job.attempts + 1
        try:
            if job.kind == "image_audit":
                result = audit_image_job(job)
            else:
                job.status = "pending_review"
                job.result = {"state": "awaiting_human_review", "kind": job.kind}
                processed += 1
                continue
            job.result = result
            job.status = "done"
            job.completed_at = now()
            processed += 1
            completed += int(not result.get("failure"))
            failed += int(result.get("failure"))
            calls = db.session.query(db.func.coalesce(db.func.sum(RadarCall.units), 0)).filter_by(job_id=job.id).scalar() or 0
            spent += int(calls)
            remaining -= int(calls)
        except Exception as exc:
            job.status = "queued" if job.attempts < 3 else "failed"
            job.result = {"error": type(exc).__name__}
            job.completed_at = now() if job.status == "failed" else None
            failed += int(job.status == "failed")
            db.session.rollback()
            # 恢复其他任务前保持已完成请求账本。
            continue
        db.session.commit()
    return {"queued_seen": len(jobs), "processed": processed, "passed": completed,
            "needs_attention": failed, "http_calls": spent, "http_budget_remaining": remaining}


def run_maintenance(day=None):
    """排入并执行图源巡检；每个 UTC 周另采一批公开热度信号。"""
    created = ensure_weekly_image_jobs(day)
    report = run_due_jobs()
    from .signals import capture_external_signals
    signal_capture = capture_external_signals()
    published = publish_weekly_rankings()
    db.session.commit()
    return {"created": created, "ranking_snapshots_published": published,
            "external_signals": signal_capture, **report}


def _percentiles(values, *, higher_is_better=True):
    """把同一来源内的实测值转换为可解释的百分位分。"""
    keys = sorted(values, key=lambda key: ((-values[key]) if higher_is_better else values[key], key))
    if len(keys) < 2:
        return {}
    result, index = {}, 0
    while index < len(keys):
        end = index + 1
        while end < len(keys) and values[keys[end]] == values[keys[index]]:
            end += 1
        average_rank = (index + end - 1) / 2
        score = 100.0 * (len(keys) - average_rank - 1) / (len(keys) - 1)
        for slug in keys[index:end]:
            result[slug] = score
        index = end
    return result


def _wiki_family(rows):
    """按同一周的跨语言版阅读量构造 Wikimedia 来源信号。"""
    values = {row["slug"]: float(row["views"]) for row in rows}
    return _percentiles(values), {row["slug"]: row.get("sources", []) for row in rows}, len(values)


def _regional_family(week_start):
    """只合并已入库的真实地区热词排名，不把缺失地区填零。"""
    from .regions import RegionDay

    start = date.fromisoformat(week_start) if isinstance(week_start, str) else week_start
    if not start:
        return {}, {}, 0
    days = RegionDay.query.filter(RegionDay.day >= start, RegionDay.day < start + timedelta(days=7)).all()
    cohorts, source_by_slug = [], defaultdict(list)
    for day_row in days:
        positions = {}
        for item in day_row.items or []:
            slug, position = item.get("slug"), item.get("position")
            if isinstance(slug, str) and type(position) is int and position > 0:
                positions[slug] = min(position, positions.get(slug, position))
        if len(positions) < 2:
            continue
        normalized = _percentiles(positions, higher_is_better=False)
        cohorts.append(normalized)
        source = f"https://trends.google.com/trending/rss?geo={day_row.region}"
        for slug in normalized:
            source_by_slug[slug].append(source)
    totals, counts, position_totals = defaultdict(float), Counter(), defaultdict(float)
    for group in cohorts:
        for slug, score in group.items():
            totals[slug] += score
            counts[slug] += 1
    for day_row in days:
        positions = {}
        for item in day_row.items or []:
            slug, position = item.get("slug"), item.get("position")
            if isinstance(slug, str) and type(position) is int and position > 0:
                positions[slug] = min(position, positions.get(slug, position))
        if len(positions) >= 2:
            for slug, position in positions.items():
                position_totals[slug] += position
    scores = {slug: totals[slug] / counts[slug] for slug in totals}
    average_positions = {slug: position_totals[slug] / counts[slug] for slug in counts}
    return scores, dict(source_by_slug), len(cohorts), average_positions


def _evidence_dimensions(week_start, week_end):
    """按传播类别和同来源指标分组公开证据，避免跨量纲直接比较。"""
    rows = RadarEvidence.query.filter_by(status="approved").filter(
        RadarEvidence.observed_on >= week_start, RadarEvidence.observed_on <= week_end).all()
    cohorts = defaultdict(list)
    for row in rows:
        key = (row.source_kind, row.source_host, row.metric_label.casefold(), row.scope.casefold(), row.observed_on)
        cohorts[key].append(row)
    totals = {"public-dissemination": defaultdict(float), "meme-dissemination": defaultdict(float)}
    counts = {"public-dissemination": Counter(), "meme-dissemination": Counter()}
    refs = {"public-dissemination": defaultdict(list), "meme-dissemination": defaultdict(list)}
    hosts = {"public-dissemination": defaultdict(set), "meme-dissemination": defaultdict(set)}
    usable = Counter()
    raw = {"public-dissemination": defaultdict(list), "meme-dissemination": defaultdict(list)}
    for members in cohorts.values():
        source_kind = members[0].source_kind
        if source_kind not in totals:
            continue
        # 同一档案在一个来源组内只保留首条，以免重复补录抬分。
        distinct = {}
        for row in sorted(members, key=lambda item: (item.slug, item.id)):
            distinct.setdefault(row.slug, row)
        if len(distinct) < 2:
            continue
        values = {slug: (float(row.rank_position) if row.rank_position is not None else -float(row.metric_value or 0))
                  for slug, row in distinct.items()}
        scores = _percentiles(values, higher_is_better=False)
        usable[source_kind] += 1
        for slug, score in scores.items():
            totals[source_kind][slug] += score
            counts[source_kind][slug] += 1
            refs[source_kind][slug].append(distinct[slug].source_url)
            hosts[source_kind][slug].add(distinct[slug].source_host)
            record = distinct[slug]
            raw[source_kind][slug].append({"evidence_id": record.id, "source_host": record.source_host,
                "source_url": record.source_url, "metric_label": record.metric_label, "scope": record.scope,
                "observed_on": record.observed_on.isoformat(), "metric_value": record.metric_value,
                "rank_position": record.rank_position})
    return ({kind: {slug: totals[kind][slug] / counts[kind][slug] for slug in totals[kind]}
             for kind in totals},
            {kind: dict(refs[kind]) for kind in refs},
            {kind: dict(hosts[kind]) for kind in hosts}, dict(usable),
            {kind: dict(raw[kind]) for kind in raw})


def _derived_wiki_dimensions(rows, week_start):
    """从同一维基数据计算增长和跨语言覆盖代理，不冒充独立来源。"""
    from .trends import Trend

    growth_values = {row["slug"]: float(row["change_pct"]) for row in rows if row.get("change_pct") is not None}
    growth_scores = _percentiles(growth_values)
    edition_counts = Counter()
    if week_start:
        observed_locales = defaultdict(set)
        for trend in Trend.query.filter_by(region="global", week_start=week_start).all():
            observed_locales[trend.slug].add(trend.locale)
        edition_counts = Counter({slug: len(locales) for slug, locales in observed_locales.items()})
    cross_scores = _percentiles({slug: float(count) for slug, count in edition_counts.items()})
    refs = {row["slug"]: row.get("sources", []) for row in rows}
    return growth_scores, cross_scores, dict(edition_counts), refs


def _latest_week(week=None):
    """选择真实存在的最新期次，显式拒绝未来或不存在的期次。"""
    from .trends import available_weeks

    periods = available_weeks("global", "all")
    if not periods:
        return None, periods
    available = {row["week_start"] for row in periods}
    chosen = week or periods[0]["week_start"]
    if chosen not in available:
        abort(404)
    return date.fromisoformat(chosen), periods


def _entries(slugs):
    """只返回允许公开的馆藏档案。"""
    if not slugs:
        return {}
    rows = Entry.query.filter(Entry.slug.in_(set(slugs)), Entry.status.in_(("basic", "published"))).all()
    return {row.slug: row for row in rows}


def _snapshot_payload(data):
    """去除 ORM 对象并保留可复算快照内容。"""
    result = {key: value for key, value in data.items() if key != "entries"}
    result["rows"] = [{**row, "rank": row.get("rank", index)} for index, row in enumerate(result.get("rows", []), 1)]
    return result


def publish_weekly_rankings():
    """对已经结束的观测周各发布一次榜单快照，后续补证不改历史。"""
    from .trends import available_weeks

    today = datetime.now(timezone.utc).date()
    periods = available_weeks("global", "all")
    published = 0
    for period in reversed(periods):
        start, end = date.fromisoformat(period["week_start"]), date.fromisoformat(period["week_end"])
        if end >= today:
            continue
        for board in BOARD_KEYS:
            if RadarRankingSnapshot.query.filter_by(board=board, week_start=start).first():
                continue
            data = _ranking_data(board, start.isoformat())
            payload = _snapshot_payload(data)
            encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
            db.session.add(RadarRankingSnapshot(board=board, week_start=start, published_at=now(),
                method_version=data.get("method_version", "rank-six-dimensions-v1"),
                input_digest=sha256(encoded.encode()).hexdigest(), result=payload))
            published += 1
        if published:
            db.session.commit()
    return published


def equivalent_week(board, data):
    """核实本期只使用阅读量且每一名的档案与数值均相同，才与同语言周榜共用规范网址。"""
    if board != 'global' or not data.get('fallback') or not data.get('week_start') or not data.get('rows'):
        return None
    from .trends import weekly_rankings
    from .public import public_entries
    week = str(data['week_start'])
    results = weekly_rankings(week_start=week)['rankings']
    public = {slug for slug, in public_entries().with_entities(Entry.slug)}
    frozen = [(row['slug'],row.get('value')) for row in data['rows'] if row['slug'] in public]
    expected = [(row['slug'],row['views']) for row in results if row['slug'] in public]
    if frozen and frozen == expected:
        return week
    return None


def _published_ranking_data(board, week_arg=None):
    """优先读取冻结榜单；尚无快照时返回不索引的实时预览。"""
    week, periods = _latest_week(week_arg)
    if week:
        snapshot = db.session.get(RadarRankingSnapshot, (board, week))
        if snapshot:
            data = dict(snapshot.result)
            entries = _entries(row["slug"] for row in data.get("rows", []))
            data["rows"] = [row for row in data.get("rows", []) if row.get("slug") in entries]
            data["entries"] = entries
            data["periods"] = periods
            data["published"] = True
            data["published_at"] = snapshot.published_at.isoformat() if snapshot.published_at else None
            return data
    data = _ranking_data(board, week_arg)
    visible = _entries(row["slug"] for row in data.get("rows", []))
    data["rows"] = [row for row in data.get("rows", []) if row.get("slug") in visible]
    data["entries"] = visible
    data["published"] = False
    data["published_at"] = None
    return data


def _ranking_data(board, week_arg=None):
    """依照可复算口径生成四种榜单，并返回真实回退状态。"""
    from .trends import weekly_rankings, available_weeks, Trend

    week, periods = _latest_week(week_arg)
    entries_all = Entry.query.filter(Entry.status.in_(("basic", "published"))).all()
    entries = {row.slug: row for row in entries_all}
    if board == "classic":
        cutoff = week or date.max
        history_rows = Trend.query.filter_by(region="global").filter(Trend.week_start <= cutoff).all()
        by_slug, refs = defaultdict(int), defaultdict(list)
        for item in history_rows:
            by_slug[item.slug] += item.views
            refs[item.slug].append(item.source_url)
        rows = [{"slug": slug, "value": count, "display_value": f"{count:,}", "metric_label": "all observed weekly views",
                 "change_pct": None, "sources": list(dict.fromkeys(refs[slug]))}
                for slug, count in sorted(by_slug.items(), key=lambda pair: (-pair[1], pair[0])) if slug in entries]
        actual_weeks = sorted({item.week_start for item in history_rows})
        return {"rows": rows, "entries": entries, "week_start": actual_weeks[0].isoformat() if actual_weeks else None,
                "week_end": actual_weeks[-1].isoformat() if actual_weeks else None,
                "fallback": len(actual_weeks) < 2, "fallback_reason": "馆藏历史目前只有一期，暂按单期实测阅读量排序。" if len(actual_weeks) < 2 else "",
                "coverage_stats": {"entries": len(by_slug), "weeks": len(actual_weeks)},
                "coverage": f"{len(by_slug)} 个有记录档案；{len(actual_weeks)} 个已发布周次；未观测周不补零。",
                "method": "按所选截止周内每条已保存的完整 UTC 周阅读量求和；只覆盖当前留存期次。",
                "periods": periods, "indexable": bool(rows)}

    chosen = week.isoformat() if week else None
    result = weekly_rankings(region="global", locale="all", week_start=chosen)
    latest_rows = [row for row in result["rankings"] if row["slug"] in entries]
    start = date.fromisoformat(result["week_start"]) if result.get("week_start") else None
    end = date.fromisoformat(result["week_end"]) if result.get("week_end") else None
    fallback = False
    reason = ""

    if board == "rising":
        rising = [row for row in latest_rows if row.get("change_pct") is not None]
        if len(rising) < 2:
            fallback = True
            reason = "可比较的同条目连续两周数据少于两项；暂时回退到本期已验证的 Wikimedia 阅读量顺序。"
            source_rows = latest_rows
            for row in source_rows:
                row["value"] = row["views"]
                row["display_value"] = f"{row['views']:,}"
                row["metric_label"] = "weekly views · fallback"
        else:
            source_rows = sorted(rising, key=lambda row: (-row["change_pct"], -row["views"], row["slug"]))
            for row in source_rows:
                row["value"] = row["change_pct"]
                row["display_value"] = f"{row['change_pct']:+.1f}%"
                row["metric_label"] = "change from previous complete week"
        return {"rows": source_rows, "entries": entries, "week_start": result.get("week_start"),
                "week_end": result.get("week_end"), "fallback": fallback, "fallback_reason": reason,
                "coverage_stats": {"comparable": sum(row.get("previous_views") is not None for row in latest_rows), "items": len(latest_rows)},
                "coverage": f"{sum(row.get('previous_views') is not None for row in latest_rows)} / {len(latest_rows)} 条目有连续周基期；只比较已观测数据。",
                "method": "变化率=(本期跨语言版阅读量之和−上期之和)/上期之和；基期为零或缺测时不计算。",
                "periods": periods, "indexable": bool(source_rows)}

    if board == "memes":
        templates = [row for row in latest_rows if entries[row["slug"]].kind == "template"]
        if not templates:
            historical = defaultdict(int)
            source_map = defaultdict(list)
            for row in Trend.query.filter_by(region="global").all():
                entry = entries.get(row.slug)
                if entry and entry.kind == "template":
                    historical[row.slug] += row.views
                    source_map[row.slug].append(row.source_url)
            templates = [{"slug": slug, "views": count, "sources": list(dict.fromkeys(source_map[slug])),
                          "value": count, "display_value": f"{count:,}", "metric_label": "observed history · fallback",
                          "change_pct": None}
                         for slug, count in sorted(historical.items(), key=lambda item: (-item[1], item[0]))]
            fallback = True
            reason = "本期没有可核实模板阅读量；使用馆藏历史可用观测作回退，缺测未补零。"
        else:
            fallback = len(templates) < 2
            reason = "目前只有一个模板档案有本期观测；排序仅表示馆藏覆盖范围。" if fallback else ""
            for row in templates:
                row["value"] = row["views"]
                row["display_value"] = f"{row['views']:,}"
                row["metric_label"] = "Wikimedia weekly views"
        return {"rows": templates, "entries": entries, "week_start": result.get("week_start"),
                "week_end": result.get("week_end"), "fallback": fallback, "fallback_reason": reason,
                "coverage_stats": {"observed": len(templates), "catalog": sum(entry.kind == "template" for entry in entries.values())},
                "coverage": f"{len(templates)} 个模板档案有可用排序信号；当前馆藏模板总数 {sum(entry.kind == 'template' for entry in entries.values())}。",
                "method": "仅显示已登记为 template 的公开档案，按完整周跨语言版用户阅读量排序。",
                "periods": periods, "indexable": bool(templates)}

    wiki_scores, wiki_refs, wiki_count = _wiki_family(latest_rows)
    regional_scores, regional_refs, regional_cohorts, regional_positions = _regional_family(start)
    if start and end:
        evidence_scores, evidence_refs, evidence_hosts, evidence_cohorts, evidence_raw = _evidence_dimensions(start, end)
    else:
        evidence_scores, evidence_refs, evidence_hosts, evidence_cohorts, evidence_raw = ({}, {}, {}, {}, {})
    growth_scores, cross_scores, edition_counts, derived_refs = _derived_wiki_dimensions(latest_rows, start)
    weights = {"encyclopedia": 20, "search": 25, "public_dissemination": 20,
               "meme_dissemination": 15, "growth": 10, "cross_cultural": 10}
    dimensions = {
        "encyclopedia": (wiki_scores, wiki_refs, weights["encyclopedia"], "wikimedia"),
        "search": (regional_scores, regional_refs, weights["search"], "google-trends"),
        "public_dissemination": (evidence_scores.get("public-dissemination", {}),
            evidence_refs.get("public-dissemination", {}), weights["public_dissemination"], "public-evidence"),
        "meme_dissemination": (evidence_scores.get("meme-dissemination", {}),
            evidence_refs.get("meme-dissemination", {}), weights["meme_dissemination"], "meme-evidence"),
        "growth": (growth_scores, derived_refs, weights["growth"], "wikimedia"),
        "cross_cultural": (cross_scores, derived_refs, weights["cross_cultural"], "wikimedia"),
    }
    all_slugs = set().union(*(set(item[0]) for item in dimensions.values())) if dimensions else set()
    eligible_rows, row_sources, dimension_counts = [], defaultdict(set), Counter()
    for slug in all_slugs:
        present = {name: (scores[slug], refs.get(slug, []), weight, family)
                   for name, (scores, refs, weight, family) in dimensions.items() if slug in scores}
        families = set()
        for name, (_score, _refs, _weight, family) in present.items():
            if name in {"public_dissemination", "meme_dissemination"}:
                kind = "public-dissemination" if name == "public_dissemination" else "meme-dissemination"
                families.update(f"host:{host}" for host in evidence_hosts.get(kind, {}).get(slug, set()))
            else:
                families.add(family)
        if slug not in entries or len(families) < 2:
            continue
        total_weight = sum(item[2] for item in present.values())
        score = sum(item[0] * item[2] for item in present.values()) / total_weight
        sources = []
        signal_detail = {}
        for name, (percentile, source_list, _weight, family) in present.items():
            dimension_counts[name] += 1
            sources.extend(source_list)
            raw = None
            if name == "encyclopedia":
                source_row = next((item for item in latest_rows if item["slug"] == slug), {})
                raw = {"weekly_views": source_row.get("views"), "editions": len(source_row.get("editions", []))}
            elif name == "search":
                raw = {"average_rank_position": regional_positions.get(slug)}
            elif name in {"public_dissemination", "meme_dissemination"}:
                kind = "public-dissemination" if name == "public_dissemination" else "meme-dissemination"
                raw = evidence_raw.get(kind, {}).get(slug, [])
            elif name == "growth":
                source_row = next((item for item in latest_rows if item["slug"] == slug), {})
                raw = {"change_pct": source_row.get("change_pct"), "source_family": "Wikimedia-derived"}
            elif name == "cross_cultural":
                raw = {"observed_language_editions": edition_counts.get(slug, 0),
                       "proxy_only": True, "source_family": "Wikimedia-derived"}
            signal_detail[name] = {"percentile": round(percentile, 4), "weight": _weight,
                                   "source_family": family, "raw": raw}
        wiki_row = next((item for item in latest_rows if item["slug"] == slug), {})
        row_sources[slug].update(dict.fromkeys(sources))
        eligible_rows.append({"slug": slug, "value": score, "display_value": f"{score:.1f} / 100",
            "metric_label": "six-dimension weighted score", "change_pct": wiki_row.get("change_pct"),
            "views": wiki_row.get("views"), "sources": list(dict.fromkeys(sources)),
            "signals": signal_detail, "independent_families": sorted(families),
            "score_weight_total": total_weight})
    eligible_rows.sort(key=lambda item: (-item["value"], item["slug"]))
    fallback = len(eligible_rows) < 2
    reason = ""
    if fallback:
        reason = (f"当前仅 {len(eligible_rows)} 条档案同时具有至少两类独立来源；本期按原有 Wikimedia 周榜回退。"
                  "增长与跨语言覆盖来自维基阅读记录，只作为衍生维度，不计为独立来源。")
        rows = [{**item, "value": item["views"], "display_value": f"{item['views']:,}",
                 "metric_label": "Wikimedia weekly views · fallback",
                 "signals": {"encyclopedia": {"raw": {"weekly_views": item["views"]}}}}
                for item in latest_rows]
    else:
        rows = eligible_rows
    return {"rows": rows, "entries": entries, "week_start": result.get("week_start"),
            "week_end": result.get("week_end"), "fallback": fallback, "fallback_reason": reason,
            "coverage_stats": {"wikimedia": wiki_count, "search": regional_cohorts,
                "public": evidence_cohorts.get("public-dissemination", 0),
                "meme": evidence_cohorts.get("meme-dissemination", 0),
                "eligible_entries": len(eligible_rows), "families": sorted({family for row in eligible_rows for family in row["independent_families"]}),
                "dimension_entries": dict(dimension_counts), "tracked": len(latest_rows)},
            "coverage": "", "method": "", "periods": periods,
            "indexable": bool(rows), "method_version": "rank-six-dimensions-v1"}


def _local_evidence_form(lang):
    """渲染公开证据补录与已审核来源列表。"""
    from .public import page
    from .models import Entry

    entries = Entry.query.filter(Entry.status.in_(("basic", "published"))).order_by(Entry.slug).all()
    approved = RadarEvidence.query.filter_by(status="approved").order_by(
        RadarEvidence.observed_on.desc(), RadarEvidence.id.desc()).limit(30).all()
    title = _t(lang, "Add public evidence", "补录公开证据", "Añadir evidencia pública", "Adicionar evidência pública", "Ajouter une preuve publique", "公開資料を追加", "공개 근거 추가")
    desc = _t(lang, "Submit a public, non-Wikimedia source for moderator review.", "提交维基以外的公开来源，由审核员核验后纳入信号。", "Envía fuentes públicas ajenas a Wikimedia para revisión.", "Envie fontes públicas fora da Wikimedia para revisão.", "Soumettez une source publique hors Wikimedia pour vérification.", "Wikimedia以外の公開資料を提出できます。", "Wikimedia 외 공개 자료를 제출할 수 있습니다.")
    return page("radar_evidence.html", title, desc, index=False, entries=entries, evidence=approved,
                metric_kinds=sorted(METRIC_KINDS), metric_kind_labels={
                    "public-dissemination": _t(lang, "Public dissemination", "公开传播", "Difusión pública", "Difusão pública", "Diffusion publique", "公開拡散", "공개 확산"),
                    "meme-dissemination": _t(lang, "Meme dissemination", "Meme 传播", "Difusión de memes", "Difusão de memes", "Diffusion des mèmes", "ミーム拡散", "밈 확산")})


def _t(lang, en, zh, es, pt, fr, ja, ko):
    """按照七种馆藏语言返回对应界面文案。"""
    return dict(zip(LOCALES, (en, zh, es, pt, fr, ja, ko))).get(lang, en)


def _localized_method(lang, board):
    """为每个榜单返回七语可复核统计说明。"""
    methods = {
        "global": ("Six dimensions: encyclopedia 20%, search 25%, public dissemination 20%, meme dissemination 15%, growth 10%, and cross-cultural reach 10%. Each available dimension becomes a within-source 0–100 percentile; missing dimensions are omitted and available weights are rescaled. Every ranked entry needs at least two independent source families. Wikipedia-derived growth and language-edition coverage are proxies, not independent sources or reader geography. Otherwise the existing weekly chart is shown.",
                   "六个维度权重为：百科 20%、搜索 25%、公开传播 20%、Meme 传播 15%、增长 10%、跨文化覆盖 10%。有数据的维度分别换算为来源内 0–100 百分位；缺失维度不补零，按实际观测权重重新归一。每条综合榜记录至少要有两类独立来源。维基阅读衍生的增长和语言版覆盖只是代理指标，不算独立来源，也不代表读者所在地；来源不足时回退既有周榜。",
                   "Seis dimensiones: enciclopedia 20%, búsquedas 25%, difusión pública 20%, difusión de memes 15%, crecimiento 10% y alcance intercultural 10%. Cada dimensión disponible se convierte en percentil de 0 a 100; las ausencias se omiten y los pesos disponibles se normalizan. Cada ficha necesita dos fuentes independientes. El crecimiento y la cobertura lingüística derivados de Wikipedia son indicadores indirectos, no fuentes independientes ni ubicación de lectores. Si faltan fuentes, se muestra la lista semanal existente.",
                   "Seis dimensões: enciclopédia 20%, busca 25%, difusão pública 20%, difusão de memes 15%, crescimento 10% e alcance intercultural 10%. Cada dimensão disponível vira percentil de 0 a 100; dados ausentes são omitidos e os pesos disponíveis são normalizados. Cada ficha precisa de duas fontes independentes. Crescimento e cobertura linguística derivados da Wikipédia são indicadores indiretos, não fontes independentes nem localização dos leitores. Sem cobertura suficiente, mostramos a lista semanal existente.",
                   "Six dimensions : encyclopédie 20 %, recherche 25 %, diffusion publique 20 %, diffusion des mèmes 15 %, croissance 10 % et portée interculturelle 10 %. Chaque dimension disponible devient un percentile de 0 à 100 ; les absences sont omises et les pondérations disponibles sont normalisées. Chaque fiche doit avoir deux sources indépendantes. La croissance et la couverture linguistique dérivées de Wikipédia sont des indicateurs indirects, pas des sources indépendantes ni la localisation des lecteurs. Sinon, le classement hebdomadaire existant est affiché.",
                   "6つの指標：百科事典20%、検索25%、公開拡散20%、ミーム拡散15%、成長10%、異文化への広がり10%。各指標を出典内の0〜100パーセンタイルにし、欠測は除外して利用可能な重みを再調整します。各項目に独立した出典が2種類必要です。Wikipedia由来の成長と言語版数は代理指標であり、独立資料でも読者の所在地でもありません。条件不足時は既存の週間ランキングを表示します。",
                   "6개 차원: 백과사전 20%, 검색 25%, 공개 확산 20%, 밈 확산 15%, 성장 10%, 문화 간 확산 10%입니다. 각 이용 가능한 차원을 출처 내 0~100 백분위로 바꾸고 누락 차원은 제외해 가중치를 재조정합니다. 각 항목에는 독립 출처가 2개 필요합니다. 위키백과 기반 성장과 언어판 수는 대리지표이며 독립 출처나 독자 위치가 아닙니다. 조건이 부족하면 기존 주간 순위를 표시합니다."),
        "rising": ("Change = (current complete-week views − previous complete-week views) / previous complete-week views. A zero or missing baseline is not assigned a growth rate.",
                   "变化率=(本期完整周阅读量−上期完整周阅读量)/上期完整周阅读量。基期为零或缺测时不计算增长率。",
                   "Cambio = (visitas de la semana completa actual − semana anterior) / semana anterior. No se calcula con una base nula o ausente.",
                   "Variação = (visitas da semana completa atual − semana anterior) / semana anterior. Base zero ou ausente não gera taxa.",
                   "Variation = (consultations de la semaine complète − semaine précédente) / semaine précédente. Une base nulle ou absente n’est pas calculée.",
                   "変化率=(今週の完全な閲覧数−前週の閲覧数)/前週の閲覧数。基準がゼロまたは欠測の場合は算出しません。",
                   "변화율=(이번 완전 주간 조회수−이전 주간 조회수)/이전 주간 조회수입니다. 기준값이 0이거나 누락되면 계산하지 않습니다."),
        "memes": ("Only public archive records classified as meme templates are included. The metric is the sum of observed complete-week Wikimedia article views across editions.",
                  "只纳入已标记为模板的公开档案。指标为完整周内各语言版 Wikimedia 条目阅读量之和。",
                  "Solo se incluyen fichas públicas de plantillas. La métrica suma visitas semanales completas de Wikimedia entre ediciones.",
                  "Inclui apenas modelos públicos. A métrica soma as visualizações semanais completas da Wikimedia entre edições.",
                  "Seuls les modèles publics sont inclus. La mesure additionne les consultations hebdomadaires complètes de Wikimedia entre éditions.",
                  "公開テンプレートとして登録された項目のみ対象です。各言語版の完全な週次Wikimedia閲覧数を合計します。",
                  "공개 템플릿 기록만 포함합니다. 언어판별 완전한 주간 Wikimedia 조회수를 합산합니다."),
        "classic": ("For each entry, sum all saved complete-week observations through the selected period. The archive begins with the first retained weekly snapshot; no unobserved week is treated as zero.",
                    "按所选截止周累加每条档案已保存的完整周观测。历史从当前保留的首个周快照开始；未观测周不视为零。",
                    "Suma las semanas completas guardadas hasta el período elegido. El archivo comienza con la primera instantánea conservada; las semanas sin datos no se cuentan como cero.",
                    "Soma as semanas completas guardadas até o período escolhido. O arquivo começa no primeiro instantâneo retido; semanas sem observação não valem zero.",
                    "Somme les semaines complètes enregistrées jusqu’à la période choisie. L’archive commence au premier instantané conservé ; une semaine non observée n’est pas comptée comme zéro.",
                    "選択期間までに保存された完全な週次観測を合算します。履歴は保存されている最初の週から始まり、未観測週は0として扱いません。",
                    "선택한 기간까지 저장된 완전한 주간 관측을 합산합니다. 기록은 보존된 첫 스냅샷부터 시작하며 미관측 주를 0으로 처리하지 않습니다."),
    }
    return _t(lang, *methods[board])


def _localized_coverage(lang, board, data):
    """按真实样本数生成七语覆盖范围说明。"""
    facts = data.get("coverage_stats", {})
    if board == "global":
        return _t(lang,
            f"Available comparisons — encyclopedia: {facts.get('wikimedia', 0)} entries; search: {facts.get('search', 0)} region-days; public dissemination: {facts.get('public', 0)} source groups; meme dissemination: {facts.get('meme', 0)} source groups. {facts.get('eligible_entries', 0)} entries meet the two-independent-source rule. Language-edition count is only a cross-cultural proxy.",
            f"可比样本：百科 {facts.get('wikimedia', 0)} 条档案；搜索 {facts.get('search', 0)} 个地区日；公开传播 {facts.get('public', 0)} 组；Meme 传播 {facts.get('meme', 0)} 组。符合两类独立来源规则的档案有 {facts.get('eligible_entries', 0)} 条。语言版数量仅作跨语言覆盖代理。",
            f"Comparaciones: enciclopedia {facts.get('wikimedia', 0)} fichas; búsqueda {facts.get('search', 0)} días-región; difusión pública {facts.get('public', 0)} grupos; memes {facts.get('meme', 0)} grupos. {facts.get('eligible_entries', 0)} fichas cumplen dos fuentes independientes. El número de ediciones es solo un indicador intercultural indirecto.",
            f"Comparações: enciclopédia {facts.get('wikimedia', 0)} fichas; busca {facts.get('search', 0)} dias-região; difusão pública {facts.get('public', 0)} grupos; memes {facts.get('meme', 0)} grupos. {facts.get('eligible_entries', 0)} fichas atendem à regra de duas fontes independentes. O número de edições é apenas um indicador intercultural indireto.",
            f"Comparaisons : encyclopédie {facts.get('wikimedia', 0)} fiches ; recherche {facts.get('search', 0)} journées-régions ; diffusion publique {facts.get('public', 0)} groupes ; mèmes {facts.get('meme', 0)} groupes. {facts.get('eligible_entries', 0)} fiches respectent la règle des deux sources indépendantes. Le nombre d’éditions est un simple indicateur interculturel indirect.",
            f"比較可能なデータ：百科事典{facts.get('wikimedia', 0)}件、検索{facts.get('search', 0)}地域日、公開拡散{facts.get('public', 0)}組、ミーム拡散{facts.get('meme', 0)}組。独立資料2種類の条件を満たす項目は{facts.get('eligible_entries', 0)}件です。言語版数は異文化到達度の代理指標に限ります。",
            f"비교 가능 데이터: 백과사전 {facts.get('wikimedia', 0)}개, 검색 지역일 {facts.get('search', 0)}개, 공개 확산 {facts.get('public', 0)}개 그룹, 밈 확산 {facts.get('meme', 0)}개 그룹입니다. 독립 출처 2개 기준을 충족한 항목은 {facts.get('eligible_entries', 0)}개입니다. 언어판 수는 문화 간 도달의 대리지표입니다.")
    if board == "rising":
        return _t(lang, f"{facts.get('comparable', 0)} of {facts.get('items', 0)} entries have a prior complete-week baseline.",
            f"{facts.get('items', 0)} 条目中有 {facts.get('comparable', 0)} 条具备上一完整周基期。",
            f"{facts.get('comparable', 0)} de {facts.get('items', 0)} fichas tienen una semana base completa.",
            f"{facts.get('comparable', 0)} de {facts.get('items', 0)} fichas têm uma semana base completa.",
            f"{facts.get('comparable', 0)} fiches sur {facts.get('items', 0)} disposent d’une semaine de référence complète.",
            f"{facts.get('items', 0)}件中、前週の完全な基準値があるものは{facts.get('comparable', 0)}件です。",
            f"{facts.get('items', 0)}개 중 이전 완전 주간 기준값이 있는 항목은 {facts.get('comparable', 0)}개입니다.")
    if board == "memes":
        return _t(lang, f"{facts.get('observed', 0)} template entries with a signal; {facts.get('catalog', 0)} public templates in the tracked archive.",
            f"{facts.get('catalog', 0)} 个公开模板中，{facts.get('observed', 0)} 个有本期排序信号。",
            f"{facts.get('observed', 0)} plantillas con señal de {facts.get('catalog', 0)} en el archivo.",
            f"{facts.get('observed', 0)} modelos com sinal entre {facts.get('catalog', 0)} no acervo.",
            f"{facts.get('observed', 0)} modèles avec signal sur {facts.get('catalog', 0)} dans l’archive.",
            f"追跡中の公開テンプレート{facts.get('catalog', 0)}件のうち、{facts.get('observed', 0)}件に観測があります。",
            f"추적 공개 템플릿 {facts.get('catalog', 0)}개 중 {facts.get('observed', 0)}개에 관측 신호가 있습니다.")
    return _t(lang, f"{facts.get('entries', 0)} entries across {facts.get('weeks', 0)} retained weeks.",
        f"{facts.get('weeks', 0)} 个保留周次，覆盖 {facts.get('entries', 0)} 条档案。",
        f"{facts.get('entries', 0)} fichas en {facts.get('weeks', 0)} semanas conservadas.",
        f"{facts.get('entries', 0)} fichas em {facts.get('weeks', 0)} semanas retidas.",
        f"{facts.get('entries', 0)} fiches sur {facts.get('weeks', 0)} semaines conservées.",
        f"保存された{facts.get('weeks', 0)}週分、{facts.get('entries', 0)}件の記録です。",
        f"보존된 {facts.get('weeks', 0)}주 동안 {facts.get('entries', 0)}개 항목입니다.")


def _localized_live_method(lang):
    """为七种语言解释全网热榜的来源、时间窗和空值规则。"""
    return _t(lang,
        "Scope: entries currently tracked in the public archive. Every source uses the same seven complete UTC days. Google News counts exact-alias matches among returned RSS items in four selected editions; it may omit results and does not measure all web coverage. Hacker News uses Algolia story results. Wikimedia uses English Wikipedia all-access user pageviews. Source percentiles are calculated within the tracked archive; Google editions are averaged within Google News, then active source families receive equal weight. A family with zero across all measured entries is excluded. A ranked entry needs at least two active families. Missing, empty, failed, and stale values remain distinct. This is not an estimate of total internet popularity.",
        "范围：当前公开馆藏中已跟踪的条目。所有来源使用相同的七个完整 UTC 日。Google News 只统计四个指定语言版 RSS 返回项中经别名核验的结果，RSS 可能截断，不代表全网新闻总量；Hacker News 使用 Algolia 可检索 story；Wikimedia 使用英语维基百科 all-access user 页面浏览量。各源先在馆藏内换算百分位，Google 多语言版先在 Google News 家族内平均，再对有区分度的来源家族等权合成。全体观测为零的来源家族不计分；条目至少要有两类有效来源才排名。缺测、空结果、请求失败和陈旧数据分开保留。本榜不代表全网总体人气。",
        "Alcance: fichas seguidas actualmente en el archivo público. Todas las fuentes usan los mismos siete días UTC completos. Google News cuenta coincidencias exactas entre los elementos RSS devueltos en cuatro ediciones; el RSS puede omitir resultados y no representa toda la web. Hacker News usa historias de Algolia. Wikimedia usa visitas de usuario de Wikipedia en inglés. Los percentiles se calculan dentro del archivo seguido; las ediciones de Google se promedian dentro de Google News y las familias activas reciben el mismo peso. Se excluye una familia con cero en todas las fichas medidas. Cada ficha necesita al menos dos familias activas. Los datos ausentes, vacíos, fallidos y antiguos se distinguen. No estima toda la popularidad de internet.",
        "Escopo: registros acompanhados atualmente no acervo público. Todas as fontes usam os mesmos sete dias UTC completos. O Google News conta correspondências exatas entre itens RSS retornados em quatro edições; o RSS pode omitir resultados e não representa toda a web. O Hacker News usa histórias pesquisáveis pelo Algolia. O Wikimedia usa visualizações de usuário da Wikipédia em inglês. Os percentis são calculados no acervo; as edições do Google são médias dentro do Google News e as famílias ativas têm peso igual. Uma família com zero em todos os registros medidos é excluída. Cada registro precisa de pelo menos duas famílias ativas. Dados ausentes, vazios, com falha e antigos permanecem distintos. Não estima a popularidade total da internet.",
        "Périmètre : fiches actuellement suivies dans les archives publiques. Toutes les sources couvrent les mêmes sept jours UTC complets. Google News compte les correspondances exactes parmi les éléments RSS renvoyés dans quatre éditions ; le flux peut omettre des résultats et ne représente pas tout le Web. Hacker News utilise les articles indexés par Algolia. Wikimedia utilise les consultations utilisateur de Wikipédia en anglais. Les percentiles sont calculés dans l’archive ; les éditions Google sont moyennées au sein de Google News, puis les familles actives ont le même poids. Une famille nulle pour toutes les fiches est exclue. Une fiche doit avoir au moins deux familles actives. Les données absentes, vides, en échec et anciennes restent distinctes. Ce classement n’est pas une mesure de toute la popularité sur Internet.",
        "範囲：公開アーカイブで現在追跡中の項目です。すべての出典は同じ7つの完全なUTC日を使います。Google Newsは4つの選択版でRSSが返した項目から別名を確認して数えます。RSSには欠落があり、ウェブ全体の総量ではありません。Hacker NewsはAlgoliaの記事検索結果、Wikimediaは英語版Wikipediaのユーザー閲覧数です。パーセンタイルは追跡中の項目内で計算し、Googleの各版はGoogle News内で平均してから、有効な出典群を等加重します。全項目で0の出典群は除外します。順位には有効な出典群が2種類以上必要です。欠測、空、失敗、古い値を区別します。インターネット全体の人気を推定するものではありません。",
        "범위: 공개 아카이브에서 현재 추적 중인 항목입니다. 모든 출처는 동일한 7개의 완전한 UTC 일을 사용합니다. Google News는 선택한 4개 에디션의 RSS 반환 항목에서 별칭을 정확히 확인해 계산하며, RSS는 결과를 일부 생략할 수 있어 웹 전체 수치를 나타내지 않습니다. Hacker News는 Algolia story 검색 결과, Wikimedia는 영어 Wikipedia 사용자 조회수입니다. 백분위는 추적 아카이브 안에서 계산하고 Google 에디션은 Google News 안에서 평균한 뒤 활성 출처군에 같은 가중치를 줍니다. 모든 항목에서 0인 출처군은 제외하며 순위에는 활성 출처군이 두 종류 이상 필요합니다. 누락, 빈 결과, 실패, 오래된 값은 구분합니다. 인터넷 전체 인기를 추정하지 않습니다.")


def _localized_live_coverage(lang, data):
    """以访客语言概述实时榜可比条目与当前来源覆盖。"""
    stats = data.get("coverage_stats", {})
    ranked = stats.get("eligible_entries", 0)
    tracked = stats.get("tracked_entries", 0)
    captured = stats.get("captured_entries", 0)
    families = ", ".join(stats.get("families", [])) or "none"
    empty = ", ".join(stats.get("empty_families", [])) or "none"
    return _t(lang,
        f"{ranked} tracked entries meet the two-family ranking rule; {captured} were sampled in this capture out of {tracked} currently tracked. Active source families: {families}. All-zero families excluded: {empty}.",
        f"{tracked} 条在馆藏跟踪，{captured} 条纳入本批采集；其中 {ranked} 条达到至少两类有效来源，可比较排序。当前有效来源：{families}；全零而排除：{empty}。",
        f"{ranked} de {tracked} fichas seguidas cumplen la regla de dos fuentes; {captured} se midieron en esta captura. Fuentes activas: {families}. Fuentes con todo en cero excluidas: {empty}.",
        f"{ranked} de {tracked} registros monitorados cumprem a regra de duas fontes; {captured} foram medidos nesta captura. Fontes ativas: {families}. Fontes totalmente zeradas excluídas: {empty}.",
        f"{ranked} fiches sur {tracked} suivies respectent la règle des deux sources ; {captured} ont été mesurées dans cette capture. Sources actives : {families}. Sources entièrement nulles exclues : {empty}.",
        f"追跡中の{tracked}件中、{captured}件を今回取得し、{ranked}件が2種類の有効出典の条件を満たしました。有効な出典群：{families}。全件ゼロで除外：{empty}。",
        f"추적 중인 {tracked}개 중 {captured}개를 이번에 수집했으며, {ranked}개가 두 출처군 조건을 충족합니다. 활성 출처군: {families}. 전체 0으로 제외된 출처군: {empty}.")


def _localized_fallback(lang, board, data):
    """说明榜单回退的实时数据依据。"""
    if not data.get("fallback"):
        return ""
    facts = data.get("coverage_stats", {})
    if board == "global":
        return _t(lang,
            f"Only {facts.get('eligible_entries', 0)} tracked entries have at least two independent source families. Growth and language-edition coverage are derived from Wikimedia and do not count separately. Showing the existing verified weekly chart; no composite score was fabricated.",
            f"目前只有 {facts.get('eligible_entries', 0)} 条档案具备至少两类独立来源。增长和语言版覆盖来自 Wikimedia 衍生数据，不重复计算为独立来源。当前回退到既有实测周榜，不生成综合分，既有榜单不变。",
            f"Solo {facts.get('eligible_entries', 0)} fichas tienen dos fuentes independientes. El crecimiento y las ediciones se derivan de Wikimedia y no cuentan aparte. Se muestra la lista semanal verificada existente, sin crear una puntuación compuesta.",
            f"Apenas {facts.get('eligible_entries', 0)} fichas têm duas fontes independentes. Crescimento e edições derivam da Wikimedia e não contam separadamente. Exibimos a lista semanal verificada existente, sem inventar um índice composto.",
            f"Deux sources indépendantes ne couvrent que {facts.get('eligible_entries', 0)} fiches. La croissance et les éditions dérivées de Wikimedia ne comptent pas séparément. Le classement hebdomadaire vérifié existant est affiché, sans score composite.",
            f"独立資料が2種類ある項目は{facts.get('eligible_entries', 0)}件です。Wikimedia由来の成長と言語版数は別の独立資料として数えません。合成スコアを作らず既存の検証済み週間ランキングを表示します。",
            f"독립 출처가 2개인 항목은 {facts.get('eligible_entries', 0)}개뿐입니다. Wikimedia에서 파생된 성장과 언어판 수는 별도 출처로 세지 않습니다. 종합 점수 없이 기존 검증 주간 순위를 표시합니다.")
    if board == "rising":
        return _t(lang, "Fewer than two entries have comparable consecutive weeks. Showing the current verified weekly view order.",
            "连续两周可比的条目不足两项，暂按当前已验证的周阅读量排序。",
            "Menos de dos fichas tienen semanas consecutivas comparables; se muestra el orden semanal verificado.",
            "Menos de duas fichas têm semanas consecutivas comparáveis; exibimos a ordem semanal verificada.",
            "Moins de deux fiches ont des semaines consécutives comparables ; le classement hebdomadaire vérifié est affiché.",
            "連続週を比較できる項目が2件未満のため、検証済み週間閲覧数順を表示します。",
            "연속 주간 비교가 가능한 항목이 2개 미만이므로 검증된 주간 조회수 순서를 표시합니다.")
    if board == "memes":
        return _t(lang, "No current-week template measurement is available. Showing retained historical observations where available.",
            "本期没有可核实的模板阅读量；有历史观测时使用馆藏历史数据回退。",
            "No hay datos de plantillas para esta semana; se muestran observaciones históricas conservadas.",
            "Não há medida de modelos nesta semana; exibimos observações históricas retidas.",
            "Aucune mesure de modèle pour cette semaine ; les observations historiques conservées sont affichées.",
            "今週のテンプレート観測がないため、保存された過去の実測を表示します。",
            "이번 주 템플릿 관측이 없어 보존된 과거 실측을 표시합니다.")
    return _t(lang, "Only one retained week is available; this is a one-week ranking, not a long-term popularity measure.",
        "目前只保留一期数据；此榜为单期排序，不能代表长期热度。",
        "Solo hay una semana conservada; no representa popularidad a largo plazo.",
        "Há apenas uma semana retida; ela não mede popularidade de longo prazo.",
        "Une seule semaine est conservée ; ce classement ne mesure pas la popularité à long terme.",
        "保存されているのは1週間分のみで、長期的な人気を表すものではありません。",
        "보존된 주간이 하나뿐이므로 장기 인기를 나타내지 않습니다.")


def _moderator():
    """要求已登录的管理或审核账户。"""
    user = getattr(g, "user", None)
    if not user or user.role not in {"admin", "moderator"}:
        abort(403)
    return user


def _status_payload():
    """读取只读运营计数与当日免费调用账本。"""
    today = datetime.now(timezone.utc).date()
    midnight = datetime.combine(today, time.min, tzinfo=timezone.utc)
    week_start = today - timedelta(days=today.weekday())
    week_midnight = datetime.combine(week_start, time.min, tzinfo=timezone.utc)
    counts = dict(db.session.query(RadarJob.status, db.func.count()).group_by(RadarJob.status).all())
    evidence = dict(db.session.query(RadarEvidence.status, db.func.count()).group_by(RadarEvidence.status).all())
    audits = dict(db.session.query(RadarImageAudit.source_state, db.func.count()).group_by(RadarImageAudit.source_state).all())
    snapshots = RadarRankingSnapshot.query.count()
    calls = _image_http_used(midnight)
    signal_calls = db.session.query(db.func.coalesce(db.func.sum(RadarCall.units), 0)).filter(
        RadarCall.created_at >= week_midnight, RadarCall.cost_usd == 0.0,
        RadarCall.operation == "signal_capture").scalar() or 0
    from .signals import MAX_SIGNAL_HTTP_CALLS_PER_UTC_WEEK
    return {"date_utc": today.isoformat(), "jobs": counts, "evidence": evidence,
            "image_audits": audits, "calls_today": int(calls),
            "call_budget_today": FREE_HTTP_CALLS_PER_UTC_DAY,
            "call_budget_remaining": max(0, FREE_HTTP_CALLS_PER_UTC_DAY - int(calls)),
            "signal_calls_this_week": int(signal_calls),
            "signal_call_budget_this_week": MAX_SIGNAL_HTTP_CALLS_PER_UTC_WEEK,
            "signal_call_budget_remaining": max(0, MAX_SIGNAL_HTTP_CALLS_PER_UTC_WEEK - int(signal_calls)),
            "ranking_snapshots": snapshots, "paid_spend_usd": 0.0}


@bp.get("/<lang>/rankings/<board>/")
@bp.get("/<lang>/rankings/<board>/<week>/")
def ranking_page(lang, board, week=None):
    """显示有来源、可复算的全球、增长、模板或历史榜。"""
    if board not in (*BOARD_KEYS, "live"):
        abort(404)
    if board == "live":
        from .signals import live_ranking
        try:
            data = live_ranking(week)
        except ValueError:
            abort(404)
    else:
        data = _published_ranking_data(board, week)
    if board == "live":
        data["coverage"] = _localized_live_coverage(lang, data)
        data["method"] = _localized_live_method(lang)
        data["signal_state_labels"] = {
            "observed": _t(lang, "observed", "有观测", "observado", "observado", "observé", "観測あり", "관측됨"),
            "empty": _t(lang, "zero results", "空结果", "sin resultados", "sem resultados", "aucun résultat", "結果なし", "결과 없음"),
            "stale": _t(lang, "stale", "陈旧数据", "antiguo", "desatualizado", "périmé", "古いデータ", "오래된 데이터"),
            "error": _t(lang, "request failed", "请求失败", "fallo de solicitud", "falha da solicitação", "échec de requête", "取得失敗", "요청 실패"),
            "truncated": _t(lang, "truncated", "结果截断", "truncado", "truncado", "tronqué", "上限で切り詰め", "잘림"),
            "unavailable": _t(lang, "unavailable", "无可用别名", "no disponible", "indisponível", "indisponible", "別名なし", "사용 불가"),
            "no-alias": _t(lang, "no usable alias", "无可用别名", "sin alias útil", "sem alias útil", "aucun alias utilisable", "有効な別名なし", "사용 가능한 별칭 없음"),
            "not-collected": _t(lang, "not collected", "尚未采集", "no recopilado", "não coletado", "non collecté", "未取得", "미수집"),
            "failed": _t(lang, "request failed", "请求失败", "fallo de solicitud", "falha da solicitação", "échec de requête", "取得失敗", "요청 실패"),
            "not-comparable": _t(lang, "not comparable", "暂无可比值", "no comparable", "não comparável", "non comparable", "比較できない", "비교 불가"),
            "insufficient-sources": _t(lang, "insufficient sources", "独立来源不足", "fuentes insuficientes", "fontes insuficientes", "sources insuffisantes", "出典不足", "출처 부족"),
        }
    else:
        data["coverage"] = _localized_coverage(lang, board, data)
        data["method"] = _localized_method(lang, board)
    data["fallback_reason"] = _localized_fallback(lang, board, data)
    from .public import page

    names = {
        "global": _t(lang, "Global signal ranking", "全球综合信号榜", "Clasificación global", "Sinais globais", "Classement global", "総合シグナルランキング", "글로벌 종합 신호 순위"),
        "live": _t(lang, "Live global chart", "全网热榜", "Lista global reciente", "Lista global recente", "Classement global récent", "全体の注目ランキング", "전체 인기 순위"),
        "rising": _t(lang, "Rising", "增长榜", "En ascenso", "Em alta", "En hausse", "上昇中", "상승 순위"),
        "memes": _t(lang, "Meme templates", "模板榜", "Plantillas de memes", "Modelos de memes", "Modèles de mèmes", "ミームテンプレート", "밈 템플릿"),
        "classic": _t(lang, "Archive history", "历史累计榜", "Historial del archivo", "Histórico do acervo", "Historique des archives", "アーカイブ履歴", "아카이브 기록"),
    }
    desc = _t(lang, "Rankings show only observed, source-linked signals from the tracked archive.",
              "榜单只使用馆藏实际观测并链接原始来源；覆盖范围和回退状态会在页面说明。",
              "Las listas muestran señales observadas y enlazan sus fuentes.",
              "As listas mostram sinais observados e vinculam as fontes.",
              "Les classements affichent les signaux observés et leurs sources.",
              "観測済みの信号と出典を表示します。", "관측된 신호와 출처를 표시합니다.")
    if week:
        names[board] += " · " + week
    dimension_labels = {
        "encyclopedia": _t(lang, "Encyclopedia", "百科", "Enciclopedia", "Enciclopédia", "Encyclopédie", "百科事典", "백과사전"),
        "search": _t(lang, "Search", "搜索", "Búsqueda", "Busca", "Recherche", "検索", "검색"),
        "public_dissemination": _t(lang, "Public spread", "公开传播", "Difusión pública", "Difusão pública", "Diffusion publique", "公開拡散", "공개 확산"),
        "meme_dissemination": _t(lang, "Meme spread", "Meme 传播", "Difusión de memes", "Difusão de memes", "Diffusion des mèmes", "ミーム拡散", "밈 확산"),
        "growth": _t(lang, "Growth", "增长", "Crecimiento", "Crescimento", "Croissance", "成長", "성장"),
        "cross_cultural": _t(lang, "Cross-language proxy", "跨语言代理", "Indicador intercultural", "Indicador intercultural", "Indicateur interculturel", "言語横断の代理指標", "언어 간 대리지표"),
    }
    from .social import current
    social = current(data["entries"].values()) if board=="live" and not week else None
    weekly = equivalent_week(board, data)
    target = f"/memes/{lang}/charts/all/{weekly}/" if weekly else None
    if board == 'global' and data.get('fallback'):
        names[board] = _t(lang, "Weekly Wikimedia views", "Wikimedia 周阅读榜", "Visitas semanales en Wikimedia",
                          "Visualizações semanais na Wikimedia", "Consultations hebdomadaires sur Wikimedia",
                          "Wikimedia 週間閲覧数", "위키미디어 주간 조회수") + (" · "+week if week else "")
        desc = data['fallback_reason']
        data['method'] = _t(lang, "This week totals article views across tracked language editions.",
              "本期按已覆盖语言版的条目周阅读量之和排序。",
              "Esta semana se suman las visitas de las ediciones seguidas.",
              "Esta semana soma as visualizações das edições acompanhadas.",
              "Le classement additionne les consultations des éditions suivies.",
              "対象言語版の記事の週間閲覧数を合算しています。", "이번 주 집계 대상 언어판의 문서 조회수를 합산했습니다.")
    return page("rankings.html", names[board], desc, social=social, weekly_target=target, canonical_path=target,
                index=data["indexable"] and (data.get("published", False) or board == "live"), board=board,
                board_name=names[board], board_names=names, data=data, rows=data["rows"], entries=data["entries"],
                periods=data["periods"], dimension_labels=dimension_labels,
                structured={"mainEntity": {"@type": "ItemList", "itemListElement": [
                    {"@type": "ListItem", "position": index, "name": (entry.names or {}).get(lang) or (entry.names or {}).get("en") or slug,
                     "url": current_app.config["PUBLIC_ORIGIN"] + f"/memes/{lang}/wiki/{slug}/"}
                    for index, (slug, entry) in enumerate(
                        ((row["slug"], data["entries"].get(row["slug"])) for row in data["rows"]
                         if data["entries"].get(row["slug"])), 1)]}})


@bp.route("/<lang>/rankings/evidence/", methods=["GET", "POST"])
def evidence_page(lang):
    """接收可复查的非维基公开来源并公开展示已审核记录。"""
    if request.method == "POST":
        slug = (request.form.get("slug") or "").strip()[:160]
        entry = db.session.get(Entry, slug)
        source_url = _safe_public_url((request.form.get("source_url") or "").strip())
        source_kind = (request.form.get("source_kind") or "").strip()
        title = (request.form.get("source_title") or "").strip()[:240]
        metric = (request.form.get("metric_label") or "").strip()[:120]
        scope = (request.form.get("scope") or "global").strip()[:120]
        note = (request.form.get("note") or "").strip()[:500]
        try:
            observed_on = date.fromisoformat((request.form.get("observed_on") or "").strip())
        except ValueError:
            observed_on = None
        try:
            value = float(request.form.get("metric_value") or "") if request.form.get("metric_value") else None
            if value is not None and (value < 0 or value > 1_000_000_000_000):
                value = None
        except ValueError:
            value = None
        try:
            position = int(request.form.get("rank_position") or "") if request.form.get("rank_position") else None
            if position is not None and not 1 <= position <= 1_000_000:
                position = None
        except ValueError:
            position = None
        host = urlsplit(source_url).hostname.lower() if source_url else ""
        if (not entry or entry.status not in ("basic", "published") or not source_url
                or source_kind not in METRIC_KINDS or not title or not metric or not scope
                or observed_on is None or observed_on > datetime.now(timezone.utc).date()
                or host == "wikipedia.org" or host.endswith((".wikipedia.org", ".wikimedia.org"))
                or (value is None and position is None)):
            flash(_t(lang, "Please complete a valid public source and observed measure.", "请填写有效公开来源、观测日期及数值或名次。", "Completa una fuente pública y una medida válida.", "Informe uma fonte pública e medida válida.", "Indique une source publique et une mesure valide.", "有効な公開資料、日付、数値または順位を入力してください。", "유효한 공개 출처, 날짜, 값 또는 순위를 입력하세요."), "error")
            return redirect(url_for("radar.evidence_page", lang=lang))
        digest = sha256(json.dumps([slug, source_kind, source_url, metric.casefold(), scope.casefold(), observed_on.isoformat(), value, position], ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
        row = RadarEvidence.query.filter_by(digest=digest).first()
        if row is None:
            row = RadarEvidence(slug=slug, source_kind=source_kind, source_host=host.lower(),
                source_title=title, source_url=source_url, metric_label=metric, scope=scope,
                observed_on=observed_on, metric_value=value, rank_position=position,
                note=note, digest=digest, status="pending")
            db.session.add(row)
            db.session.flush()
            enqueue_job("evidence_review", {"evidence_id": row.id}, f"evidence-review:{row.id}")
            db.session.commit()
        flash(_t(lang, "Evidence received and awaiting a moderator review.", "资料已收录，等待审核员复核。", "La evidencia espera revisión.", "A evidência aguarda revisão.", "La preuve attend une vérification.", "資料を受け付けました。審査待ちです。", "자료를 받았습니다. 검토 대기 중입니다."), "success")
        return redirect(url_for("radar.evidence_page", lang=lang))
    return _local_evidence_form(lang)


@bp.route("/<lang>/review/radar-evidence/", methods=["GET", "POST"])
def review_evidence_page(lang):
    """由管理员或审核员批准、拒绝并记录公开证据审核身份和时间。"""
    reviewer = _moderator()
    if request.method == "POST":
        try:
            item_id = int(request.form.get("evidence_id", ""))
        except ValueError:
            abort(400)
        row = db.session.get(RadarEvidence, item_id, with_for_update=True)
        if not row or row.status != "pending":
            abort(404)
        action = request.form.get("action")
        if action not in {"approve", "reject"}:
            abort(400)
        row.status = "approved" if action == "approve" else "rejected"
        row.reviewed_by, row.reviewed_at = reviewer.id, now()
        row.review_note = (request.form.get("review_note") or "").strip()[:500]
        job = RadarJob.query.filter_by(dedupe_key=f"evidence-review:{row.id}").first()
        if job:
            job.status, job.completed_at = "done", now()
            job.result = {"evidence_id": row.id, "decision": row.status, "reviewed_by": reviewer.id}
        db.session.add(RadarCall(job_id=job.id if job else None, operation="evidence_review", provider="human-review",
            target_host=row.source_host, units=0, cost_usd=0.0, outcome=row.status,
            detail={"evidence_id": row.id, "reviewer_id": reviewer.id}))
        db.session.commit()
        return redirect(url_for("radar.review_evidence_page", lang=lang))
    rows = RadarEvidence.query.filter_by(status="pending").order_by(RadarEvidence.created_at, RadarEvidence.id).all()
    from .public import page
    title = _t(lang, "Review public evidence", "审核公开证据", "Revisar evidencia", "Revisar evidência", "Vérifier les sources", "公開資料を審査", "공개 근거 검토")
    return page("radar_review.html", title, title, index=False, evidence=rows)


@bp.get("/<lang>/rankings/ops/")
def operations_page(lang):
    """向审核员展示队列、巡检、预算和图源回填的只读统计。"""
    _moderator()
    from .public import page
    title = _t(lang, "Radar operations", "榜单运营", "Operaciones del radar", "Operações do radar", "Opérations du radar", "ランキング運用", "레이더 운영")
    return page("radar_ops.html", title, title, index=False, stats=_status_payload(),
                failures=RadarImageAudit.query.filter(
                    (RadarImageAudit.source_state != "ok") | (RadarImageAudit.public_state != "match")
                ).order_by(RadarImageAudit.checked_at.desc()).limit(30).all(),
                backfills=RadarJob.query.filter_by(kind="cover_backfill", status="pending_review").order_by(RadarJob.created_at.desc()).limit(30).all())


def _rankings_run_command(max_jobs, http_budget):
    """为 CLI 执行可恢复的巡检工作并输出本次账目。"""
    created = ensure_weekly_image_jobs()
    report = run_due_jobs(max_jobs=max_jobs, http_budget=http_budget)
    published = publish_weekly_rankings()
    db.session.commit()
    click.echo(json.dumps({"created": created, "ranking_snapshots_published": published, **report}, ensure_ascii=False))


@click.command("radar-run")
@click.option("--max-jobs", default=24, type=click.IntRange(0, 100))
@click.option("--http-budget", default=FREE_HTTP_CALLS_PER_UTC_DAY, type=click.IntRange(0, FREE_HTTP_CALLS_PER_UTC_DAY))
@with_appcontext
def radar_run_command(max_jobs, http_budget):
    """排队并运行免费周度图源检查，调用量受 UTC 日预算限制。"""
    _rankings_run_command(max_jobs, http_budget)


@click.command("radar-status")
@with_appcontext
def radar_status_command():
    """只读查看后台队列、证据、图源问题和调用预算。"""
    click.echo(json.dumps(_status_payload(), ensure_ascii=False, sort_keys=True))


@click.command("radar-publish")
@with_appcontext
def radar_publish_command():
    """为已有完整周只创建一次冻结榜单快照。"""
    count = publish_weekly_rankings()
    db.session.commit()
    click.echo(json.dumps({"published_snapshots": count}, ensure_ascii=False))


def install(app):
    """注册后台榜单命令与视觉审核审计监听器。"""
    _register_visual_review_audit()
    from .signals import _install_command
    _install_command(app)
    if "radar-run" not in app.cli.commands:
        app.cli.add_command(radar_run_command)
    if "radar-status" not in app.cli.commands:
        app.cli.add_command(radar_status_command)
    if "radar-publish" not in app.cli.commands:
        app.cli.add_command(radar_publish_command)
