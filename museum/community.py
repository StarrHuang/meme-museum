"""社区注册、投稿、修订提案与审核流程。"""
from __future__ import annotations

import uuid
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from sqlalchemy import UniqueConstraint

from flask import (Blueprint, abort, current_app, flash, redirect, render_template,
                   request, send_from_directory, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename
from museum import translate as L
from museum.exhibitions import depicts_real_people
from museum.models import db, Entry, Work, User

bp = Blueprint("community", __name__, template_folder="templates")
LANGUAGES = ("en", "zh", "es", "pt", "fr", "ja", "ko")
KINDS = {"character", "template"}
LICENSES = {"CC0-1.0", "CC-BY-4.0", "CC-BY-SA-4.0", "CC-BY-NC-4.0", "All-Rights-Reserved"}
ALLOWED_IMAGES = {"image/jpeg", "image/png", "image/webp", "image/gif"}


class CommunitySubmission(db.Model):
    """保存隔离区投稿及其审核状态，避免待审内容进入公开集合。"""
    __tablename__ = "community_submissions"
    id = db.Column(db.Integer, primary_key=True)
    submitter_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    submission_type = db.Column(db.String(24), nullable=False)  # character / work
    payload = db.Column(db.JSON, nullable=False)
    status = db.Column(db.String(24), nullable=False, default="pending", index=True)
    ai_status = db.Column(db.String(24), nullable=False, default="pending")
    ai_reason = db.Column(db.Text)
    asset_id = db.Column(db.String(36))
    asset_ids = db.Column(db.JSON, nullable=False, default=list)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    reviewed_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    reviewed_at = db.Column(db.DateTime(timezone=True))
    review_note = db.Column(db.Text)


class WikiRevision(db.Model):
    """以追加方式记录 Wiki 提案和审核后的版本序列。"""
    __tablename__ = "wiki_revisions"
    __table_args__ = (UniqueConstraint("entry_slug", "version", name="uq_wiki_revision_version"),)
    id = db.Column(db.Integer, primary_key=True)
    entry_slug = db.Column(db.String(160), nullable=False, index=True)
    author_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    revision_type = db.Column(db.String(24), nullable=False)  # owner / sourced-community
    record_mode = db.Column(db.String(16), nullable=False, default="history")
    language = db.Column(db.String(10), nullable=False, default="en")
    base_version = db.Column(db.Integer, nullable=False, default=0)
    changes = db.Column(db.JSON, nullable=False)
    sources = db.Column(db.JSON, nullable=False, default=list)
    status = db.Column(db.String(24), nullable=False, default="pending", index=True)
    ai_status = db.Column(db.String(24), nullable=False, default="pending")
    ai_reason = db.Column(db.Text)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    reviewed_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    reviewed_at = db.Column(db.DateTime(timezone=True))
    version = db.Column(db.Integer)


class CommunityAsset(db.Model):
    """追踪隔离媒体和获批后公开媒体的受控存储路径。"""
    __tablename__ = "community_assets"
    id = db.Column(db.String(36), primary_key=True)
    submission_id = db.Column(db.Integer, db.ForeignKey("community_submissions.id"), nullable=False)
    stored_name = db.Column(db.String(255), nullable=False)
    mime_type = db.Column(db.String(80), nullable=False)
    role = db.Column(db.String(16), nullable=False, default="media")
    requires_human = db.Column(db.Boolean, nullable=False, default=False)
    approved = db.Column(db.Boolean, nullable=False, default=False, index=True)


def _lang(lang: str) -> str:
    if lang not in LANGUAGES:
        abort(404)
    return lang


def _user():
    uid = session.get("uid")
    return db.session.get(User, uid) if uid else None


def _login_required():
    if not _user():
        return redirect(url_for("community.login", lang=request.view_args.get("lang", "en"),
                                next=request.full_path.rstrip("?")))
    return None


def _moderator():
    user = _user()
    if not user or user.role not in {"admin", "moderator"}:
        abort(403)
    return user


def _editorial_reviewer():
    """允许独立编辑审核员与管理员处理档案提案和作品修订。"""
    user = _user()
    if not user or user.role not in {"admin", "moderator", "editor"}:
        abort(403)
    return user


def _blocked_previous_reviewer(target_type: str, target_id: int, reviewer_id: int) -> bool:
    """申诉重开后排除初审裁决者与受理申诉的审核者。"""
    from .models import HeritageReviewEvent
    return HeritageReviewEvent.query.filter_by(target_type=target_type, target_id=str(target_id),
                                                reviewer_id=reviewer_id).filter(
        HeritageReviewEvent.action.in_(("reject", "appeal-reopened"))).first() is not None


def _ai_moderate(payload: dict, image_path: str | list[str] | None) -> tuple[str, str]:
    """调用多模态初审适配器；缺配置、错误或不确定结果均 fail-closed。"""
    adapter = current_app.config.get("AI_MODERATION_ADAPTER")
    moderation_url = current_app.config.get("AI_MODERATION_URL") or os.getenv("AI_MODERATION_URL")
    api_key = current_app.config.get("AI_MODERATION_API_KEY") or os.getenv("AI_MODERATION_API_KEY")
    if not adapter and moderation_url and api_key:
        from museum.services.moderation import HTTPModerationAdapter
        adapter = HTTPModerationAdapter(moderation_url, api_key,
                                        current_app.config.get("AI_MODERATION_TIMEOUT", 20))
    if not adapter:
        return "unavailable", "AI moderation adapter is not configured"
    try:
        result = adapter.moderate(payload=payload, image_path=image_path) if hasattr(adapter, "moderate") else adapter(payload, image_path)
        if isinstance(result, dict):
            if "real_person_likeness" in result.get("risk_categories", []) or result.get("decision") == "prohibited":
                return "prohibited", str(result.get("reason", "Real-person likeness is prohibited"))
            if result.get("decision") == "low_risk":
                return "passed", str(result.get("reason", ""))
            if result.get("decision") in {"flagged", "uncertain"}:
                return "flagged", str(result.get("reason", "Human review required"))
        if result is True:  # 支持进程内适配器；HTTP 适配器必须给出风险决策。
            return "passed", str(result.get("reason", "") if isinstance(result, dict) else "")
        return "unavailable", "AI moderation returned an invalid result"
    except Exception as exc:  # 初审故障时继续隔离并要求人工处置
        current_app.logger.warning("AI moderation failed: %s", type(exc).__name__)
        return "unavailable", "AI moderation could not complete"


def _data_root() -> Path:
    root = Path(current_app.config.get("DATA_DIR", current_app.instance_path))
    path = root / "community" / "quarantine"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _asset_path(asset: CommunityAsset) -> Path:
    """以数据库中不透明文件名构造社区媒体路径。"""
    return _data_root() / asset.stored_name


def _hydrate_asset(asset: CommunityAsset) -> Path:
    """调用者完成权限校验后，按需从私有对象存储取回媒体。"""
    path = _asset_path(asset)
    from museum.storage import hydrate
    hydrate(path)
    return path


def _save_upload(file) -> tuple[str, str, str, bool] | None:
    if not file or not file.filename:
        return None
    from io import BytesIO
    from PIL import Image, ImageOps
    try:
        image = Image.open(file.stream)
        source_format = image.format
        mime = Image.MIME.get(source_format)
        if mime not in ALLOWED_IMAGES:
            raise ValueError("Unsupported image type")
        if image.width > 10000 or image.height > 10000 or image.width * image.height > 24_000_000:
            raise ValueError("Image dimensions exceed the upload limit")
        requires_human = bool(getattr(image, "is_animated", False) and getattr(image, "n_frames", 1) > 1)
        frame_count = image.n_frames if requires_human else 1
        if requires_human and (frame_count > 120 or image.width * image.height * frame_count > 24_000_000):
            raise ValueError("Animation exceeds the decoded pixel or frame limit")
        image.verify()
        file.stream.seek(0)
        image = Image.open(file.stream)
        frames = []
        durations = []
        for index in range(frame_count):
            if requires_human:
                image.seek(index)
                durations.append(image.info.get("duration", 100))
            clean_frame = ImageOps.exif_transpose(image)
            clean_frame = Image.frombytes(clean_frame.mode, clean_frame.size, clean_frame.tobytes())
            if requires_human:
                clean_frame = clean_frame.convert("RGBA")
            elif source_format == "JPEG":
                clean_frame = clean_frame.convert("RGB")
            frames.append(clean_frame)
        if requires_human:
            source_format, mime = "GIF", "image/gif"
        clean = BytesIO()
        options = {"JPEG": {"quality": 95, "optimize": True}, "PNG": {"optimize": True},
                   "WEBP": {"quality": 95, "method": 4}, "GIF": {"optimize": True}}
        if requires_human:
            frames[0].save(clean, format="GIF", save_all=True, append_images=frames[1:],
                           duration=durations, loop=image.info.get("loop", 0), optimize=True)
        else:
            frames[0].save(clean, format=source_format, **options.get(source_format, {}))
        clean.seek(0)
    except Exception as exc:
        raise ValueError("Upload must be a valid JPEG, PNG, WebP, or GIF image") from exc
    suffix = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}[mime]
    stored = f"{uuid.uuid4().hex}{suffix}"
    target = _data_root() / stored
    target.write_bytes(clean.read())
    from museum.storage import mirror
    mirror(target)
    return stored, mime, secure_filename(file.filename)[:120], requires_human


