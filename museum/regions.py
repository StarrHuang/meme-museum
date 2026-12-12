"""采集 Google Trends 免费地区 RSS 并仅收录已识别的角色或梗。"""
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import unicodedata
from xml.etree import ElementTree as ET
import requests
from .models import Entry, db
from .discovery import HEADERS, lookup_titles

REGIONS={"US":"United States","GB":"United Kingdom","TW":"台灣","JP":"日本","KR":"대한민국","BR":"Brasil","MX":"México","FR":"France","ES":"España","PT":"Portugal"}
LANG={"US":"en","GB":"en","TW":"zh","JP":"ja","KR":"ko","BR":"pt","MX":"es","FR":"fr","ES":"es","PT":"pt"}
NAMESPACE="{https://trends.google.com/trending/rss}"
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

def read_region(region):
    """读取地区榜并保留每条原始检索词和来源次序。"""
    res=requests.get(feed(region),headers=HEADERS,timeout=12)
    res.raise_for_status()
    root=ET.fromstring(res.content[:2_000_000])
    if root.find("channel") is None:
        raise ValueError("Missing RSS channel")
    return [(el.findtext("title") or "",el.findtext(NAMESPACE+"approx_traffic"),el.findtext("pubDate")) for el in root.findall("./channel/item")]

def collect_regions(discover=True):
    """按语言合并十地的同名检索词，核查身份后仅保存已确认的角色。"""
    from .weekly import admit
    now = datetime.now(timezone.utc)
    done = {r.region for r in RegionDay.query.filter_by(day=now.date())}
    remaining = [r for r in REGIONS if r not in done]
    if not remaining:
        return
    entries = Entry.query.all()
    aliases = {}
    for entry in entries:
        for name in entry.names.values():
            term = key(name)
            if term in aliases and aliases[term] != entry.slug:
                aliases[term] = None
            elif entry.status in ("basic", "published"):
                aliases[term] = entry.slug
    samples, candidates = {}, {}
    with ThreadPoolExecutor(max_workers=5) as pool:
        pending = {r: pool.submit(read_region, r) for r in remaining}
        for region, task in pending.items():
            try:
                samples[region] = task.result()
            except (requests.RequestException, ET.ParseError, ValueError):
                continue
    if discover:
        for lang in dict.fromkeys(LANG[r] for r in samples):
            terms = [t for r, rows in samples.items() if LANG[r] == lang for t, _, _ in rows if not aliases.get(key(t))]
            if terms:
                candidates[lang] = lookup_titles(lang, list(dict.fromkeys(terms)))
    for region, rows in samples.items():
        items = []
        for position, (title, traffic, published) in enumerate(rows, 1):
            slug = aliases.get(key(title))
            obj = candidates.get(LANG[region], {}).get(title)
            if obj:
                signal = {"title": f"Google Trends · {region} · #{position}", "url": feed(region),
                          "date": now.date().isoformat(), "region": region}
                entry, _ = admit(obj, signal, entries)
                slug = entry.slug if entry else None
            if slug:
                item = dict(slug=slug, title=title, position=position, traffic=traffic, published=published)
                if obj:
                    item["candidate"] = obj
                items.append(item)
        db.session.add(RegionDay(region=region, day=now.date(), observed=now, checked=len(rows), items=items))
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
