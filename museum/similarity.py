"""以图搜图的本地颜色与轮廓向量。检索照片只在浏览器内解码，不上传或记录。"""
import base64
import json
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from functools import lru_cache

import click
from flask import current_app, jsonify, g, request
from PIL import Image, ImageOps
import requests

from .models import db, Work, Entry
from .public import public_entries, public_works
from .frog import cover_for
from .atlas import record, bp
from .covers import editions
from .reference_leads import _bounded_get
from .collections import youtube_cover_id


# 此摘要绑定经复核的 slug、来源、原图摘要及全部公开向量。更新前先离线复建并验收。
_REFERENCE_INDEX_SHA256 = "5779de0165fd05f8f5d95d3efe13192e4394d8657e4f75ef5170f8fc287933fe"
_FEATURE_INDEX_SHA256 = "44108a4c72879a1cfc4c1c46dc9e96275a1f61981577d5ef947b550fbefd421f"
_SUBJECT_INDEX_SHA256 = "1f6b471cde3fc13a3e496997f89e75f11e30de91016105ffb4c306862237f2dd"


def checked_references(raw):
    """只信任审核通过的离线包，不接收用户链接，索引损坏时退回已有主图。"""
    if sha256(raw).hexdigest() != _REFERENCE_INDEX_SHA256:
        return {}
    result = {}
    for row in json.loads(raw)['references']:
        if len(base64.b64decode(row['vector'], validate=True)) != 432:
            return {}
        result.setdefault(row['slug'], []).append(row['vector'])
    return result


@lru_cache(maxsize=1)
def _visual_references():
    """读取本地已审核索引。生产进程不抓取或解码远端原图。"""
    path = Path(__file__).resolve().parent/'data'/'visual-references.json'
    try:
        return checked_references(path.read_bytes()) if path.stat().st_size <= 65536 else {}
    except OSError:
        return {}


@lru_cache(maxsize=1)
def _visual_features():
    """只读一次离线特征表。缺件或损坏不影响原来的颜色索引。"""
    path = Path(__file__).resolve().parent/'data'/'visual-features.json'
    try:
        if path.stat().st_size <= 1_500_000:
            raw = path.read_bytes()
            if sha256(raw).hexdigest() == _FEATURE_INDEX_SHA256:
                return json.loads(raw)
    except OSError:
        pass
    return {}


def append_features(item, index):
    """严格匹配已公开的颜色签名，每个特征对应一张图。未知图不借用同角色的旧特征。"""
    ordered = [item['vector'], *item.get('references', [])]
    features = [index.get(sha256(v.encode('ascii')).hexdigest()) for v in ordered]
    if any(features):
        item['features'] = features


@lru_cache(maxsize=1)
def _visual_subjects():
    """按馆藏标识与原图双重索引。标注丢失或字节变化时仅停用局部特征。"""
    path = Path(__file__).resolve().parent/'data'/'visual-subjects.json'
    try:
        if path.stat().st_size <= 256 * 1024:
            raw = path.read_bytes()
            if sha256(raw).hexdigest() == _SUBJECT_INDEX_SHA256:
                return {(row['slug'], row['sha256']):
                        tuple((v['vector'], v['feature']) for v in row['views'])
                        for row in json.loads(raw)}
    except OSError:
        pass
    return {}


def append_subjects(item, entry, candidate):
    """只给仍在公开展示的核准主图补充局部特征。同名作品和变更过的图片不继承。"""
    from .creator_intake import record_for
    if (not candidate or item['src'] != candidate.src or item['vector'] != candidate.vector
            or not item.get('features') or not item['features'][0]):
        return
    views = _visual_subjects().get((entry.slug, candidate.digest))
    if not views or not (row := record_for(entry)):
        return
    art = row['card']['art']
    if not art or art['image'] != candidate.src or art['sha256'] != candidate.digest:
        return
    # 独立分配数组，避免修改其他请求复用的参考库。
    item['references'] = [*item.get('references', ()), *(v for v, _ in views)]
    item['features'] = [*item['features'], *(f for _, f in views)]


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
    from .creator_intake import catalogue as creator_records
    from .social_edition import catalogue as social_records
    enrolled={row["src"] for row in catalogue()} | {item["hero"]["src"] for item in editions().values()}
    enrolled.update(row['card']['art']['image'] for row in creator_records().values() if row['card']['art'])
    enrolled.update(row['card']['art']['image'] for row in social_records().values())
    for e in public_entries():
        if (e.details or {}).get('source_only'):
            continue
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
    features = _visual_features() if request.args.get('features') == '1' else {}
    externals={o.digest:o for o in ImageSample.query.limit(2000)}
    for items in (public_entries().limit(1500),public_works().filter(Work.media_path.isnot(None)).limit(1500)):
        for obj in items:
            if isinstance(obj, Entry):
                if (obj.details or {}).get('source_only'):
                    continue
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
                if features:
                    append_features(item, features)
                    if isinstance(obj, Entry):
                        append_subjects(item, obj, candidate)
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
    if (obj.details or {}).get('source_only'):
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