def _slug(raw: str, fallback: str) -> str:
    import re
    value = re.sub(r"[^a-z0-9-]+", "-", raw.lower()).strip("-")[:120]
    return value or fallback


def _valid_public_slug(value: str) -> bool:
    """验证版主填写的永久标识，拒绝路径与非规范分隔符。"""
    import re
    return len(value) <= 160 and bool(re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value))


def _safe_local_next(target: str | None) -> str | None:
    """只允许登录后跳转到本站挂载路径，避免开放重定向。"""
    if not target or not target.startswith("/memes/") or target.startswith("//"):
        return None
    return target


def _publish_work(row: CommunitySubmission, slug: str | None = None) -> Work:
    """经复核的作品写入公开作品表，并在同一事务解锁其媒体。"""
    p = row.payload
    entry = db.session.get(Entry, p.get("character_slug"))
    if not entry or entry.status != "published":
        raise ValueError("The character is no longer publicly approved")
    if depicts_real_people(entry):
        raise ValueError("Real-person imagery is for reference only")
    parents = [entry]
    if p.get("parent_slug"):
        parent = db.session.get(Work, p["parent_slug"])
        if not parent or parent.status != "published":
            raise ValueError("The parent work is no longer publicly approved")
        if parent.entry_slug != entry.slug:
            raise ValueError("The parent work does not belong to the selected character")
        parents.append(parent)
    for parent in parents:
        permissions = (parent.details or {}) if isinstance(parent, Entry) else {
            "license": parent.license,
            "allow_remix": parent.allow_remix,
            "allow_ai": parent.allow_ai,
            "allow_story": parent.allow_story,
        }
        if permissions.get("license") != p["license"]:
            raise ValueError("The upstream license no longer matches")
        if not permissions.get("allow_remix"):
            raise ValueError("Upstream remix permission is required for a derivative work")
        if p.get("kind") == "story" and not permissions.get("allow_story"):
            raise ValueError("Upstream story permission is required")
        if p["allow_remix"] and not permissions.get("allow_remix"):
            raise ValueError("Upstream remix permission was withdrawn")
        if p["allow_ai"] and not permissions.get("allow_ai"):
            raise ValueError("Upstream AI permission was withdrawn")
        if p.get("created_with_ai") and not permissions.get("allow_ai"):
            raise ValueError("Upstream AI creation permission was withdrawn")
        if p["allow_story"] and not permissions.get("allow_story"):
            raise ValueError("Upstream story permission was withdrawn")
    upstreams = []
    for item in p.get("upstream_permissions", []):
        upstream_type, upstream_slug = item.get("type"), item.get("slug")
        if upstream_type == "entry":
            upstream = db.session.get(Entry, upstream_slug)
            upstream_permissions = (upstream.details or {}) if upstream else {}
            source_entry = upstream
        elif upstream_type == "work":
            upstream = db.session.get(Work, upstream_slug)
            upstream_permissions = ({"license": upstream.license, "allow_remix": upstream.allow_remix,
                                    "allow_ai": upstream.allow_ai, "allow_story": upstream.allow_story}
                                   if upstream else {})
            source_entry = db.session.get(Entry, upstream.entry_slug) if upstream else None
        else:
            raise ValueError("Unknown upstream type")
        if not upstream or upstream.status != "published" or not source_entry or depicts_real_people(source_entry):
            raise ValueError("An upstream source is no longer publicly reusable")
        if (upstream_permissions.get("license") != p["license"] or
                not upstream_permissions.get("allow_remix") or
                (p.get("created_with_ai") and not upstream_permissions.get("allow_ai")) or
                (p.get("kind") == "story" and not upstream_permissions.get("allow_story"))):
            raise ValueError("An additional upstream no longer grants the required use")
        upstreams.append({"type": upstream_type, "slug": upstream_slug,
                          "relation_type": item.get("relation_type", "derived_from"),
                          "license": upstream_permissions.get("license", "unknown"),
                          "permissions": {key: bool(upstream_permissions.get(key))
                                          for key in ("allow_remix", "allow_ai", "allow_story")}})
    work_slug = slug or p.get("work_slug") or _slug(p["title"], f"work-{row.id}")
    if Work.query.filter_by(slug=work_slug).first():
        raise ValueError("That work slug already exists")
    p["work_slug"] = work_slug
    work = Work(slug=work_slug, entry_slug=entry.slug, title=p["title"], body=p["body"],
                language=p["language"], author_id=row.submitter_id, parent_slug=p.get("parent_slug"),
                media_path=f"/memes/{p['language']}/media/{row.asset_id}/" if row.asset_id else None,
                license=p["license"], allow_remix=p["allow_remix"], allow_ai=p["allow_ai"],
                allow_story=p["allow_story"], status="published", created_at=datetime.now(timezone.utc), kind=p.get("kind", "work"))
    db.session.add(work)
    for asset in CommunityAsset.query.filter_by(submission_id=row.id).all():
        asset.approved = True
    row.status = "approved"
    from .heritage import capture_work_version, record_asset_evidence, record_contribution, record_work_upstreams
    from .models import RelationEdge
    primary_upstreams = [{"type": "entry", "slug": entry.slug, "relation_type": "depicts",
                          "license": (entry.details or {}).get("license", "unknown"),
                          "permissions": {key: bool((entry.details or {}).get(key))
                                          for key in ("allow_remix", "allow_ai", "allow_story")}}]
    if p.get("parent_slug"):
        parent_work = db.session.get(Work, p["parent_slug"])
        if parent_work:
            primary_upstreams.append({"type": "work", "slug": parent_work.slug,
                                      "relation_type": "derived_from", "license": parent_work.license,
                                      "permissions": {"allow_remix": parent_work.allow_remix,
                                                      "allow_ai": parent_work.allow_ai,
                                                      "allow_story": parent_work.allow_story}})
    all_upstreams = []
    seen_upstreams = set()
    for upstream in primary_upstreams + upstreams:
        identity = (upstream["type"], upstream["slug"])
        if identity not in seen_upstreams:
            seen_upstreams.add(identity)
            all_upstreams.append(upstream)
    record_work_upstreams(work, all_upstreams)
    for upstream in all_upstreams:
        db.session.add(RelationEdge(subject_type="work", subject_slug=work.slug,
                                    relation_type=upstream.get("relation_type", "derived_from"),
                                    object_type=upstream["type"], object_slug=upstream["slug"],
                                    created_by=row.submitter_id, status="approved"))
    capture_work_version(work, contributor_id=row.submitter_id, change_type="publication",
                         ai_used=bool(p.get("created_with_ai")), ai_known=bool(p.get("ai_known")),
                         ai_tool=p.get("ai_tool"), ai_method=p.get("ai_method"),
                         license_snapshot={"license": p["license"], "allow_remix": p["allow_remix"],
                                           "allow_ai": p["allow_ai"], "allow_story": p["allow_story"],
                                           "upstreams": all_upstreams})
    record_contribution("work", work.slug, row.submitter_id)
    for asset in CommunityAsset.query.filter_by(submission_id=row.id).all():
        asset_path = str(_hydrate_asset(asset))
        record_asset_evidence("work", work.slug, asset.id, asset_path, row.submitter_id,
                              p.get("asset_evidence"), bool(p.get("created_with_ai")),
                              public_path=f"/memes/{p['language']}/media/{asset.id}/",
                              ai_known=bool(p.get("ai_known")))
    return work


