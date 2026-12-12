"""策展档案、引用作品与源素材权限。"""
from functools import lru_cache
import json
from pathlib import Path

from .models import Entry, Work, User, db


EXHIBITS = ("darth-vader", "distracted-boyfriend", "yoda")
DATA = Path(__file__).with_name("data") / "exhibits"


@lru_cache(maxsize=len(EXHIBITS))
def exhibition(slug):
    """按固定档案标识读取与当前发行版本一致的源数据。"""
    return json.loads((DATA / f"{slug}.json").read_text()) if slug in EXHIBITS else None


def depicts_real_people(entry):
    """即使旧资料或修订放宽作品许可，真人模板仍只可建档。"""
    return entry is not None and (entry.slug in {"distracted-boyfriend","distracted-girlfriend"} or
                                  (entry.details or {}).get("depicts_real_people") is True)


def catalogued_example(work):
    """按父档案和稳定作品标识取回释义与原始出处。"""
    exhibit = exhibition(work.entry_slug)
    return next((row for row in exhibit["memes"] if row["slug"] == work.slug), None) if exhibit else None


def citations(data):
    """逐段保留原始来源，生成去重的公开引用。"""
    return list(dict.fromkeys([data["hero"]["url"]] + [
        row["url"] for section in ("design","memes","relations","extra_sources") for row in data[section]
    ]))


def seed_exhibitions():
    """发布随站发行的档案与出处说明；保留既有下架记录和社区编辑。"""
    curator = User.query.filter_by(handle="museum-collections", role="archive").one()
    for slug in EXHIBITS:
        data = exhibition(slug)
        entry = db.session.get(Entry, slug)
        if entry is None or entry.owner_id or entry.status not in {"basic","published"}:
            continue
        entry.status = "published"
        entry.details = {**(entry.details or {}), "media_path":data["hero"]["src"]}
        if depicts_real_people(entry):
            entry.details = {**entry.details, "depicts_real_people":True,
                             "allow_ai":False, "allow_story":False, "allow_remix":False}
        for relation in data["relations"]:
            target = relation.get("target")
            if not target or not relation.get("target_name") or db.session.get(Entry,target):
                continue
            is_photo = target == "distracted-girlfriend"
            db.session.add(Entry(slug=target, kind="template" if is_photo else "character",
                status="basic", names=relation["target_name"], summaries=relation["text"],
                sources=[{"title":relation["source"],"url":relation["url"]}],
                details={"depicts_real_people":is_photo,"relations":[{"slug":slug,
                    "source_urls":[relation["url"]]}]}))
        for row in data["memes"]:
            if db.session.get(Work, row["slug"]):
                continue
            db.session.add(Work(slug=row["slug"], entry_slug=slug, author_id=curator.id,
                title=row["title"]["zh"], body=row["text"]["zh"], language="zh", media_path=row.get("src"),
                kind="catalog-note", license="Catalog reference", status="published",
                allow_remix=False, allow_story=False, allow_ai=False))
    db.session.commit()
