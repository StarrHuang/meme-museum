"""以图搜图的本地颜色与轮廓向量。检索照片只在浏览器内解码，不上传或记录。"""
import base64
import json
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from functools import lru_cache

import click
from flask import current_app, jsonify, g
from PIL import Image, ImageOps
import requests

from .models import db, Work, Entry
from .public import public_entries, public_works
from .frog import cover_for
from .atlas import record, bp
from .covers import editions
from .reference_leads import _bounded_get
from .collections import youtube_cover_id


_REFERENCE_SOURCES={
    "capylulu":"https://www.sina.cn/news/detail/5288738588201796.html",
    "milky-frog":"https://works.cohub.live/w/0d0f026e-322c-4d1b-bd87-3d67c2ba7454/milk-frog-wiki/839b74847078/content/index.html",
}


@lru_cache(maxsize=1)
def _visual_references():
    """读取锁定的角色参考签名，并核对 slug、图源和向量长度。"""
    path=Path(__file__).resolve().parent/"data"/"visual-references.json"
    try:
        rows=json.loads(path.read_text(encoding="utf-8")).get("references",[])
    except (OSError,ValueError,AttributeError):
        return {}
    result={}
    for row in rows:
        slug=row.get("slug")
        if slug not in _REFERENCE_SOURCES or row.get("source")!=_REFERENCE_SOURCES[slug]:
            continue
        try:
            vector=base64.b64decode(row["vector"],validate=True)
        except (KeyError,ValueError,TypeError):
            continue
        if len(vector)==432 and len(row.get("sha256",""))==64:
            result.setdefault(slug,[]).append(row["vector"])
    return result


class ImageSample(db.Model):
    """只保存同一来源已核过的不可逆检索特征，原件不入库。"""
    __tablename__="atlas_visual_samples"
    digest=db.Column(db.String(64),primary_key=True)
    src=db.Column(db.Text,nullable=False)
    vector=db.Column(db.Text,nullable=False)


def signature(raw):
    """取标准白底、归一化取样和渐变轮廓所需的十二阶颜色网格。"""
    with Image.open(BytesIO(raw),formats=("PNG","GIF","JPEG","WEBP")) as picture:
        if picture.width * picture.height > 18000000:
            raise ValueError("图片超出预算")
        pic=ImageOps.exif_transpose(picture).convert("RGBA")
        base=Image.new("RGB",pic.size,"white")
        base.paste(pic,mask=pic.getchannel("A"))
        return base64.b64encode(base.resize((12,12),Image.Resampling.BOX).tobytes()).decode()


@lru_cache(maxsize=600)
def static_signature(path,mtime):
    """按修改时间缓存静态资产特征，避免重复解码。"""
    return signature(path.read_bytes())


def sample_static(src):
    """只读本站公开静态图，可用已有 PNG 预览核对 SVG。"""
    if not src or not src.startswith("/memes/static/"):
        return None
    root=Path(current_app.static_folder).resolve()
    path=(root/src.removeprefix("/memes/static/")).resolve()
    if path.suffix==".svg":
        path=path.with_suffix(".png")
    if path.is_relative_to(root) and path.is_file() and path.stat().st_size<=8000000:
        try:
            return static_signature(path,path.stat().st_mtime_ns)
        except (OSError,ValueError,Image.DecompressionBombError):
            return None


def scan():
    """限于审核过的公开主图。图片被替换时保留未核准状态。"""
    checked=deferred=0
    from .editions import catalogue
    enrolled={row["src"] for row in catalogue()} | {item["hero"]["src"] for item in editions().values()}
    for e in public_entries():
        hero=(e.details or {}).get("catalog_hero") or {}
        key=hero.get("reviewed_media_sha256")
        src=hero.get("src","")
        if not key or (src not in enrolled and not youtube_cover_id(src)):
            continue
        if db.session.get(ImageSample,key):
            continue
        try:
            raw,content=_bounded_get(src,4000000)
            if not content.startswith("image/") or sha256(raw).hexdigest()!=key:
                raise ValueError("来源发生变化")
            db.session.add(ImageSample(digest=key,src=src,vector=signature(raw)))
            checked+=1
        except (ValueError,OSError,requests.RequestException,Image.DecompressionBombError):
            deferred+=1
    db.session.commit()
    return checked,deferred


@bp.get("/<lang>/api/v1/visual-index")
def visual_index(lang):
    """只发已发布资产的特征与链接。来自用户的查询图片不进入请求。"""
    vectors=[]
    externals={o.digest:o for o in ImageSample.query.limit(2000)}
    for items in (public_entries().limit(1500),public_works().filter(Work.media_path.isnot(None)).limit(1500)):
        for obj in items:
            if isinstance(obj, Entry):
                src=cover_for(obj)
                if obj.slug=="signal-moth":
                    src="/memes/static/exhibits/signal-moth-night-post.png"
                hero=(obj.details or {}).get("catalog_hero") or {}
            else:
                src,hero=obj.media_path,{}
            candidate=externals.get(hero.get("reviewed_media_sha256"))
            vector=candidate.vector if candidate and candidate.src==src else sample_static(src)
            references=_visual_references().get(obj.slug) if isinstance(obj,Entry) else None
            if not vector and references:
                vector=references[0]
            if vector:
                item=dict(**record(obj),vector=vector)
                if references:
                    item["references"]=references
                vectors.append(item)
    response=jsonify(items=vectors)
    response.headers["Cache-Control"]="private, max-age=300"
    return response


def install(app):
    """注册受控索引维护任务。"""
    @app.cli.command("visual-index")
    def index_pictures():
        """记录核图成功和需稍后重试的样本数。"""
        ok,missing=scan()
        click.echo(f"indexed={ok} deferred={missing}")


def enroll_verified(slug, url, digest, raw):
    """复用巡检刚读过的字节。角色、来源和获准指纹须同时命中，不再额外请求网络。"""
    obj=db.session.get(Entry,slug) if slug else None
    if not obj or obj.status not in ("basic","published") or db.session.get(ImageSample,digest):
        return False
    hero=(obj.details or {}).get("catalog_hero") or {}
    if hero.get("src")!=url or digest!=hero.get("reviewed_media_sha256") or sha256(raw).hexdigest()!=digest:
        return False
    try:
        vector=signature(raw)
    except (ValueError,OSError,Image.DecompressionBombError):
        return False
    db.session.add(ImageSample(digest=digest,src=url,vector=vector))
    return True