def _publish_character(row: CommunitySubmission, slug: str | None = None) -> Entry:
    """人工审核通过后建立角色档案并解锁其媒体。"""
    p = row.payload
    parent_entry = None
    if p.get("parent_character_slug"):
        parent_entry = db.session.get(Entry, p["parent_character_slug"])
        if not parent_entry or parent_entry.status != "published":
            raise ValueError("The parent character is no longer publicly approved")
    if p.get("parent_slug"):
        parent_work = db.session.get(Work, p["parent_slug"])
        if not parent_work or parent_work.status != "published":
            raise ValueError("The parent work is no longer publicly approved")
        if parent_work.license != p["license"] or not parent_work.allow_remix:
            raise ValueError("The parent work license does not authorize this derivative character")
        work_entry = db.session.get(Entry, parent_work.entry_slug)
        if parent_entry and parent_entry.slug != parent_work.entry_slug:
            raise ValueError("The parent work and character do not match")
        parent_entry = parent_entry or work_entry
    if depicts_real_people(parent_entry):
        raise ValueError("Real-person imagery is for reference only")
    if parent_entry:
        details = parent_entry.details or {}
        if details.get("license") != p["license"] or not details.get("allow_remix"):
            raise ValueError("The parent character license does not authorize this derivative")
        for field in ("allow_ai", "allow_story"):
            if p[field] and not details.get(field):
                raise ValueError(f"The parent character does not authorize {field[6:]} use")
        if p.get("created_with_ai") and not details.get("allow_ai"):
            raise ValueError("The parent character does not authorize AI creation")
    for item in p.get("upstream_permissions", []):
        if ((item.get("type") == "entry" and item.get("slug") == (parent_entry.slug if parent_entry else None)) or
                (item.get("type") == "work" and item.get("slug") == p.get("parent_slug"))):
            continue
        upstream = db.session.get(Work if item.get("type") == "work" else Entry, item.get("slug"))
        upstream_entry = db.session.get(Entry, upstream.entry_slug) if item.get("type") == "work" and upstream else upstream
        permissions = ({"license": upstream.license, "allow_remix": upstream.allow_remix,
                        "allow_ai": upstream.allow_ai, "allow_story": upstream.allow_story}
                       if item.get("type") == "work" and upstream else (upstream.details or {}) if upstream else {})
        if (not upstream or upstream.status != "published" or not upstream_entry or depicts_real_people(upstream_entry)
                or permissions.get("license") != p["license"] or not permissions.get("allow_remix")
                or (p.get("created_with_ai") and not permissions.get("allow_ai"))):
            raise ValueError("An additional upstream no longer authorizes this character derivative")
    entry_slug = slug or _slug(p["title"], f"character-{row.id}")
    if Entry.query.filter_by(slug=entry_slug).first():
        raise ValueError("That character slug already exists")
    entry = Entry(slug=entry_slug, kind="character", status="published", names={p["language"]: p["title"]},
                  summaries={p["language"]: p["body"]}, sources=[], owner_id=row.submitter_id,
                  details={"license": p["license"], "allow_remix": p["allow_remix"],
                           "allow_ai": p["allow_ai"], "allow_story": p["allow_story"],
                           "parent_entry_slug": parent_entry.slug if parent_entry else None,
                           "parent_work_slug": p.get("parent_slug"),
                           "media_path": next((f"/memes/{p['language']}/media/{a.id}/" for a in CommunityAsset.query.filter_by(submission_id=row.id).all() if a.role == "media"), None),
                           "proof_media": [f"/memes/{p['language']}/media/{a.id}/" for a in CommunityAsset.query.filter_by(submission_id=row.id).all() if a.role == "proof"]})
    db.session.add(entry)
    for asset in CommunityAsset.query.filter_by(submission_id=row.id).all():
        asset.approved = True
    row.status = "approved"
    from .heritage import capture_entry_version, record_asset_evidence, record_contribution
    capture_entry_version(entry, contributor_id=row.submitter_id, change_type="publication")
    record_contribution("entry", entry.slug, row.submitter_id)
    from .models import RelationEdge
    for upstream in p.get("upstream_permissions", []):
        db.session.add(RelationEdge(subject_type="entry", subject_slug=entry.slug,
                                    relation_type=upstream.get("relation_type", "derived_from"),
                                    object_type=upstream["type"], object_slug=upstream["slug"],
                                    created_by=row.submitter_id, status="approved"))
    for asset in CommunityAsset.query.filter_by(submission_id=row.id).all():
        asset_path = str(_hydrate_asset(asset))
        record_asset_evidence("entry", entry.slug, asset.id, asset_path, row.submitter_id,
                              p.get("asset_evidence"), bool(p.get("created_with_ai")),
                              public_path=f"/memes/{p['language']}/media/{asset.id}/",
                              ai_known=bool(p.get("ai_known")))
    return entry


