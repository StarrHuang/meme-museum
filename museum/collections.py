"""读取带逐段来源的策展资料，并保留已入库档案的后续修订。"""
import hashlib
import json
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


def seed_collections():
    """首次收录时写入图文、署名和关系，后续初始化保留审核结果。"""
    curator = User.query.filter_by(handle="museum-collections", role="archive").one()
    screening = json.loads((DATA / "collection-screening.json").read_text(encoding="utf-8"))
    for slug, rec in records().items():
        if db.session.get(Entry, slug) is not None:
            continue
        hero = rec["hero"]
        sources = {hero["url"]: hero.get("source") or hero["credit"]}
        relations = []
        for section in rec["sections"]:
            sources[section["url"]] = section["source"]
        for rel in rec["relations"]:
            sources[rel["url"]] = rel["source"]
            relations.append({"slug": rel["target"], "label": rel["label"], "source_urls": [rel["url"]]})
        # 初审与审过的正文、图像绑定；未知或禁止内容保留在发行来源中，不作公开导入。
        assessment = screening.get(slug, {})
        image = Path(__file__).parent / "static" / hero["src"].removeprefix("/memes/static/")
        material = json.dumps(rec, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        digest = hashlib.sha256(material + b"\0" + image.read_bytes()).hexdigest()
        if (assessment.get("digest") != digest or not assessment.get("cover_cleared")
                or assessment.get("decision") not in {"passed", "flagged"}):
            continue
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
