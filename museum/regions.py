"""采集 Google Trends 免费地区 RSS 并仅收录已识别的角色或梗。"""
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import re
import unicodedata
from xml.etree import ElementTree as ET
import requests
from .models import Entry, db

REGIONS={"US":"United States","GB":"United Kingdom","TW":"台灣","JP":"日本","KR":"대한민국","BR":"Brasil","MX":"México","FR":"France","ES":"España","PT":"Portugal"}
LANG={"US":"en","GB":"en","TW":"zh","JP":"ja","KR":"ko","BR":"pt","MX":"es","FR":"fr","ES":"es","PT":"pt"}
NAMESPACE="{https://trends.google.com/trending/rss}"
TYPE_ALLOW={"Q95074","Q15632617","Q2927074","Q15773347"}
HEADERS={"User-Agent":"MemeMuseum/1.0 (https://github.com/StarrHuang/meme-museum)"}

class RegionDay(db.Model):
    """同一地区当日第一次成功获取的榜单观测。"""
    id=db.Column(db.Integer,primary_key=True)
    region=db.Column(db.String(3),nullable=False)
    day=db.Column(db.Date,nullable=False)
    observed=db.Column(db.DateTime(timezone=True),nullable=False)
    checked=db.Column(db.Integer,nullable=False)
    items=db.Column(db.JSON,nullable=False)
    __table_args__=(db.UniqueConstraint("region","day"),)

def feed(region):
    """返回可由读者直接复查的官方地区来源。"""
    return "https://trends.google.com/trending/rss?geo="+region

def key(name):
    """统一大小写和Unicode宽度以匹配精确同名条目。"""
    return unicodedata.normalize("NFKC",name).casefold().strip()

def entity_for(title,lang):
    """仅接受精确维基条目和明确的虚构角色或网络模因类型。"""
    params={"action":"wbgetentities","sites":lang+"wiki","titles":title,"props":"claims|labels","languages":"en|zh|es|pt|fr|ja|ko","format":"json"}
    r=requests.get("https://www.wikidata.org/w/api.php",params=params,headers=HEADERS,timeout=5)
    r.raise_for_status()
    for ident,data in r.json().get("entities",{}).items():
        types={v["mainsnak"].get("datavalue",{}).get("value",{}).get("id") for v in data.get("claims",{}).get("P31",[])}
        if not re.fullmatch(r"Q\d+",ident) or "Q5" in types or not TYPE_ALLOW.intersection(types):
            continue
        names={code:v["value"] for code,v in data.get("labels",{}).items()}
        if key(title) not in {key(v) for v in names.values()}:
            continue
        return {"slug":ident.lower(),"names":names,"kind":"template" if "Q2927074" in types else "character","url":"https://www.wikidata.org/wiki/"+ident}
    return None

def read_region(region):
    """读取地区榜并保留每条原始检索词和来源次序。"""
    res=requests.get(feed(region),headers=HEADERS,timeout=12)
    res.raise_for_status()
    root=ET.fromstring(res.content[:2_000_000])
    if root.find("channel") is None:
        raise ValueError("Missing RSS channel")
    return [(el.findtext("title") or "",el.findtext(NAMESPACE+"approx_traffic"),el.findtext("pubDate")) for el in root.findall("./channel/item")]

def collect_regions(discover=True):
    """在已存在的馆藏以外识别新角色并自动公开基础档案。"""
    now=datetime.now(timezone.utc)
    entries=Entry.query.filter(Entry.status.in_(("published","basic"))).all()
    aliases={key(v):e.slug for e in entries for v in (e.names or {}).values()}
    regions=[r for r in REGIONS if not RegionDay.query.filter_by(region=r,day=now.date()).first()]
    with ThreadPoolExecutor(max_workers=5) as pool:
        pending={r:pool.submit(read_region,r) for r in regions}
        for region,task in pending.items():
            try:
                rows=task.result()
            except (requests.RequestException,ET.ParseError,ValueError):
                continue
            items=[]
            for position,(title,traffic,published) in enumerate(rows,1):
                slug=aliases.get(key(title))
                if not slug and discover:
                    try:
                        obj=entity_for(title,LANG[region])
                    except (requests.RequestException,ValueError):
                        obj=None
                    if obj:
                        slug=obj["slug"]
                        entry=db.session.get(Entry,slug)
                        if entry and entry.status not in ("basic","published"):
                            continue
                        if not entry:
                            db.session.add(Entry(slug=slug,kind=obj["kind"],status="basic",names=obj["names"],summaries={},sources=[{"title":"Wikidata","url":obj["url"]},{"title":"Google Trends","url":feed(region)}],details={"first_chart":now.date().isoformat(),"first_region":region}))
                        aliases.update({key(v):slug for v in obj["names"].values()})
                if slug:
                    items.append({"slug":slug,"title":title,"position":position,"traffic":traffic,"published":published})
            db.session.add(RegionDay(region=region,day=now.date(),observed=now,checked=len(rows),items=items))
            db.session.commit()

def import_regions():
    """从发布包恢复真实地区榜采样。"""
    path=Path(__file__).parent/"data"/"regional.json"
    if path.is_file():
        for row in json.loads(path.read_text()):
            stamp=datetime.fromisoformat(row["observed"])
            if not RegionDay.query.filter_by(region=row["region"],day=stamp.date()).first():
                db.session.add(RegionDay(region=row["region"],day=stamp.date(),observed=stamp,checked=row["checked"],items=row["items"]))
        db.session.commit()