def _requires_human(row: CommunitySubmission) -> bool:
    """识别动态图等 AI 未能完整判断的媒介，强制进入人工队列。"""
    return (row.submission_type == "story" or (row.payload or {}).get("kind") == "story" or
            any(asset.requires_human for asset in CommunityAsset.query.filter_by(submission_id=row.id).all()))


@bp.route("/<lang>/join/", methods=["GET", "POST"])
def join(lang):
    _lang(lang)
    if request.method == "POST":
        if request.form.get("website", "").strip():
            abort(400)
        handle = request.form.get("handle", "").strip().lower()
        if not handle.replace("_", "").replace("-", "").isalnum():
            flash("Handles may use letters, numbers, underscores, and hyphens.", "error")
            return render_template("community/form.html", lang=lang, mode="join")
        password = request.form.get("password", "")
        if not 3 <= len(handle) <= 40 or len(password) < 12:
            flash("Use a 3–40 character handle and a password of at least 12 characters.", "error")
        elif User.query.filter_by(handle=handle).first():
            flash("That handle is already taken.", "error")
        else:
            user = User(handle=handle, password_hash=generate_password_hash(password), role="member")
            db.session.add(user)
            db.session.commit()
            session.clear()
            session["uid"] = user.id
            return redirect(url_for("community.submit", lang=lang))
    return render_template("community/form.html", lang=lang, mode="join")


@bp.route("/<lang>/login/", methods=["GET", "POST"])
def login(lang):
    _lang(lang)
    if request.method == "POST":
        user = User.query.filter_by(handle=request.form.get("handle", "").strip().lower()).first()
        if user and check_password_hash(user.password_hash, request.form.get("password", "")):
            session.clear()
            session["uid"] = user.id
            return redirect(_safe_local_next(request.args.get("next")) or url_for("community.submit", lang=lang))
        flash("Invalid handle or password.", "error")
    return render_template("community/form.html", lang=lang, mode="login")


@bp.post("/<lang>/logout/")
def logout(lang):
    _lang(lang)
    session.clear()
    return redirect(url_for("community.login", lang=lang))


@bp.get("/<lang>/submissions/")
def my_submissions(lang):
    """显示当前作者投稿与 Wiki 修订的审核状态。"""
    _lang(lang)
    required = _login_required()
    if required:
        return required
    submissions = CommunitySubmission.query.filter_by(submitter_id=_user().id).order_by(CommunitySubmission.created_at.desc()).all()
    revisions = WikiRevision.query.filter_by(author_id=_user().id).order_by(WikiRevision.created_at.desc()).all()
    return render_template("community/status.html", lang=lang, submissions=submissions, revisions=revisions)


@bp.post("/<lang>/submissions/<int:item_id>/retry/")
def retry_screening(lang, item_id):
    """在审核服务恢复后重试仍处于私有隔离区的投稿。"""
    _lang(lang)
    required = _login_required()
    if required:
        return required
    row = db.session.get(CommunitySubmission, item_id)
    if not row or row.submitter_id != _user().id or row.status != "ai_blocked":
        abort(404)
    assets = CommunityAsset.query.filter_by(submission_id=row.id).all()
    paths = [str(_hydrate_asset(asset)) for asset in assets]
    ai_state, reason = _ai_moderate(row.payload, paths or None)
    row.ai_status, row.ai_reason = ai_state, reason
    if ai_state in {"passed", "flagged"}:
        row.status = "pending"
        if row.submission_type == "work" and (row.payload or {}).get("kind") == "work" and ai_state == "passed" and not _requires_human(row):
            try:
                _publish_work(row)
                flash("Your low-risk work is now published.", "success")
            except ValueError:
                row.status, row.ai_status = "pending", "flagged"
                flash("Upstream permission needs human review.", "success")
        else:
            flash("AI screening completed. Your submission is awaiting human review.", "success")
    elif ai_state == "prohibited":
        row.status = "ai_rejected"
        flash("The submission contains prohibited real-person likeness content.", "error")
    else:
        flash("AI screening is still unavailable. The submission remains private.", "error")
    db.session.commit()
    return redirect(url_for("community.my_submissions", lang=lang))


@bp.post("/<lang>/revisions/retry/<int:revision_id>/")
def retry_revision(lang, revision_id):
    """在审核服务恢复后重试仍处于私有隔离区的 Wiki 提案。"""
    _lang(lang)
    required = _login_required()
    if required:
        return required
    row = db.session.get(WikiRevision, revision_id)
    if not row or row.author_id != _user().id or row.status != "ai_blocked":
        abort(404)
    ai_state, reason = _ai_moderate({"type": "wiki_revision", "slug": row.entry_slug,
                                     "changes": row.changes, "sources": row.sources}, None)
    row.ai_status, row.ai_reason = ai_state, reason
    row.status = "pending" if ai_state in {"passed", "flagged"} else (
        "ai_rejected" if ai_state == "prohibited" else "ai_blocked")
    db.session.commit()
    flash("Proposal is awaiting moderator review." if row.status == "pending" else
          "AI screening did not clear the proposal; it remains private.", "success" if row.status == "pending" else "error")
    return redirect(url_for("community.my_submissions", lang=lang))


