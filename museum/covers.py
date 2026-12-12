"""单张封面与完整设定、文字稿分开处理，保留具体版本及查看原图的入口。"""
from functools import lru_cache
import json
from pathlib import Path

from .models import Entry, db

DATA = Path(__file__).with_name("data")


@lru_cache
def editions():
    """读取随版本提供的经核对的角色版本与原图记录。"""
    return json.loads((DATA / "official-covers.json").read_text(encoding="utf-8"))


@lru_cache
def examples():
    """返回有单独出处的流行梗或传播实例。"""
    return json.loads((DATA / "meme-examples.json").read_text(encoding="utf-8"))


def cover_aliases(query):
    """保留既有名称，中文简繁及常用译名也能检索到同一条目。"""
    return [qid.lower() for qid, card in editions().items()
            if any(query in alias.casefold() for alias in card["aliases"])]


def eligible(entry):
    """排除作者私有档案、真人和已有展图，不能以新图覆盖后续人工编辑。"""
    detail = entry.details or {}
    return bool(entry.kind == "character" and entry.owner_id is None and entry.status in ("basic", "published")
                and detail.get("discovery") and not detail.get("depicts_real_people")
                and not any(detail.get(k) for k in ("catalog_hero", "media_path", "model_sheet", "approved_model")))


def set_cover(entry, hero, aliases=()):
    """只改展示图和归属证据，不改变展页审核状态、排名、作品或改编许可。"""
    if not eligible(entry):
        return False
    detail = entry.details
    alt = {key: f"{name} · {hero['version'].get(key) or hero['version']['en']}" for key, name in entry.names.items()}
    entry.details = {**detail, "catalog_hero": {**hero, "alt": alt},
                     "aliases": list(dict.fromkeys([*detail.get("aliases", []), *aliases]))}
    if not any(item["url"] == hero["url"] for item in entry.sources):
        entry.sources = [*entry.sources, {"url": hero["url"], "title": hero["credit"]}]
    return True


def seed_official_covers():
    """新站从已核实的上榜证据创建基础档案，现有站按实体精确补图，保留原有提案和编辑。"""
    from .weekly import admit
    entries = Entry.query.all()
    for qid, item in editions().items():
        record = item["record"]
        if record.get("qid") != qid:
            raise ValueError("图像实体不匹配")
        entry = db.session.get(Entry, qid.lower())
        if not entry:
            entry, _ = admit(record, record["signal"], entries)
        if (entry and entry.slug == qid.lower() and entry.details.get("qid") == qid
                and entry.details.get("article_titles", {}).get("en") == record["titles"]["en"]):
            set_cover(entry, item["hero"], item["aliases"])
    db.session.commit()
