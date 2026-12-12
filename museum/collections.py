"""读取带逐段来源的策展资料，并保留已入库档案的后续修订。"""
import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path
from unicodedata import normalize

from .community import WikiRevision
from .models import Entry, User, db

DATA = Path(__file__).parent / "data"
FEATURED = ("capylulu", "da-wan-ji", "pleasant-goat")


@lru_cache
def records():
    """按稳定标识汇总随发行版本提供的档案。"""
    result = {}
    for path in sorted((DATA / "collections").glob("*.json")):
        for record in json.loads(path.read_text(encoding="utf-8")):
            slug = record["slug"]
            if slug in result:
                raise ValueError(f"重复的馆藏标识 {slug}")
            result[slug] = record
    return result


def alias_matches(query):
    """折叠大小写和全半角差异，匹配馆藏别名。"""
    term = normalize("NFKC", query).casefold()
    return [slug for slug, rec in records().items()
            if any(term in normalize("NFKC", alias).casefold() for alias in rec["aliases"])]


def youtube_cover_id(src):
    """仅从 YouTube 的标准高清视频封面地址中提取视频 ID。"""
    match = re.fullmatch(r"https://i\.ytimg\.com/vi/([A-Za-z0-9_-]{11})/hqdefault\.jpg", src or "")
    return match.group(1) if match else None


def screened_record(rec, assessment):
    """核对本地图像字节或已核官方图指纹与整份馆藏初审清单。"""
    if not assessment.get("cover_cleared") or assessment.get("decision") not in {"passed", "flagged"}:
        return False
    hero = rec["hero"]
    src = hero["src"]
    video_id = youtube_cover_id(src)
    if video_id:
        if hero.get("video_id") != video_id or hero.get("url") != f"https://www.youtube.com/watch?v={video_id}":
            return False
        reviewed_sha = hero.get("reviewed_media_sha256", "")
        if not re.fullmatch(r"[a-f0-9]{64}", reviewed_sha):
            return False
        evidence = bytes.fromhex(reviewed_sha)
    elif src.startswith("/memes/static/") and not hero.get("video_id"):
        root = Path(__file__).parent / "static"
        path = (root / src.removeprefix("/memes/static/")).resolve()
        if not path.is_relative_to(root.resolve()) or not path.is_file():
            return False
        evidence = path.read_bytes()
    else:
        return False
    material = json.dumps(rec, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return assessment.get("digest") == hashlib.sha256(material + b"\0" + evidence).hexdigest()


def upgrade_capylulu_cover(entry, record, assessment, curator):
    """只替换馆方已导入的旧物件图，保留后续修订、审核状态与其他字段。"""
    hero = record["hero"]
    previous_src = "/memes/static/identifiers/capylulu.webp"
    details = entry.details or {}
    previous = details.get("catalog_hero") or {}
    if (entry.status not in {"basic", "published"} or entry.owner_id is not None
            or details.get("media_path") != previous_src or previous.get("src") != previous_src
            or not youtube_cover_id(hero["src"])):
        return
    proposal = WikiRevision.query.filter_by(entry_slug=entry.slug, author_id=curator.id,
                                            revision_type="museum-editorial", record_mode="exhibit").first()
    if proposal is None:
        return
    old_ref = {"url": previous["url"], "title": previous.get("source") or previous["credit"]}
    new_ref = {"url": hero["url"], "title": hero.get("source") or hero["credit"]}
    def update_refs(refs):
        """保留其他来源，旧配图的署名只替换一次。"""
        refs = [ref for ref in refs if ref != old_ref]
        if not any(ref.get("url") == new_ref["url"] for ref in refs):
            refs.append(new_ref)
        return refs
    entry.details = {**details, "media_path": hero["src"], "catalog_hero": hero}
    entry.sources = update_refs(entry.sources)
    if proposal.status == "pending" and proposal.changes.get("sections") == record["sections"]:
        proposal.sources = update_refs(proposal.sources)
        proposal.ai_status = assessment["decision"]
        proposal.ai_reason = assessment["reason"]


def seed_collections():
    """首次收录时写入图文、署名和关系，后续初始化保留审核结果。"""
    curator = User.query.filter_by(handle="museum-collections", role="archive").one()
    screening = json.loads((DATA / "collection-screening.json").read_text(encoding="utf-8"))
    for slug, rec in records().items():
        entry = db.session.get(Entry, slug, with_for_update=(slug == "capylulu"))
        if entry is not None and slug != "capylulu":
            continue
        assessment = screening.get(slug, {})
        if not screened_record(rec, assessment):
            continue
        hero = rec["hero"]
        if entry is not None:
            upgrade_capylulu_cover(entry, rec, assessment, curator)
            continue
        sources = {hero["url"]: hero.get("source") or hero["credit"]}
        relations = []
        for section in rec["sections"]:
            sources[section["url"]] = section["source"]
        for rel in rec["relations"]:
            sources[rel["url"]] = rel["source"]
            relations.append({"slug": rel["target"], "label": rel["label"], "source_urls": [rel["url"]]})
        details = {"media_path": hero["src"], "catalog_hero": hero,
                   "aliases": rec["aliases"], "relations": relations}
        refs = [{"url": url, "title": label} for url, label in sources.items()]
        db.session.add(Entry(slug=slug, kind=rec["kind"], status="basic", names=rec["names"],
                             summaries=rec["intro"], details=details, sources=refs))
        db.session.add(WikiRevision(entry_slug=slug, author_id=curator.id, revision_type="museum-editorial",
                                    record_mode="exhibit", language="zh", changes={"sections": rec["sections"]},
                                    sources=refs, ai_status=assessment["decision"], ai_reason=assessment["reason"],
                                    status="pending"))
    db.session.commit()