@bp.route("/<lang>/submit/", methods=["GET", "POST"])
def submit(lang):
    _lang(lang)
    required = _login_required()
    if required:
        return required
    if request.method == "POST":
        if request.form.get("website", "").strip():
            abort(400)
        kind = request.form.get("submission_type")
        title = request.form.get("title", "").strip()
        body = request.form.get("body", "").strip()
        if kind not in {"character", "work", "story"} or not title or not body:
            flash("Choose a submission type and provide a title and description.", "error")
            return render_template("community/submit.html", lang=lang)
        if request.form.get("fictional_confirmation") != "yes":
            flash("Confirm that the submission does not use a real person's likeness.", "error")
            return render_template("community/submit.html", lang=lang)
        if request.form.get("real_person_likeness") == "yes":
            flash("Real-person likenesses cannot be submitted for remix or story generation.", "error")
            return render_template("community/submit.html", lang=lang)
        license_name = request.form.get("license", "")
        if license_name not in LICENSES:
            flash("Select a supported license.", "error")
            return render_template("community/submit.html", lang=lang)
        allow_remix = request.form.get("allow_remix") == "yes"
        allow_ai = request.form.get("allow_ai") == "yes"
        allow_story = request.form.get("allow_story") == "yes"
        ai_declaration = request.form.get("ai_used", "")
        created_with_ai = ai_declaration == "yes" or request.form.get("created_with_ai") == "yes"
        ai_known = ai_declaration in {"yes", "no"} or request.form.get("created_with_ai") == "yes"
        if allow_ai and not allow_remix:
            flash("AI adaptations require remix permission.", "error")
            return render_template("community/submit.html", lang=lang)
        if license_name == "All-Rights-Reserved" and (allow_remix or allow_ai or allow_story):
            flash("All Rights Reserved cannot be combined with reuse permissions.", "error")
            return render_template("community/submit.html", lang=lang)
        asset_source_url = request.form.get("asset_source_url", "").strip()
        if asset_source_url and not asset_source_url.startswith("https://"):
            flash("Asset source URLs must use HTTPS.", "error")
            return render_template("community/submit.html", lang=lang)
        payload = {"title": title, "body": body, "language": lang, "license": license_name,
                   "allow_remix": allow_remix, "allow_ai": allow_ai, "allow_story": allow_story,
                   "kind": kind,
                   "created_with_ai": created_with_ai, "ai_known": ai_known,
                   "ai_tool": request.form.get("ai_tool", "").strip()[:160],
                   "ai_method": request.form.get("ai_method", "").strip()[:250],
                   "asset_evidence": {"source_url": asset_source_url[:1000],
                                      "source_title": request.form.get("asset_source_title", "").strip()[:250],
                                      "credit": request.form.get("asset_credit", "").strip()[:250],
                                      "rights": request.form.get("asset_rights", "").strip()[:250],
                                      "ai_tool": request.form.get("ai_tool", "").strip()[:160]},
                   "parent_slug": request.form.get("parent_slug", "").strip() or None,
                   "character_slug": (request.form.get("character_slug", "").strip() or None) if kind in {"work", "story"} else None,
                   "parent_character_slug": request.form.get("parent_character_slug", "").strip() or None,
                   "source_permission_confirm": request.form.get("source_permission_confirm") == "yes"}
        upstream_permissions = []
        if (any(payload.get(key) for key in ("parent_slug", "character_slug", "parent_character_slug")) or
                request.form.get("additional_upstreams", "").strip()) and not payload["source_permission_confirm"]:
            flash("Confirm that you have permission to use the selected source.", "error")
            return render_template("community/submit.html", lang=lang)
        if kind in {"work", "story"} and not payload.get("character_slug"):
            flash("Works must be connected to a publicly approved character.", "error")
            return render_template("community/submit.html", lang=lang)
        for parent_key in ("parent_slug", "character_slug", "parent_character_slug"):
            parent_slug = payload[parent_key]
            if parent_slug:
                is_work = parent_key == "parent_slug"
                parent = db.session.get(Work if is_work else Entry, parent_slug)
                source_entry = db.session.get(Entry, parent.entry_slug) if is_work and parent else parent
                if depicts_real_people(source_entry):
                    flash(L("Real-person templates are for documentation only.","真人模板仅供建档与考证。","Las plantillas con personas reales son solo documentales.","Modelos com pessoas reais são apenas documentais.","Les modèles avec des personnes réelles sont documentaires.","実在人物のテンプレートは資料閲覧専用です。","실제 인물 템플릿은 기록 전용입니다."), "error")
                    return render_template("community/submit.html", lang=lang)
                if not parent or parent.status != "published":
                    flash("The selected parent or character must be publicly approved.", "error")
                    return render_template("community/submit.html", lang=lang)
                if is_work and parent.entry_slug != payload.get("character_slug"):
                    flash("The parent work must belong to the selected character.", "error")
                    return render_template("community/submit.html", lang=lang)
                permissions = (parent.details or {}) if isinstance(parent, Entry) else {
                    "license": parent.license,
                    "allow_remix": parent.allow_remix,
                    "allow_ai": parent.allow_ai,
                    "allow_story": parent.allow_story,
                }
                inherited_license = permissions.get("license")
                if kind in {"work", "story"} and (not inherited_license or inherited_license != license_name):
                    flash("The work must keep the exact license of its character and parent work.", "error")
                    return render_template("community/submit.html", lang=lang)
                if kind == "character" and parent_key == "parent_slug":
                    if inherited_license != license_name or not permissions.get("allow_remix", False):
                        flash("The parent work license does not allow this derivative character.", "error")
                        return render_template("community/submit.html", lang=lang)
                    if payload.get("parent_character_slug") and parent.entry_slug != payload["parent_character_slug"]:
                        flash("The parent work and parent character must belong together.", "error")
                        return render_template("community/submit.html", lang=lang)
                if kind in {"work", "story"} and not permissions.get("allow_remix", False):
                    flash("The character or parent work does not allow derivative work.", "error")
                    return render_template("community/submit.html", lang=lang)
                if kind == "character" and parent_key == "parent_character_slug":
                    if inherited_license != license_name or not permissions.get("allow_remix", False):
                        flash("The parent character license does not allow this derivative character.", "error")
                        return render_template("community/submit.html", lang=lang)
                if allow_remix and not permissions.get("allow_remix", False):
                    flash("The parent license does not allow remixing.", "error")
                    return render_template("community/submit.html", lang=lang)
                if allow_ai and not permissions.get("allow_ai", False):
                    flash("The parent license does not allow AI adaptation.", "error")
                    return render_template("community/submit.html", lang=lang)
                if payload["created_with_ai"] and not permissions.get("allow_ai", False):
                    flash("The selected source does not permit AI-created derivatives.", "error")
                    return render_template("community/submit.html", lang=lang)
                if allow_story and not permissions.get("allow_story", False):
                    flash("The parent license does not allow story use.", "error")
                    return render_template("community/submit.html", lang=lang)
                if kind == "story" and not permissions.get("allow_story", False):
                    flash("The character or parent work does not allow story use.", "error")
                    return render_template("community/submit.html", lang=lang)
                upstream_type = "work" if is_work else "entry"
                if not any(item["type"] == upstream_type and item["slug"] == parent.slug
                           for item in upstream_permissions):
                    upstream_permissions.append({"type": upstream_type, "slug": parent.slug,
                                                  "relation_type": "derived_from" if is_work else "depicts",
                                                  "license": inherited_license,
                                                  "permissions": {key: bool(permissions.get(key))
                                                                  for key in ("allow_remix", "allow_ai", "allow_story")}})
        for upstream_line in request.form.get("additional_upstreams", "").splitlines():
            upstream_line = upstream_line.strip()
            if not upstream_line:
                continue
            if ":" not in upstream_line:
                flash("Additional sources must use entry:slug or work:slug.", "error")
                return render_template("community/submit.html", lang=lang)
            upstream_type, upstream_slug = upstream_line.split(":", 1)
            upstream_type, upstream_slug = upstream_type.strip(), upstream_slug.strip()
            if upstream_type not in {"entry", "work"} or not upstream_slug or len(upstream_slug) > 160:
                flash("Additional sources must use entry:slug or work:slug.", "error")
                return render_template("community/submit.html", lang=lang)
            if any(item["type"] == upstream_type and item["slug"] == upstream_slug for item in upstream_permissions):
                continue
            upstream = db.session.get(Work if upstream_type == "work" else Entry, upstream_slug)
            upstream_entry = db.session.get(Entry, upstream.entry_slug) if upstream_type == "work" and upstream else upstream
            if not upstream or upstream.status != "published" or not upstream_entry or depicts_real_people(upstream_entry):
                flash("Every additional source must be publicly approved and reusable.", "error")
                return render_template("community/submit.html", lang=lang)
            permissions = ({"license": upstream.license, "allow_remix": upstream.allow_remix,
                            "allow_ai": upstream.allow_ai, "allow_story": upstream.allow_story}
                           if upstream_type == "work" else (upstream.details or {}))
            if permissions.get("license") != license_name or not permissions.get("allow_remix"):
                flash("Each additional source must allow remixing under the same license.", "error")
                return render_template("community/submit.html", lang=lang)
            if payload["created_with_ai"] and not permissions.get("allow_ai"):
                flash("Each additional source must permit AI-created derivatives.", "error")
                return render_template("community/submit.html", lang=lang)
            if kind == "story" and not permissions.get("allow_story"):
                flash("Each additional source must permit story use.", "error")
                return render_template("community/submit.html", lang=lang)
            upstream_permissions.append({"type": upstream_type, "slug": upstream_slug,
                                         "relation_type": "derived_from", "license": permissions.get("license"),
                                         "permissions": {key: bool(permissions.get(key))
                                                         for key in ("allow_remix", "allow_ai", "allow_story")}})
        payload["upstream_permissions"] = upstream_permissions
        recent = CommunitySubmission.query.filter(
            CommunitySubmission.submitter_id == _user().id,
            CommunitySubmission.created_at >= datetime.now(timezone.utc) - timedelta(hours=1),
        ).count()
        if recent >= 5:
            flash("Submission limit reached. Try again in an hour.", "error")
            return render_template("community/submit.html", lang=lang)
        image = request.files.get("media")
        proof_files = request.files.getlist("proofs") if kind == "character" else []
        if len(proof_files) > 3:
            flash("Attach at most three character reference views.", "error")
            return render_template("community/submit.html", lang=lang)
        try:
            saved = _save_upload(image)
            proofs = [_save_upload(item) for item in proof_files if item and item.filename]
        except ValueError as exc:
            flash(str(exc), "error")
            return render_template("community/submit.html", lang=lang)
        row = CommunitySubmission(submitter_id=_user().id, submission_type=kind, payload=payload)
        db.session.add(row)
        db.session.flush()
        asset_specs = ([(*saved, "media")] if saved else []) + [(*proof, "proof") for proof in proofs]
        asset_paths = []
        for stored, mime, _original, requires_human, role in asset_specs:
            asset = CommunityAsset(id=str(uuid.uuid4()), submission_id=row.id, stored_name=stored,
                                   mime_type=mime, role=role, requires_human=requires_human)
            db.session.add(asset)
            row.asset_ids = (row.asset_ids or []) + [asset.id]
            if not row.asset_id or role == "media":
                row.asset_id = asset.id
            asset_paths.append(str(_asset_path(asset)))
        ai_state, reason = _ai_moderate(payload, asset_paths or None)
        row.ai_status, row.ai_reason = ai_state, reason
        row.status = "pending" if ai_state in {"passed", "flagged"} else ("ai_rejected" if ai_state == "prohibited" else "ai_blocked")
        if row.status == "ai_blocked":
            flash("AI screening is unavailable. Your submission stays private and can be retried from its status page.", "error")
        elif row.status == "ai_rejected":
            flash("AI screening identified a prohibited real-person likeness. The submission was not published.", "error")
        elif kind == "work" and ai_state == "passed" and not _requires_human(row):
            try:
                _publish_work(row)
                flash("Your low-risk work is published.", "success")
            except ValueError as exc:
                row.status, row.ai_status, row.ai_reason = "pending", "flagged", str(exc)
                flash("Upstream permissions changed, so the work is awaiting human review.", "success")
        else:
            flash("AI screening is complete. Your submission is awaiting human review.", "success")
        db.session.commit()
        return redirect(url_for("community.my_submissions", lang=lang))
    return render_template("community/submit.html", lang=lang,
                           default_type=request.args.get("type", "character"),
                           default_character_slug=request.args.get("entry", ""),
                           default_parent_slug=request.args.get("parent") or request.args.get("source_slug", ""),
                           default_license=request.args.get("license", "CC-BY-4.0"))


