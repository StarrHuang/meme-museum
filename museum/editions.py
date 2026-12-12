"""把同一角色的视觉版本与档案编辑修订分开保存。历史证据只增补，不覆盖原作和作者修订。"""
from functools import lru_cache
import json
from pathlib import Path
from .models import db, Entry


class VisualEdition(db.Model):
    """稳定版本 ID 关联经核验的图片、版本名及独立原站链接。"""
    __tablename__="museum_editions"
    entry_slug=db.Column(db.String(160),db.ForeignKey("entry.slug"),primary_key=True)
    key=db.Column(db.String(90),primary_key=True)
    title=db.Column(db.JSON,nullable=False)
    evidence=db.Column(db.JSON,nullable=False)
    state=db.Column(db.String(24),nullable=False,default="visible")


@lru_cache
def catalogue():
    """只载入受版本控制的文字元数据，不分发未授权的图片文件。"""
    return json.loads((Path(__file__).parent/"data"/"visual-editions.json").read_text())


def register_editions():
    """要求档案及其身份匹配，仅给无主图的馆编条目补充其首张可核实原图。"""
    for item in catalogue():
        entry=db.session.get(Entry,item["slug"])
        if (not entry or entry.status not in ("published","basic") or entry.owner_id or
                entry.kind!="character" or (entry.details or {}).get("depicts_real_people")):
            continue
        if db.session.get(VisualEdition,(entry.slug,item["edition"])):
            continue
        evidence={k:v for k,v in item.items() if k not in ("edition","slug","version")}
        db.session.add(VisualEdition(entry_slug=entry.slug,key=item["edition"],title=item["version"],evidence=evidence))
        detail=entry.details or {}
        if any(detail.get(key) for key in ("catalog_hero","media_path","model_sheet","approved_model")):
            continue
        alt={k:entry.names.get(k,entry.names.get("en",""))+" · "+v for k,v in item["version"].items()}
        hero=dict(src=item["src"],url=item["url"],original_url=item["src"],credit=item["credit"],
                  version=item["version"],alt=alt,width=item["width"],height=item["height"],
                  origin="publisher",reviewed_media_sha256=item["sha"],framing="wide" if item["width"]>item["height"] else "tall")
        entry.details={**detail,"catalog_hero":hero}
        if not any(s.get("url")==item["url"] for s in entry.sources):
            entry.sources=[*entry.sources,{"url":item["url"],"title":item["credit"]}]
    db.session.commit()


def visible(e):
    """展示已有许可范围内的版本，不从推测的三维形象自动生成模型。"""
    return VisualEdition.query.filter_by(entry_slug=e.slug,state="visible").order_by(VisualEdition.key).all()
