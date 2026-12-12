"""保存馆藏来源、权利快照、版本、纠错与申诉记录。"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import click
from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for

from . import translate as L
from .models import (AIUsageDeclaration, AssetEvidence, ContributionCredit, Entry, EntryVersion, HeritageCase,
                     HeritageFact, HeritageReviewEvent, RelationEdge, SourceEvidence, User, Work,
                     WorkUpstream, WorkVersion, db, now)

bp = Blueprint("heritage", __name__, template_folder="templates")
LANGUAGES = ("en", "zh", "es", "pt", "fr", "ja", "ko")
ENTRY_FIELDS = {"name", "summary"}
WORK_FIELDS = {"title", "body"}
CURATED_RELATION_TYPES = {
    ("darth-vader", "yoda"): "narrative_connection",
    ("yoda", "darth-vader"): "narrative_connection",
    ("yoda", "grogu"): "same_species",
    ("distracted-boyfriend", "distracted-girlfriend"): "related_stock_photo",
    ("milky-frog", "milk-dragon"): "reported_origin_hypothesis",
    ("milky-frog", "milk-egg"): "catalogued_variant",
    ("nai-wa-codex-pet", "milky-frog"): "pixel_adaptation",
    ("milk-egg", "milky-frog"): "variant_of",
}


def _lang(lang: str) -> str:
    """限制到博物馆现有语言路径。"""
    if lang not in LANGUAGES:
        abort(404)
    return lang


def _user() -> User | None:
    """读取当前会话对应的账户。"""
    user_id = session.get("uid")
    return db.session.get(User, user_id) if user_id else None


def _public_target(target_type: str, slug: str):
    """只解析公开的角色档案或作品。"""
    if target_type == "entry":
        target = db.session.get(Entry, slug)
        if not target or target.status not in {"basic", "published"}:
            abort(404)
        return target
    if target_type == "work":
        target = db.session.get(Work, slug)
        entry = db.session.get(Entry, target.entry_slug) if target else None
        if not target or target.status != "published" or not entry or entry.status != "published":
            abort(404)
        return target
    abort(404)


def _https_url(value: str) -> bool:
    """只接受绝对 HTTPS 来源链接。"""
    parsed = urlparse(value or "")
    return parsed.scheme == "https" and bool(parsed.netloc) and not parsed.username and not parsed.password


def _record_ai_usage(target_type: str, target_slug: str, version: int,
                     used: bool | None, tool: str | None, method: str | None,
                     declared_by: int | None, asset_id: str | None = None) -> AIUsageDeclaration:
    """幂等记录内容版本或资产的 AI 使用声明，未记录保持未知。"""
    row = AIUsageDeclaration.query.filter_by(target_type=target_type, target_slug=target_slug,
                                             version=version, asset_id=asset_id).first()
    if row:
        return row
    row = AIUsageDeclaration(target_type=target_type, target_slug=target_slug, version=version,
                             asset_id=asset_id, used=used, tool=(tool or "")[:160] or None,
                             method=(method or "")[:250] or None, declared_by=declared_by)
    db.session.add(row)
    return row


def _entry_snapshot(entry: Entry) -> dict:
    """生成可复核的角色档案快照。"""
    return {"slug": entry.slug, "kind": entry.kind, "status": entry.status,
            "names": dict(entry.names or {}), "summaries": dict(entry.summaries or {}),
            "sources": list(entry.sources or []), "details": dict(entry.details or {}),
            "owner_id": entry.owner_id}


def capture_entry_version(entry: Entry, contributor_id: int | None = None,
                          reviewer_id: int | None = None, revision_id: int | None = None,
                          change_type: str = "publication") -> EntryVersion:
    """追加角色档案版本；相同快照重复调用时复用已有版本。"""
    snapshot = _entry_snapshot(entry)
    latest = EntryVersion.query.filter_by(entry_slug=entry.slug).order_by(EntryVersion.version.desc()).first()
    if latest and latest.snapshot == snapshot:
        return latest
    row = EntryVersion(entry_slug=entry.slug, version=(latest.version + 1 if latest else 1),
                       snapshot=snapshot, contributor_id=contributor_id, reviewer_id=reviewer_id,
                       revision_id=revision_id, change_type=change_type)
    db.session.add(row)
    return row


def _work_snapshot(work: Work) -> dict:
    """生成作品当前字段的不可变快照。"""
    return {"slug": work.slug, "entry_slug": work.entry_slug, "title": work.title,
            "body": work.body, "language": work.language, "author_id": work.author_id,
            "parent_slug": work.parent_slug, "media_path": work.media_path,
            "license": work.license, "allow_remix": work.allow_remix,
            "allow_ai": work.allow_ai, "allow_story": work.allow_story,
            "status": work.status, "kind": work.kind}


def _localized_value(value, lang: str) -> str:
    """从多语言 JSON 中选择当前语言并回退到英语或首个可用值。"""
    if isinstance(value, dict):
        return str(value.get(lang) or value.get("en") or next(iter(value.values()), ""))
    return str(value or "")


def _version_label(change_type: str, lang: str) -> str:
    """将内部修订类别转成用户可读的本地化标签。"""
    labels = {
        "publication": L("Published", "首次发布", "Publicado", "Publicado", "Publié", "公開", "게시"),
        "edit": L("Reviewed edit", "审核后修订", "Edición revisada", "Edição revisada", "Modification vérifiée", "審査済みの編集", "검토된 수정"),
        "correction": L("Sourced correction", "来源纠错", "Corrección con fuente", "Correção com fonte", "Correction sourcée", "出典付き訂正", "출처 기반 수정"),
        "legacy-index": L("Catalogued version", "馆藏版本快照", "Versión catalogada", "Versão catalogada", "Version cataloguée", "収蔵版の記録", "목록 등록 버전"),
        "legacy-baseline": L("Initial snapshot", "初始版本快照", "Instantánea inicial", "Snapshot inicial", "Instantané initial", "初期スナップショット", "초기 스냅샷"),
        "canon": L("Canon update", "设定修订", "Actualización del canon", "Atualização do cânone", "Mise à jour du canon", "設定の更新", "설정 업데이트"),
        "history": L("Sourced history", "来源历史记录", "Historial con fuentes", "Histórico com fontes", "Historique sourcé", "出典付き履歴", "출처가 있는 기록"),
    }
    return labels.get(change_type, L("Reviewed update", "审核修订", "Actualización revisada", "Atualização revisada", "Mise à jour vérifiée", "審査済み更新", "검토된 업데이트"))


def _relation_label(relation_type: str, lang: str) -> str:
    """将关系代码映射为不暴露内部字段名的本地化说明。"""
    labels = {
        "depicts": L("Character or template", "角色或模板", "Personaje o plantilla", "Personagem ou modelo", "Personnage ou modèle", "キャラクターまたはテンプレート", "캐릭터 또는 템플릿"),
        "derived_from": L("Derived from", "衍生自", "Derivado de", "Derivado de", "Dérivé de", "派生元", "파생 출처"),
        "narrative_connection": L("Story connection", "故事关联", "Conexión narrativa", "Conexão narrativa", "Lien narratif", "物語上のつながり", "이야기 연결"),
        "same_species": L("Same species", "同一种族", "Misma especie", "Mesma espécie", "Même espèce", "同じ種族", "같은 종"),
        "related_stock_photo": L("Related stock photograph", "相关图库照片", "Fotografía de stock relacionada", "Foto de stock relacionada", "Photo de stock associée", "関連するストック写真", "관련 스톡 사진"),
        "reported_origin_hypothesis": L("Reported origin connection", "媒体报道的起源关联", "Origen señalado por medios", "Origem apontada pela imprensa", "Origine rapportée par des médias", "報道で示された起源の関連", "언론에서 언급된 기원 관계"),
        "catalogued_variant": L("Catalogued variant", "馆藏变体", "Variante catalogada", "Variante catalogada", "Variante cataloguée", "収蔵された変種", "수록된 변형"),
        "variant_of": L("Variant of", "变体自", "Variante de", "Variante de", "Variante de", "次の変種", "다음의 변형"),
        "pixel_adaptation": L("Pixel adaptation of", "像素改编自", "Adaptación pixelada de", "Adaptação em pixels de", "Adaptation pixelisée de", "ドット絵による改作", "픽셀 각색"),
        "sourced_relation": L("Sourced relation", "带来源的关系", "Relación con fuente", "Relação com fonte", "Relation sourcée", "出典付きの関係", "출처가 있는 관계"),
        "documented_relation": L("Documented relation", "有记录的关联", "Relación documentada", "Relação documentada", "Relation documentée", "記録された関係", "기록된 관계"),
    }
    return labels.get(relation_type, L("Related source", "关联来源", "Fuente relacionada", "Fonte relacionada", "Source associée", "関連資料", "관련 출처"))


def _public_sources(target_type: str, target_slug: str, snapshot_sources=None) -> list[dict]:
    """只向公开历史展示有效 HTTPS 来源，不暴露投稿或内部存储信息。"""
    rows = []
    seen = set()
    for source in snapshot_sources or []:
        if isinstance(source, dict) and source.get("title") and _https_url(source.get("url")):
            key = (source["title"], source["url"])
            if key not in seen:
                rows.append({"title": str(source["title"]), "url": source["url"], "status": "catalogued"})
                seen.add(key)
    for source in SourceEvidence.query.filter_by(target_type=target_type, target_slug=target_slug).all():
        if source.status not in {"approved", "catalogued", "claimed"} or not source.title or not _https_url(source.url):
            continue
        key = (source.title, source.url)
        if key not in seen:
            rows.append({"title": source.title, "url": source.url, "status": source.status})
            seen.add(key)
    return rows


def _public_contributor(contributor_id: int | None, lang: str) -> dict | None:
    """将内部贡献者引用转换为公开账号链接，不输出数据库 ID。"""
    user = db.session.get(User, contributor_id) if contributor_id else None
    if not user:
        return None
    return {"handle": user.handle, "url": f"/memes/{lang}/creators/{user.handle}/"}


def _public_upstreams(rows: list[WorkUpstream], lang: str) -> list[dict]:
    """只列出当前仍公开的上游对象，并以名称与链接呈现。"""
    visible = []
    seen = set()
    for row in rows:
        if row.upstream_type == "entry":
            target = db.session.get(Entry, row.upstream_slug)
            if not target or target.status not in {"basic", "published"}:
                continue
            title = _localized_value(target.names or {}, lang) or target.slug
            href = f"/memes/{lang}/wiki/{target.slug}/"
        elif row.upstream_type == "work":
            target = db.session.get(Work, row.upstream_slug)
            entry = db.session.get(Entry, target.entry_slug) if target else None
            if not target or target.status != "published" or not entry or entry.status != "published":
                continue
            title = target.title
            href = f"/memes/{lang}/works/{target.slug}/"
        else:
            continue
        identity = (row.upstream_type, row.upstream_slug, row.version)
        if identity in seen:
            continue
        seen.add(identity)
        visible.append({"title": title, "href": href,
                        "relation": _relation_label(row.relation_type, lang),
                        "license": row.license_snapshot,
                        "permissions": {key: bool((row.permissions_snapshot or {}).get(key))
                                        for key in ("allow_remix", "allow_ai", "allow_story")}})
    return visible


def capture_work_version(work: Work, contributor_id: int, reviewer_id: int | None = None,
                         change_type: str = "publication", ai_used: bool = False,
                         ai_tool: str | None = None, ai_method: str | None = None,
                         license_snapshot: dict | None = None, ai_known: bool = True) -> WorkVersion:
    """追加作品版本并保存当次许可与 AI 使用声明。"""
    latest = WorkVersion.query.filter_by(work_slug=work.slug).order_by(WorkVersion.version.desc()).first()
    snapshot = _work_snapshot(work)
    known = (license_snapshot or {}).get("ai_use_known", ai_known)
    if latest and latest.snapshot == snapshot:
        latest_known = (latest.license_snapshot or {}).get("ai_use_known")
        if latest_known is None:
            _record_ai_usage("work", work.slug, latest.version, None, None, None, contributor_id)
            return latest
        if latest.ai_used == ai_used and latest_known == known:
            _record_ai_usage("work", work.slug, latest.version,
                             bool(ai_used) if known else None, ai_tool, ai_method, contributor_id)
            return latest
    version_number = latest.version + 1 if latest else 1
    rights_snapshot = dict(license_snapshot or {
        "license": work.license, "allow_remix": work.allow_remix,
        "allow_ai": work.allow_ai, "allow_story": work.allow_story})
    rights_snapshot["ai_use_known"] = bool(known)
    row = WorkVersion(work_slug=work.slug, version=(latest.version + 1 if latest else 1),
                      snapshot=snapshot, license_snapshot=rights_snapshot,
                      ai_used=bool(ai_used), ai_tool=(ai_tool or "")[:160] or None,
                      ai_method=(ai_method or "")[:250] or None, change_type=change_type,
                      contributor_id=contributor_id, reviewer_id=reviewer_id)
    db.session.add(row)
    _record_ai_usage("work", work.slug, version_number,
                     bool(ai_used) if known else None, ai_tool, ai_method, contributor_id)
    return row


def record_contribution(target_type: str, target_slug: str, contributor_id: int,
                        version: int = 1, role: str = "creator") -> ContributionCredit:
    """按目标、作者、版本和角色幂等登记贡献署名。"""
    user = db.session.get(User, contributor_id)
    if not user:
        raise ValueError("Contribution account is missing")
    existing = ContributionCredit.query.filter_by(target_type=target_type, target_slug=target_slug,
                                                   contributor_id=contributor_id, version=version,
                                                   credit_role=role).first()
    if existing:
        return existing
    row = ContributionCredit(target_type=target_type, target_slug=target_slug,
                             contributor_id=contributor_id, handle_snapshot=user.handle,
                             credit_role=role, version=version)
    db.session.add(row)
    return row


def record_work_upstreams(work: Work, upstreams: list[dict], version: int = 1) -> None:
    """按作品版本保存全部上游对象及其权利快照。"""
    for source in upstreams:
        upstream_type = source.get("type")
        upstream_slug = source.get("slug")
        if upstream_type not in {"entry", "work"} or not upstream_slug:
            continue
        exists = WorkUpstream.query.filter_by(work_slug=work.slug, upstream_type=upstream_type,
                                               upstream_slug=upstream_slug, version=version).first()
        if exists:
            continue
        db.session.add(WorkUpstream(
            work_slug=work.slug, upstream_type=upstream_type, upstream_slug=upstream_slug,
            relation_type=source.get("relation_type", "derived_from"),
            license_snapshot=source.get("license", "unknown"),
            permissions_snapshot=source.get("permissions", {}), version=version))


def record_asset_evidence(target_type: str, target_slug: str, asset_id: str | None,
                          asset_path: str | None, created_by: int, evidence: dict | None = None,
                          ai_generated: bool = False, public_path: str | None = None,
                          ai_known: bool = True) -> AssetEvidence | None:
    """按内容摘要登记资产来源、许可和 AI 标记，避免重复指纹。"""
    evidence = evidence or {}
    digest = ""
    if asset_path:
        try:
            with open(asset_path, "rb") as media:
                digest = hashlib.sha256(media.read()).hexdigest()
        except OSError:
            digest = ""
    if not digest:
        return None
    source_url = evidence.get("source_url") if _https_url(evidence.get("source_url")) else None
    existing = AssetEvidence.query.filter_by(target_type=target_type, target_slug=target_slug,
                                             sha256=digest).first()
    if existing:
        _record_ai_usage("asset", f"{target_type}:{target_slug}", 1,
                         bool(ai_generated) if ai_known else None,
                         evidence.get("ai_tool"), None, created_by, asset_id)
        return existing
    row = AssetEvidence(target_type=target_type, target_slug=target_slug, asset_id=asset_id,
                        asset_path=public_path, sha256=digest,
                        source_url=(source_url or "")[:1000] or None,
                        credit=(evidence.get("credit") or "")[:250] or None,
                        rights=(evidence.get("rights") or "")[:250] or None,
                        ai_generated=bool(ai_generated),
                        ai_tool=(evidence.get("ai_tool") or "")[:160] or None,
                        created_by=created_by)
    db.session.add(row)
    _record_ai_usage("asset", f"{target_type}:{target_slug}", 1,
                     bool(ai_generated) if ai_known else None,
                     evidence.get("ai_tool"), None, created_by, asset_id)
    if evidence.get("source_url") and _https_url(evidence["source_url"]):
        db.session.add(SourceEvidence(target_type=target_type, target_slug=target_slug,
                                      field_name="asset", title=(evidence.get("source_title") or "Asset source")[:250],
                                      url=evidence["source_url"][:1000], credit=evidence.get("credit"),
                                      created_by=created_by, status="claimed"))
    return row


def _review_event(target_type: str, target_id: str, reviewer_id: int,
                  action: str, note: str = "") -> None:
    """追加保存审核裁决，保留审核者身份和简短备注。"""
    db.session.add(HeritageReviewEvent(target_type=target_type, target_id=str(target_id),
                                       reviewer_id=reviewer_id, action=action,
                                       note=(note or "")[:1000] or None))


def _legacy_media_path(public_path: str | None) -> str | None:
    """解析旧版公开媒体到只在进程内使用的本地文件路径。"""
    if not public_path:
        return None
    marker = "/memes/static/"
    if marker in public_path:
        path = Path(current_app.root_path) / "static" / public_path.split(marker, 1)[1]
        return str(path) if path.is_file() else None
    if "/media/" in public_path:
        asset_id = public_path.rstrip("/").rsplit("/", 1)[-1]
        from .community import CommunityAsset, _hydrate_asset
        asset = db.session.get(CommunityAsset, asset_id)
        if asset:
            try:
                return str(_hydrate_asset(asset))
            except OSError:
                return None
    return None


def _index_relation(source_slug: str, target_slug: str, source_url: str,
                    source_title: str | None = None, relation_type: str | None = None,
                    created_by: int | None = None) -> tuple[bool, bool]:
    """只索引数据明确记录且目标已入馆的有来源关系。"""
    if source_slug == target_slug or not _https_url(source_url):
        return False, False
    source = db.session.get(Entry, source_slug)
    target = db.session.get(Entry, target_slug)
    if (not source or source.status not in {"basic", "published"} or
            not target or target.status not in {"basic", "published"}):
        return False, False
    source_title = (source_title or source_url)[:250]
    evidence = SourceEvidence.query.filter_by(target_type="entry", target_slug=source_slug,
                                               field_name="relation", title=source_title,
                                               url=source_url).first()
    source_created = not bool(evidence)
    if source_created:
        evidence = SourceEvidence(target_type="entry", target_slug=source_slug,
                                  field_name="relation", title=source_title, url=source_url,
                                  created_by=created_by if created_by is not None else source.owner_id,
                                  status="catalogued")
        db.session.add(evidence)
        db.session.flush()
    edge_type = relation_type or CURATED_RELATION_TYPES.get((source_slug, target_slug), "documented_relation")
    edge = RelationEdge.query.filter_by(subject_type="entry", subject_slug=source_slug,
                                        relation_type=edge_type, object_type="entry",
                                        object_slug=target_slug, evidence_id=evidence.id).first()
    if edge:
        return False, source_created
    db.session.add(RelationEdge(subject_type="entry", subject_slug=source_slug,
                                relation_type=edge_type, object_type="entry",
                                object_slug=target_slug, evidence_id=evidence.id,
                                created_by=created_by if created_by is not None else source.owner_id,
                                status="catalogued"))
    return True, source_created


def _require_reviewer() -> User:
    """限制治理队列仅对审核、编辑或管理角色开放。"""
    user = _user()
    if not user or user.role not in {"admin", "moderator", "editor"}:
        abort(403)
    return user


def _login_redirect(lang: str):
    """为未登录用户保留当前操作的安全返回地址。"""
    if _user():
        return None
    return redirect(url_for("community.login", lang=lang, next=request.full_path.rstrip("?")))


def index_existing() -> dict[str, int]:
    """幂等为现有馆藏建立首个版本、贡献署名和直接上游记录。"""
    counts = {"entries": 0, "works": 0, "credits": 0, "upstreams": 0,
              "sources": 0, "facts": 0, "assets": 0, "relations": 0}
    for entry in Entry.query.order_by(Entry.slug).all():
        if not EntryVersion.query.filter_by(entry_slug=entry.slug).first():
            capture_entry_version(entry, contributor_id=entry.owner_id, change_type="legacy-index")
            counts["entries"] += 1
        if entry.owner_id:
            before = ContributionCredit.query.filter_by(target_type="entry", target_slug=entry.slug,
                                                        contributor_id=entry.owner_id, version=1).first()
            record_contribution("entry", entry.slug, entry.owner_id)
            counts["credits"] += int(before is None)
        details = entry.details if isinstance(entry.details, dict) else {}
        evidence_rows = []
        for source_item in entry.sources or []:
            title, source_url = source_item.get("title"), source_item.get("url")
            if not title or not _https_url(source_url):
                continue
            evidence = SourceEvidence.query.filter_by(target_type="entry", target_slug=entry.slug,
                                                       title=title, url=source_url).first()
            if not evidence:
                evidence = SourceEvidence(target_type="entry", target_slug=entry.slug,
                                          field_name="legacy-source", title=title[:250], url=source_url,
                                          created_by=entry.owner_id, status="catalogued")
                db.session.add(evidence)
                counts["sources"] += 1
            evidence_rows.append(evidence)
        if evidence_rows:
            db.session.flush()
            evidence_id = evidence_rows[0].id
            for field_name, values in (("name", entry.names or {}), ("summary", entry.summaries or {})):
                for language, value in values.items():
                    if not value or HeritageFact.query.filter_by(target_type="entry", target_slug=entry.slug,
                                                                 key=field_name, language=language,
                                                                 value=str(value), version=1).first():
                        continue
                    db.session.add(HeritageFact(target_type="entry", target_slug=entry.slug,
                                                key=field_name, language=language, value=str(value),
                                                version=1, evidence_id=evidence_id, created_by=entry.owner_id,
                                                status="catalogued"))
                    counts["facts"] += 1
        media_paths = [details.get("media_path")] + list(details.get("proof_media") or [])
        for public_path in media_paths:
            local_path = _legacy_media_path(public_path)
            if not local_path:
                continue
            before = AssetEvidence.query.filter_by(target_type="entry", target_slug=entry.slug,
                                                   asset_path=public_path).first()
            if not before and record_asset_evidence("entry", entry.slug, None, local_path,
                                                    entry.owner_id, {"rights": "Legacy source not reverified"},
                                                    ai_generated=False, public_path=public_path,
                                                    ai_known=False):
                counts["assets"] += 1
        for relation in details.get("relations", []):
            target_slug = relation.get("entry_slug") or relation.get("slug") or relation.get("target")
            source_urls = list(relation.get("source_urls") or [])
            source_urls.extend(item.get("url") for item in relation.get("sources", [])
                               if isinstance(item, dict) and item.get("url"))
            source_url = relation.get("url") or next(iter(source_urls), None)
            title = relation.get("source") or relation.get("title")
            if target_slug and source_url:
                relation_created, source_created = _index_relation(entry.slug, target_slug, source_url,
                    title, relation.get("relation_type"), entry.owner_id)
                counts["relations"] += int(relation_created)
                counts["sources"] += int(source_created)

    from .exhibitions import EXHIBITS, exhibition
    for source_slug in EXHIBITS:
        source = db.session.get(Entry, source_slug)
        if not source or source.status != "published":
            continue
        data = exhibition(source_slug) or {}
        for relation in data.get("relations", []):
            target_slug, source_url = relation.get("target"), relation.get("url")
            if target_slug and source_url:
                relation_created, source_created = _index_relation(
                    source_slug, target_slug, source_url, relation.get("source"),
                    CURATED_RELATION_TYPES.get((source_slug, target_slug)), source.owner_id)
                counts["relations"] += int(relation_created)
                counts["sources"] += int(source_created)
    from .frog import gallery
    frog = db.session.get(Entry, "milky-frog")
    if frog and frog.status == "published":
        for relation in gallery().get("relations", []):
            target_slug = relation.get("slug")
            source_urls = list(relation.get("source_urls") or [])
            if relation.get("source_url"):
                source_urls.insert(0, relation["source_url"])
            for source_url in source_urls:
                if target_slug:
                    relation_created, source_created = _index_relation(
                        frog.slug, target_slug, source_url, relation.get("credit"),
                        CURATED_RELATION_TYPES.get((frog.slug, target_slug)), frog.owner_id)
                    counts["relations"] += int(relation_created)
                    counts["sources"] += int(source_created)
    for work in Work.query.filter_by(status="published").order_by(Work.slug).all():
        if not WorkVersion.query.filter_by(work_slug=work.slug).first():
            capture_work_version(work, contributor_id=work.author_id, change_type="legacy-index",
                                 ai_used=False, ai_known=False)
            counts["works"] += 1
        before = ContributionCredit.query.filter_by(target_type="work", target_slug=work.slug,
                                                    contributor_id=work.author_id, version=1).first()
        record_contribution("work", work.slug, work.author_id)
        counts["credits"] += int(before is None)
        upstreams = []
        entry = db.session.get(Entry, work.entry_slug)
        if entry:
            upstreams.append({"type": "entry", "slug": entry.slug, "relation_type": "depicts",
                              "license": (entry.details or {}).get("license", "unknown"),
                              "permissions": {key: bool((entry.details or {}).get(key))
                                              for key in ("allow_remix", "allow_ai", "allow_story")}})
        if work.parent_slug:
            parent = db.session.get(Work, work.parent_slug)
            if parent:
                upstreams.append({"type": "work", "slug": parent.slug, "relation_type": "derived_from",
                                  "license": parent.license, "permissions": {
                                      "allow_remix": parent.allow_remix, "allow_ai": parent.allow_ai,
                                      "allow_story": parent.allow_story}})
        before_count = WorkUpstream.query.filter_by(work_slug=work.slug, version=1).count()
        record_work_upstreams(work, upstreams)
        counts["upstreams"] += max(0, len(upstreams) - before_count)
        local_path = _legacy_media_path(work.media_path)
        if local_path and not AssetEvidence.query.filter_by(target_type="work", target_slug=work.slug,
                                                            asset_path=work.media_path).first():
            if record_asset_evidence("work", work.slug, None, local_path, work.author_id,
                                     {"rights": "Legacy source not reverified"}, ai_generated=False,
                                     public_path=work.media_path, ai_known=False):
                counts["assets"] += 1
    db.session.commit()
    return counts


@bp.get("/<lang>/works/<slug>/history/")
def work_history(lang: str, slug: str):
    """展示公开作品的简洁版本、许可快照、署名和可见上游。"""
    lang = _lang(lang)
    work = _public_target("work", slug)
    version_rows = WorkVersion.query.filter_by(work_slug=slug).order_by(WorkVersion.version.desc()).all()
    versions = []
    for version in version_rows:
        snapshot = version.snapshot if isinstance(version.snapshot, dict) else {}
        rights = version.license_snapshot if isinstance(version.license_snapshot, dict) else {}
        versions.append({"number": version.version,
                         "title": snapshot.get("title") or work.title,
                         "summary": (snapshot.get("body") or "")[:600],
                         "date": version.created_at.date().isoformat(),
                         "change": _version_label(version.change_type, lang),
                         "license": rights.get("license") or snapshot.get("license") or "",
                         "permissions": {key: bool(rights.get(key, snapshot.get(key)))
                                         for key in ("allow_remix", "allow_ai", "allow_story")},
                         "ai_known": bool(rights.get("ai_use_known", False)),
                         "ai_used": bool(version.ai_used),
                         "ai_tool": version.ai_tool,
                         "contributor": _public_contributor(version.contributor_id, lang),
                         "sources": _public_sources("work", slug, snapshot.get("sources"))})
    upstream_rows = WorkUpstream.query.filter_by(work_slug=slug).order_by(WorkUpstream.version, WorkUpstream.id).all()
    upstreams = _public_upstreams(upstream_rows, lang)
    credits = [{"handle": row.handle_snapshot, "role": _version_label(row.credit_role, lang)
                if row.credit_role in {"publication", "edit", "correction", "legacy-index"}
                else L("Creator", "创作者", "Autoría", "Autoria", "Création", "作者", "창작자"),
                "url": f"/memes/{lang}/creators/{row.handle_snapshot}/"}
               for row in ContributionCredit.query.filter_by(target_type="work", target_slug=slug)
               .order_by(ContributionCredit.id).all()]
    assets = AssetEvidence.query.filter_by(target_type="work", target_slug=slug).order_by(AssetEvidence.id).all()
    asset_rows = []
    for asset in assets:
        usage = AIUsageDeclaration.query.filter_by(target_type="asset", target_slug=f"work:{slug}",
                                                   asset_id=asset.asset_id).first()
        source_url = asset.source_url if _https_url(asset.source_url) else None
        asset_rows.append({"sha256": asset.sha256, "credit": asset.credit, "rights": asset.rights,
                           "source_url": source_url,
                           "ai_used": usage.used if usage else None,
                           "ai_known": usage is not None and usage.used is not None,
                           "ai_tool": usage.tool if usage else None})
    return render_template("heritage/work_history.html", lang=lang, item=work,
                           versions=versions, upstreams=upstreams, credits=credits,
                           assets=asset_rows, sources=_public_sources("work", slug))


@bp.get("/<lang>/entry-history/<slug>/")
def entry_history(lang: str, slug: str):
    """展示角色档案的本地化标题、摘要、来源与公开署名。"""
    lang = _lang(lang)
    entry = _public_target("entry", slug)
    version_rows = EntryVersion.query.filter_by(entry_slug=slug).order_by(EntryVersion.version.desc()).all()
    versions = []
    for version in version_rows:
        snapshot = version.snapshot if isinstance(version.snapshot, dict) else {}
        versions.append({"number": version.version,
                         "title": _localized_value(snapshot.get("names") or {}, lang) or entry.slug,
                         "summary": _localized_value(snapshot.get("summaries") or {}, lang),
                         "date": version.created_at.date().isoformat(),
                         "change": _version_label(version.change_type, lang),
                         "sources": _public_sources("entry", slug, snapshot.get("sources")),
                         "contributor": _public_contributor(version.contributor_id, lang)})
    credits = [{"handle": row.handle_snapshot,
                "role": L("Creator", "创作者", "Autoría", "Autoria", "Création", "作者", "창작자"),
                "url": f"/memes/{lang}/creators/{row.handle_snapshot}/"}
               for row in ContributionCredit.query.filter_by(target_type="entry", target_slug=slug)
               .order_by(ContributionCredit.id).all()]
    return render_template("heritage/entry_history.html", lang=lang, entry=entry,
                           versions=versions, credits=credits, sources=_public_sources("entry", slug))


@bp.route("/<lang>/corrections/<target_type>/<slug>/", methods=["GET", "POST"])
def correction(lang: str, target_type: str, slug: str):
    """接收带来源证据的档案或作品纠错申请。"""
    lang = _lang(lang)
    target = _public_target(target_type, slug)
    required = _login_redirect(lang)
    if required:
        return required
    if request.method == "POST":
        field_name = request.form.get("field", "").strip()
        permitted = ENTRY_FIELDS if target_type == "entry" else WORK_FIELDS
        value = request.form.get("value", "").strip()
        statement = request.form.get("statement", "").strip()
        title, source_url = request.form.get("source_title", "").strip(), request.form.get("source_url", "").strip()
        if field_name not in permitted or not value or len(value) > 12000 or not statement or len(statement) > 4000:
            flash("请选择可更正的字段，并提供变更内容与说明。", "error")
            return render_template("heritage/correction.html", lang=lang, target=target,
                                   target_type=target_type, slug=slug)
        if not title or not _https_url(source_url):
            flash("纠错申请必须附带来源标题和 HTTPS 证据链接。", "error")
            return render_template("heritage/correction.html", lang=lang, target=target,
                                   target_type=target_type, slug=slug)
        language = lang if field_name in {"name", "summary"} else getattr(target, "language", lang)
        case = HeritageCase(case_type="correction", target_type=target_type, target_slug=slug,
                            proposed={"field": field_name, "language": language, "value": value},
                            statement=statement, source_title=title, source_url=source_url,
                            created_by=_user().id)
        db.session.add(case)
        db.session.commit()
        flash("纠错申请已进入独立审核队列。", "success")
        return redirect(url_for("heritage.my_cases", lang=lang))
    return render_template("heritage/correction.html", lang=lang, target=target,
                           target_type=target_type, slug=slug)


@bp.post("/<lang>/appeals/<target_type>/<target_id>/")
def appeal(lang: str, target_type: str, target_id: str):
    """允许投稿者对非禁项的拒绝结果提交一次独立申诉。"""
    lang = _lang(lang)
    required = _login_redirect(lang)
    if required:
        return required
    statement = request.form.get("statement", "").strip()
    source_title = request.form.get("source_title", "").strip()
    source_url = request.form.get("source_url", "").strip()
    if not statement or len(statement) > 4000 or (source_url and not _https_url(source_url)):
        abort(400)
    if target_type == "submission":
        from .community import CommunitySubmission
        item = db.session.get(CommunitySubmission, int(target_id))
        if not item or item.submitter_id != _user().id or item.status not in {"rejected", "ai_rejected"}:
            abort(404)
        if item.status == "ai_rejected":
            abort(403)
        target_slug = (item.payload or {}).get("work_slug") or (item.payload or {}).get("character_slug") or f"submission-{item.id}"
    elif target_type == "revision":
        from .community import WikiRevision
        item = db.session.get(WikiRevision, int(target_id))
        if not item or item.author_id != _user().id or item.status != "rejected":
            abort(404)
        target_slug = item.entry_slug
    else:
        abort(404)
    if HeritageCase.query.filter_by(case_type="appeal", target_type=target_type,
                                    target_id=str(target_id), created_by=_user().id).first():
        abort(409)
    db.session.add(HeritageCase(case_type="appeal", target_type=target_type,
                                target_slug=target_slug, target_id=str(target_id),
                                proposed={}, statement=statement, source_title=source_title[:250] or None,
                                source_url=source_url or None, created_by=_user().id))
    db.session.commit()
    flash("申诉已提交，将由不同审核者复核。", "success")
    return redirect(url_for("heritage.my_cases", lang=lang))


@bp.get("/<lang>/cases/")
def my_cases(lang: str):
    """列出当前用户的纠错和申诉状态。"""
    lang = _lang(lang)
    required = _login_redirect(lang)
    if required:
        return required
    rows = HeritageCase.query.filter_by(created_by=_user().id).order_by(HeritageCase.created_at.desc()).all()
    return render_template("heritage/cases.html", lang=lang, cases=rows)


@bp.get("/<lang>/review/heritage/")
def review_queue(lang: str):
    """展示纠错与申诉队列，并按分权角色过滤可处理类型。"""
    lang = _lang(lang)
    reviewer = _require_reviewer()
    rows = HeritageCase.query.filter_by(status="pending").filter(HeritageCase.created_by != reviewer.id).order_by(HeritageCase.created_at).all()
    if reviewer.role == "editor":
        rows = [row for row in rows if row.case_type == "correction"]
    return render_template("heritage/review.html", lang=lang, cases=rows)


def _apply_correction(case: HeritageCase, reviewer: User) -> None:
    """审核通过纠错并同步写入事实、来源和新的版本快照。"""
    target = _public_target(case.target_type, case.target_slug)
    proposal = case.proposed or {}
    field_name, value, language = proposal.get("field"), proposal.get("value"), proposal.get("language", "en")
    source = SourceEvidence(target_type=case.target_type, target_slug=case.target_slug,
                            field_name=field_name or "general", title=case.source_title or "Correction source",
                            url=case.source_url or "", excerpt=case.statement,
                            created_by=case.created_by, status="approved")
    db.session.add(source)
    db.session.flush()
    fact = HeritageFact(target_type=case.target_type, target_slug=case.target_slug,
                        key=field_name, language=language, value=value, evidence_id=source.id,
                        created_by=case.created_by, reviewed_by=reviewer.id, status="approved")
    db.session.add(fact)
    if case.target_type == "entry":
        if field_name == "name":
            values = dict(target.names or {})
            values[language] = value
            target.names = values
        elif field_name == "summary":
            values = dict(target.summaries or {})
            values[language] = value
            target.summaries = values
        capture_entry_version(target, contributor_id=case.created_by, reviewer_id=reviewer.id,
                              change_type="correction")
    else:
        if field_name == "title":
            target.title = value[:250]
        elif field_name == "body":
            target.body = value
        capture_work_version(target, contributor_id=case.created_by, reviewer_id=reviewer.id,
                             change_type="correction")


@bp.post("/<lang>/review/heritage/<int:case_id>/")
def review_case(lang: str, case_id: int):
    """由未参与投稿的审核者处理纠错或独立申诉。"""
    lang = _lang(lang)
    reviewer = _require_reviewer()
    case = HeritageCase.query.filter_by(id=case_id, status="pending").with_for_update().first_or_404()
    if case.created_by == reviewer.id:
        abort(403)
    if reviewer.role == "editor" and case.case_type == "appeal":
        abort(403)
    action = request.form.get("action")
    if action not in {"approve", "reject"}:
        abort(400)
    if case.case_type == "appeal" and case.parent_case_id:
        prior = db.session.get(HeritageCase, case.parent_case_id)
        if prior and prior.reviewed_by == reviewer.id:
            abort(403)
    if action == "approve" and case.case_type == "correction":
        try:
            _apply_correction(case, reviewer)
        except (KeyError, ValueError, TypeError):
            db.session.rollback()
            abort(409)
    elif action == "approve" and case.case_type == "appeal":
        _reopen_appealed_item(case, reviewer)
    case.status = "approved" if action == "approve" else "rejected"
    case.reviewed_by, case.reviewed_at = reviewer.id, now()
    case.review_note = request.form.get("note", "")[:1000]
    _review_event("heritage-case", case.id, reviewer.id, action, case.review_note or "")
    db.session.commit()
    return redirect(url_for("heritage.review_queue", lang=lang))


def _reopen_appealed_item(case: HeritageCase, reviewer: User) -> None:
    """接受申诉后重开原项目，要求由不同审核者进行新一轮裁决。"""
    if case.target_type == "submission":
        from .community import CommunitySubmission
        item = db.session.get(CommunitySubmission, int(case.target_id or 0))
        if not item or item.status != "rejected" or item.reviewed_by == reviewer.id:
            abort(409)
        if item.reviewed_by:
            old_event = HeritageReviewEvent.query.filter_by(target_type="community-submission",
                                                            target_id=str(item.id), reviewer_id=item.reviewed_by,
                                                            action="reject").first()
            if not old_event:
                _review_event("community-submission", item.id, item.reviewed_by, "reject", "Original rejection")
        _review_event("community-submission", item.id, reviewer.id, "appeal-reopened")
        item.status, item.reviewed_by, item.reviewed_at = "pending", None, None
    elif case.target_type == "revision":
        from .community import WikiRevision
        item = db.session.get(WikiRevision, int(case.target_id or 0))
        if not item or item.status != "rejected" or item.reviewed_by == reviewer.id:
            abort(409)
        if item.reviewed_by:
            old_event = HeritageReviewEvent.query.filter_by(target_type="wiki-revision",
                                                            target_id=str(item.id), reviewer_id=item.reviewed_by,
                                                            action="reject").first()
            if not old_event:
                _review_event("wiki-revision", item.id, item.reviewed_by, "reject", "Original rejection")
        _review_event("wiki-revision", item.id, reviewer.id, "appeal-reopened")
        item.status, item.reviewed_by, item.reviewed_at = "pending", None, None
        item.base_version = db.session.query(db.func.max(WikiRevision.version)).filter_by(entry_slug=item.entry_slug).scalar() or 0
    else:
        abort(409)


def install(app) -> None:
    """在应用工厂中注册幂等馆藏索引命令；表结构由部署迁移阶段创建。"""
    @app.cli.command("heritage-index")
    def heritage_index_command():
        """为旧馆藏补建首个版本、署名和上游权利快照。"""
        counts = index_existing()
        click.echo("Indexed heritage: " + ", ".join(f"{key}={value}" for key, value in counts.items()))

    @app.cli.command("grant-editor-review")
    @click.argument("handle")
    def grant_editor_review(handle: str):
        """授予账号档案编辑与作品修订审核权限。"""
        user = User.query.filter_by(handle=handle.strip().lower()).first()
        if not user:
            raise click.ClickException("No account with that handle exists.")
        user.role = "editor"
        db.session.commit()
        click.echo(f"Granted editorial review to {user.handle}.")