@bp.route("/<lang>/revisions/<slug>/", methods=["GET", "POST"])
def revisions(lang, slug):
    _lang(lang)
    required = _login_required()
    if required:
        return required
    entry = db.session.get(Entry, slug)
    if not entry or entry.status not in {"basic", "published"}:
        abort(404)
    if request.method == "POST":
        if request.form.get("website", "").strip():
            abort(400)
        recent = WikiRevision.query.filter(
            WikiRevision.author_id == _user().id,
            WikiRevision.created_at >= datetime.now(timezone.utc) - timedelta(hours=1),
        ).count()
        if recent >= 10:
            flash("Revision limit reached. Try again in an hour.", "error")
            return render_template("community/revisions.html", lang=lang, entry=entry)
        mode = request.form.get("record_mode", "history")
        owner_edit = entry.owner_id == _user().id
        if mode not in {"canon", "history"} or (mode == "canon" and not owner_edit):
            abort(403)
        language = lang
        claims = {key: request.form.get(key, "").strip() for key in ("name", "summary") if request.form.get(key, "").strip()}
        relation_slugs = request.form.getlist("relation_slug")
        relation_labels = request.form.getlist("relation_label")
        relations = []
        for related_slug, label in zip(relation_slugs, relation_labels):
            related_slug, label = related_slug.strip(), label.strip()
            if related_slug or label:
                related = db.session.get(Entry, related_slug)
                if not related_slug or related_slug == slug or not label or not related or related.status not in {"basic", "published"}:
                    flash("Each relation needs another public entry slug and a label.", "error")
                    return render_template("community/revisions.html", lang=lang, entry=entry)
                relations.append({"entry_slug": related_slug, "label": {language: label}, "language": language})
        sources = []
        titles, urls = request.form.getlist("source_title"), request.form.getlist("source_url")
        for title, url in zip(titles, urls):
            if title.strip() or url.strip():
                if not title.strip() or not url.strip() or not url.startswith("https://"):
                    flash("Each source needs a title and an HTTPS URL.", "error")
                    return render_template("community/revisions.html", lang=lang, entry=entry)
                sources.append({"title": title.strip(), "url": url.strip()})
        if not claims and not relations:
            flash("Add a canon change, observed history, or sourced relation.", "error")
        elif mode == "history" and not sources:
            flash("Community history must include at least one source.", "error")
        elif relations and not sources:
            flash("Relation edges must include at least one source.", "error")
        else:
            current_version = db.session.query(db.func.max(WikiRevision.version)).filter_by(entry_slug=slug).scalar() or 0
            changes = {"language": language, "claims": claims, "relations": relations}
            row = WikiRevision(entry_slug=slug, author_id=_user().id,
                               revision_type="owner" if owner_edit else "sourced-community",
                               record_mode=mode, language=language, base_version=current_version,
                               changes=changes, sources=sources)
            ai_state, reason = _ai_moderate({"type": "wiki_revision", "slug": slug,
                                             "language": language, "mode": mode,
                                             "changes": changes, "sources": sources}, None)
            row.ai_status, row.ai_reason = ai_state, reason
            row.status = "pending" if ai_state in {"passed", "flagged"} else ("ai_rejected" if ai_state == "prohibited" else "ai_blocked")
            db.session.add(row)
            db.session.commit()
            flash("Proposal is awaiting moderator review." if row.status == "pending" else "AI screening is unavailable; the proposal remains private and can be retried.", "success" if row.status == "pending" else "error")
            return redirect(url_for("community.my_submissions", lang=lang))
    return render_template("community/revisions.html", lang=lang, entry=entry)


@bp.get("/<lang>/revision-history/<slug>/")
def revision_history(lang, slug):
    _lang(lang)
    entry = db.session.get(Entry, slug)
    if not entry or entry.status not in {"basic", "published"}:
        abort(404)
    rows = WikiRevision.query.filter_by(entry_slug=slug, status="approved").order_by(WikiRevision.version.desc()).all()
    return render_template("community/history.html", lang=lang, entry=entry, revisions=rows)


@bp.get("/<lang>/review/")
def review_queue(lang):
    _lang(lang)
    moderator = _editorial_reviewer()
    submissions = [] if moderator.role == "editor" else CommunitySubmission.query.filter_by(status="pending").filter(
        CommunitySubmission.submitter_id != moderator.id).order_by(CommunitySubmission.created_at.asc()).all()
    revisions = WikiRevision.query.filter(
        (WikiRevision.status == "pending") | ((WikiRevision.record_mode == "weekly") &
                                              (WikiRevision.status == "ai_blocked")),
        WikiRevision.author_id != moderator.id).order_by(WikiRevision.created_at.asc()).all()
    assets = {item.id: CommunityAsset.query.filter_by(submission_id=item.id).all() for item in submissions}
    if moderator.role == "editor":
        revisions = [row for row in revisions if row.record_mode not in {"weekly", "exhibit"}]
        covers = []
    else:
        from .cover_queue import CoverReview
        covers = CoverReview.query.filter(CoverReview.state.in_(("pending", "unregistered", "inspect", "missing", "deferred"))).all()
    return render_template("community/review.html", lang=lang, submissions=submissions,
                           revisions=revisions, assets=assets, covers=covers)


@bp.post("/<lang>/review/submissions/<int:item_id>/")
def review_submission(lang, item_id):
    _lang(lang)
    moderator = _moderator()
    row = db.session.get(CommunitySubmission, item_id)
    if not row or row.status != "pending" or row.submitter_id == moderator.id or row.ai_status not in {"passed", "flagged"}:
        abort(404)
    if _blocked_previous_reviewer("community-submission", row.id, moderator.id):
        abort(403)
    action = request.form.get("action")
    if action not in {"approve", "reject"}:
        abort(400)
    if action == "approve":
        requested_slug = request.form.get("slug", "").strip() or None
        if requested_slug and (not _valid_public_slug(requested_slug) or
                               (row.submission_type == "character" and db.session.get(Entry, requested_slug)) or
                               (row.submission_type != "character" and db.session.get(Work, requested_slug))):
            flash("Use a unique lowercase slug with letters, numbers, and single hyphens.", "error")
            return redirect(url_for("community.review_queue", lang=lang))
        try:
            if row.submission_type == "character":
                _publish_character(row, requested_slug)
            else:
                _publish_work(row, requested_slug)
        except ValueError as exc:
            db.session.rollback()
            flash(str(exc), "error")
            return redirect(url_for("community.review_queue", lang=lang))
    else:
        row.status = "rejected"
    row.reviewed_by, row.reviewed_at = moderator.id, datetime.now(timezone.utc)
    row.review_note = request.form.get("note", "")[:1000]
    from .heritage import _review_event
    _review_event("community-submission", row.id, moderator.id, action, row.review_note)
    db.session.commit()
    return redirect(url_for("community.review_queue", lang=lang))


@bp.post("/<lang>/review/revisions/<int:revision_id>/")
def review_revision(lang, revision_id):
    _lang(lang)
    moderator = _editorial_reviewer()
    row = WikiRevision.query.filter_by(id=revision_id).with_for_update().first()
    if not row or row.status != "pending" or row.author_id == moderator.id or row.ai_status not in {"passed", "flagged"}:
        abort(404)
    if moderator.role == "editor" and row.record_mode in {"weekly", "exhibit"}:
        abort(403)
    if _blocked_previous_reviewer("wiki-revision", row.id, moderator.id):
        abort(403)
    if request.form.get("action") not in {"approve", "reject"}:
        abort(400)
    if request.form["action"] == "approve":
        entry = Entry.query.filter_by(slug=row.entry_slug).with_for_update().first()
        if not entry or entry.status not in {"basic", "published"}:
            abort(404)
        current_version = db.session.query(db.func.max(WikiRevision.version)).filter_by(entry_slug=row.entry_slug).scalar() or 0
        if current_version != row.base_version:
            row.status = "conflict"
            row.reviewed_by, row.reviewed_at = moderator.id, datetime.now(timezone.utc)
            row.review_note = "Stale proposal: refresh against the latest approved revision."
            db.session.commit()
            flash("This proposal was based on an older version and needs to be resubmitted.", "error")
            return redirect(url_for("community.review_queue", lang=lang))
        changes = dict(row.changes or {})
        claims = changes.get("claims", {})
        relations = changes.get("relations", [])
        if row.record_mode == "weekly":
            from .weekly_drafts import approve_weekly
            approve_weekly(entry, row)
        elif row.record_mode == "exhibit":
            curator = db.session.get(User, row.author_id)
            if row.revision_type != "museum-editorial" or not curator or curator.role != "archive":
                abort(403)
            entry.details = {**entry.details, "catalog_sections": changes["sections"]}
            entry.status = "published"
        elif row.record_mode == "canon":
            if entry.owner_id != row.author_id:
                abort(403)
            if "name" in claims:
                names = dict(entry.names or {})
                names[row.language] = claims["name"]
                entry.names = names
            if "summary" in claims:
                summaries = dict(entry.summaries or {})
                summaries[row.language] = claims["summary"]
                entry.summaries = summaries
            if row.sources:
                entry.sources = list(entry.sources or []) + list(row.sources)
        else:
            details = dict(entry.details or {})
            history = list(details.get("community_history", []))
            history.append({"version": current_version + 1, "language": row.language,
                            "claims": claims, "relations": relations, "sources": row.sources,
                            "author_id": row.author_id})
            details["community_history"] = history
            entry.details = details
            if entry.status == "basic" and row.sources and not details.get("discovery"):
                entry.status = "published"
        if relations:
            details = dict(entry.details or {})
            relation_edges = list(details.get("relations", []))
            for relation in relations:
                related = db.session.get(Entry, relation["entry_slug"])
                if not related or related.status not in {"basic", "published"}:
                    abort(409)
                relation_edges.append({**relation, "sources": list(row.sources), "revision": current_version + 1})
            details["relations"] = relation_edges
            entry.details = details
        row.version = current_version + 1
        row.status = "approved"
    else:
        row.status = "rejected"
    row.reviewed_by, row.reviewed_at = moderator.id, datetime.now(timezone.utc)
    row.review_note = request.form.get("note", "")[:1000]
    from .heritage import capture_entry_version, _review_event
    if row.status == "approved" and row.sources:
        from .models import HeritageFact, RelationEdge, SourceEvidence
        evidence_rows = []
        for source in row.sources:
            evidence = SourceEvidence(target_type="entry", target_slug=row.entry_slug,
                                      field_name=row.record_mode, title=source["title"], url=source["url"],
                                      created_by=row.author_id, status="approved")
            db.session.add(evidence)
            evidence_rows.append(evidence)
        db.session.flush()
        for claim_key, claim_value in claims.items():
            db.session.add(HeritageFact(target_type="entry", target_slug=row.entry_slug,
                                        key=claim_key, language=row.language, value=str(claim_value),
                                        version=row.version, evidence_id=evidence_rows[0].id,
                                        created_by=row.author_id, reviewed_by=moderator.id, status="approved"))
        for relation in relations:
            db.session.add(RelationEdge(subject_type="entry", subject_slug=row.entry_slug,
                                        relation_type="sourced_relation", object_type="entry",
                                        object_slug=relation["entry_slug"], evidence_id=evidence_rows[0].id,
                                        created_by=row.author_id, status="approved"))
    if row.status == "approved":
        capture_entry_version(entry, contributor_id=row.author_id, reviewer_id=moderator.id,
                              revision_id=row.id, change_type=row.record_mode)
    _review_event("wiki-revision", row.id, moderator.id,
                  "approve" if row.status == "approved" else "reject", row.review_note)
    db.session.commit()
    return redirect(url_for("community.review_queue", lang=lang))


@bp.get("/<lang>/review/media/<asset_id>/")
def review_media(lang, asset_id):
    _lang(lang)
    _moderator()
    asset = db.session.get(CommunityAsset, asset_id)
    if not asset:
        abort(404)
    path = _hydrate_asset(asset)
    return send_from_directory(path.parent, path.name, mimetype=asset.mime_type, max_age=0)


@bp.get("/<lang>/media/<asset_id>/")
def approved_media(lang, asset_id):
    _lang(lang)
    asset = db.session.get(CommunityAsset, asset_id)
    if not asset or not asset.approved:
        abort(404)
    path = _hydrate_asset(asset)
    return send_from_directory(path.parent, path.name, mimetype=asset.mime_type, max_age=3600)


@bp.get("/<lang>/plates/<slug>/<angle>/<digest>/")
def weekly_plate(lang, slug, angle, digest):
    """私有预览核对权限，公开展图逐次核对已批准的原件指纹。"""
    from hashlib import sha256
    from io import BytesIO
    from flask import send_file
    from .weekly_drafts import view_path
    _lang(lang)
    entry = db.session.get(Entry, slug)
    if not entry or entry.kind != "character" or depicts_real_people(entry):
        abort(404)
    if "revision" in request.args:
        _moderator()
        row = db.session.get(WikiRevision, request.args.get("revision", type=int)) if request.args.get("revision", type=int) else None
        if (not row or row.entry_slug != slug or row.record_mode != "weekly"
                or row.status not in ("ai_blocked", "pending")):
            abort(404)
        model = row.changes.get("model")
    else:
        model = entry.details.get("approved_model")
        if entry.status != "published" or not model or model["state"] != "approved":
            abort(404)
    for view in (model or {}).get("views", []):
        if view["angle"] == angle and view["sha256"] == digest:
            path = view_path(view)
            try:
                with path.open("rb") as src:
                    raw = src.read(12 * 1024 * 1024 + 1)
            except OSError:
                abort(404)
            if sha256(raw).hexdigest() != digest:
                abort(404)
            return send_file(BytesIO(raw), download_name=angle + path.suffix)
    abort(404)


@bp.post("/<lang>/review/covers/<slug>/")
def review_cover(lang, slug):
    """独立复审开放许可或经管理员登记的新图源。审核角色文字不会自动放行图片。"""
    from PIL import Image
    import requests
    from .cover_queue import CoverReview, install_cover
    from .covers import eligible
    _lang(lang)
    moderator = _moderator()
    entry = db.session.get(Entry, slug, with_for_update=True)
    row = db.session.get(CoverReview, slug, with_for_update=True)
    if (not entry or not eligible(entry) or not row or row.state not in ("pending", "unregistered")
            or row.qid != entry.details.get("qid")):
        abort(404)
    if request.form.get("digest") != row.digest():
        abort(409)
    if request.form.get("action") == "approve" and request.form.get("verified") == "yes":
        try:
            install_cover(entry, row.candidate)
        except (ValueError, TypeError, KeyError, OSError, requests.RequestException, Image.DecompressionBombError):
            abort(409)
        row.state = "approved"
    elif request.form.get("action") == "reject":
        row.state = "rejected"
    else:
        abort(400)
    row.reviewed_by = moderator.id
    db.session.commit()
    return redirect(url_for("community.review_queue", lang=lang))
