"""按周从七语维基日榜发现角色。只返回候选与出处，不直接改动馆藏或排名。"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import time
import unicodedata
from urllib.parse import quote, urlencode, urlsplit
from uuid import uuid4

import requests
from flask import current_app, has_app_context

from . import LOCALES

HEADERS = {"User-Agent": "MemeMuseum/1.0 (https://github.com/StarrHuang/meme-museum)"}
TOP = "https://wikimedia.org/api/rest_v1/metrics/pageviews/top"
WIKIDATA = "https://www.wikidata.org/w/api.php"
QID = re.compile(r"Q[1-9][0-9]*")
# 明确的角色类。不能只看「虚构角色」这一类，尤达等仅标注更具体的类型。
CHARACTERS = {
    "Q95074", "Q15632617", "Q15773347", "Q15773317", "Q1114461", "Q15711870",
    "Q1569167", "Q87576284", "Q80447738", "Q386208", "Q15831457", "Q15720625",
    "Q3658341", "Q3375722",
}
TEMPLATES = {"Q6002242", "Q108373022", "Q96754318", "Q138030280"}
BLOCKED = {
    "Q5", "Q16334295", "Q14514600", "Q141964147", "Q21190845", "Q14623646",
    "Q4167410", "Q13406463", "Q11424", "Q5398426", "Q47068459", "Q431289",
    "Q4271324", "Q113371917", "Q25810847", "Q1897589", "Q7397", "Q7889",
    "Q1107", "Q8261", "Q11032", "Q47461344", "Q1137109", "Q24856",
}
REFERENCE_PROPS = ("P4584", "P170", "P1080", "P144", "P1441", "P361", "P155", "P156")
# 这些提示仅用于分配请求额度，不能代替最终类型和站点链接校验。
HINT = re.compile(
    r"fictional|character|protagonist|mascot|superhero|\bm[eè]me\b|image macro|reaction image|"
    r"personaje|personagem|personnage|mascota|mascote|mascotte|ficti[fo]|superh[eé]ro|"
    r"虚构|虛構|角色|吉祥物|表情包|迷因|网络梗|網路梗|登場人物|架空|キャラクター|ミーム|"
    r"캐릭터|가공의|마스코트|인터넷 밈", re.I)
TITLE_HINT = re.compile(r"\([^)]*(?:character|comics|meme|personaje|personagem|personnage|角色|迷因|キャラクター|캐릭터|밈)[^)]*\)", re.I)
TEMPLATE_HINT = re.compile(r"image macro|meme template|reaction image|表情包模板|迷因模板|plantilla de meme|modelo de meme", re.I)


class _Fetcher:
    """复用连接、限制实际请求次数并按周缓存校验过的精简数据。"""

    def __init__(self, session, budget, directory):
        """一次采集只共享一个请求计数，重定向和限流都不能绕开上限。"""
        self.session = session
        self.budget = budget
        self.directory = directory
        self.count = self.hits = self.skipped = 0
        self.next_at = 0
        self.errors = Counter()
        self.limited = set()

    def get(self, url, params, parse, *, reserve=0, revision=""):
        """仅缓存成功结果。上游限流时暂停该主机，允许其余来源继续。"""
        path = None
        if self.directory:
            key = hashlib.sha256((revision + url + "?" + urlencode(params)).encode()).hexdigest()
            path = self.directory / (key + ".json")
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
                self.hits += 1
                return value
            except (OSError, ValueError):
                pass
        host = urlsplit(url).hostname
        if self.count >= self.budget - reserve or host in self.limited:
            self.skipped += 1
            return None
        time.sleep(max(0, self.next_at - time.monotonic()))
        self.count += 1
        self.next_at = time.monotonic() + 0.25
        try:
            response = self.session.get(url, params=params, headers=HEADERS, timeout=12, allow_redirects=False)
            if response.status_code in (403, 429):
                self.limited.add(host)
            if response.status_code != 200:
                self.errors[f"{host}:{response.status_code}"] += 1
                return None
            body = response.json()
            if "error" in body:
                if body["error"].get("code") in ("ratelimited", "maxlag"):
                    self.limited.add(host)
                self.errors[f"{host}:api"] += 1
                return None
            value = parse(body)
        except (requests.RequestException, ValueError, TypeError, KeyError, IndexError, AttributeError):
            self.errors[f"{host}:invalid_or_unavailable"] += 1
            return None
        if path:
            try:
                temp = path.with_suffix("." + uuid4().hex)
                temp.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
                temp.replace(path)
            except OSError:
                self.errors["cache_write"] += 1
        return value


def _title(value):
    """只统一空格和 Unicode 规范形式，保留大小写、括号和消歧后缀。"""
    return unicodedata.normalize("NFC", value.replace("_", " ")).strip()


def _daily(data, lang, day):
    """拒绝日期、版本或名次不符的响应，保留日榜实际观测。"""
    item, = data["items"]
    stamp = "-".join(str(item[key]).zfill(2) for key in ("year", "month", "day"))
    if stamp != day.isoformat() or item["project"] != lang + ".wikipedia" or item["access"] != "all-access":
        raise ValueError("榜单口径不符")
    rows = []
    seen = set()
    for article in item["articles"]:
        title = _title(article["article"])
        rank, views = article["rank"], article["views"]
        if not title or type(rank) is not int or type(views) is not int or rank <= 0 or views < 0:
            raise ValueError("文章名次或阅读量不符")
        if title not in seen and ":" not in title and "|" not in title and title != "Main Page":
            seen.add(title)
            rows.append([title, rank, views])
    if not rows:
        raise ValueError("日榜为空")
    return rows


def _batches(values, size=50):
    """遵循 Wikidata 匿名请求条数与编码后网址长度限制。"""
    batch = []
    length = 0
    for value in values:
        cost = len(quote(value, safe="")) + 3
        if batch and (len(batch) >= size or length + cost > 6100):
            yield batch
            batch, length = [], 0
        length += cost
        batch.append(value)
    if batch:
        yield batch


def _texts(entity, key):
    """只保留七种语言有值的原始字段，不伪造翻译。"""
    return {lang: field["value"] for lang, field in entity.get(key, {}).items()
            if lang in LOCALES and field.get("value")}


def _links(entity):
    """从实体反向读取各语言版的规范页面名。"""
    return {lang: _title(entity["sitelinks"][lang + "wiki"]["title"])
            for lang in LOCALES if lang + "wiki" in entity.get("sitelinks", {})}


def _shortlist(data, lang):
    """按标题与简介预筛，后续仍须从 QID 逐项验证类型。"""
    return {_links(item)[lang]: qid for qid, item in data["entities"].items()
            if QID.fullmatch(qid) and lang in _links(item)
            and HINT.search(_links(item)[lang] + " " + " ".join(_texts(item, "descriptions").values()))}


def _alternate(data):
    """Wikidata 批量标题接口失败时，使用维基百科页面属性作为线索。"""
    result = {}
    for page in data["query"]["pages"]:
        title = _title(page["title"])
        qid = page.get("pageprops", {}).get("wikibase_item", "")
        if QID.fullmatch(qid) and HINT.search(title + " " + page.get("description", "")):
            result[title] = qid
    return result


def _lookup(fetch, lang, batch):
    """每批只取对应页面与描述，不下载上千个无关真人的结构化履历。"""
    params = {"action": "wbgetentities", "sites": lang + "wiki", "titles": "|".join(batch),
              "languages": "|".join(dict.fromkeys(("en", lang))), "sitefilter": lang + "wiki",
              "props": "descriptions|sitelinks", "format": "json"}
    result = fetch.get(WIKIDATA, params, lambda data: _shortlist(data, lang), reserve=1)
    if result is None and "www.wikidata.org" not in fetch.limited:
        params = {"action": "query", "format": "json", "formatversion": "2", "titles": "|".join(batch),
                  "prop": "pageprops|description", "ppprop": "wikibase_item"}
        result = fetch.get(f"https://{lang}.wikipedia.org/w/api.php", params, _alternate, reserve=1)
    return result


def _claims(entity):
    """筛掉废弃声明、未知值和不匹配的数据类型，日期仅保留原声明精度。"""
    result = {}
    for prop in ("P31", *REFERENCE_PROPS, "P18", "P571"):
        values = []
        for claim in entity.get("claims", {}).get(prop, []):
            snak = claim["mainsnak"]
            if claim.get("rank") == "deprecated" or snak.get("snaktype", "value") != "value":
                continue
            raw = snak.get("datavalue", {}).get("value")
            if prop == "P18":
                value = raw if isinstance(raw, str) else None
            elif prop == "P571" and isinstance(raw, dict):
                width = {9: 4, 10: 7, 11: 10}.get(raw.get("precision"))
                stamp = raw.get("time", "")
                value = stamp[1:1+width] if width and re.match(r"^\+\d{4}-\d\d-\d\dT", stamp) else None
            elif isinstance(raw, dict) and QID.fullmatch(raw.get("id", "")):
                value = raw["id"]
            else:
                value = None
            if value and value not in values:
                values.append(value)
        if values:
            result[prop] = values
    return result


def classify(types, descriptions=None):
    """按相同规则筛选候选与入馆实体，混合类别优先排除。"""
    types = set(types)
    descriptions = descriptions or {}
    if types & BLOCKED:
        return None
    # 拟人猫类还需明确的虚构角色描述，避免把真实动物混入榜单。
    if types & CHARACTERS or ("Q27303706" in types and
            "fictional character" in descriptions.get("en", "").lower()):
        return "character"
    if types & TEMPLATES or ("Q2927074" in types and
            ("Q125191" in types or TEMPLATE_HINT.search(" ".join(descriptions.values())))):
        return "template"
    return None


def _entities(data):
    """角色类优先。网络模因还需图像模板证据，排除真人、团体、作品和品牌。"""
    result = {}
    for qid, entity in data["entities"].items():
        if not QID.fullmatch(qid) or entity.get("id") != qid:
            continue
        claims = _claims(entity)
        types = set(claims.get("P31", []))
        descriptions = _texts(entity, "descriptions")
        kind = classify(types, descriptions)
        if not kind:
            continue
        result[qid] = dict(qid=qid, kind=kind, names=_texts(entity, "labels"), titles=_links(entity),
                            descriptions=descriptions, claims=claims)
    return result


def _labels(data):
    """取关系目标的真实名称，不将目标人物自动纳入榜单。"""
    return {qid: _texts(entity, "labels") for qid, entity in data["entities"].items()
            if QID.fullmatch(qid) and entity.get("labels")}


def _details(fetch, batch):
    """只给快筛命中的实体取声明与精确跨语种站点链接。"""
    params = {"action": "wbgetentities", "format": "json", "ids": "|".join(batch),
              "props": "claims|labels|sitelinks|descriptions", "languages": "|".join(LOCALES),
              "sitefilter": "|".join(lang + "wiki" for lang in LOCALES)}
    return fetch.get(WIKIDATA, params, _entities, revision="entity-v2:") or {}


def _attach_labels(fetch, candidates):
    """合并引用查询，优先原作和作者；超出两批的关系仍保留原始编号。"""
    labels = {}
    refs = dict.fromkeys(qid for prop in REFERENCE_PROPS for c in candidates for qid in c["claims"].get(prop, []))
    for batch in _batches(list(refs)[:100]):
        params = {"action": "wbgetentities", "format": "json", "ids": "|".join(batch),
                  "props": "labels", "languages": "|".join(LOCALES)}
        labels.update(fetch.get(WIKIDATA, params, _labels) or {})
    for entry in candidates:
        entry["claim_labels"] = {q: labels[q] for p in REFERENCE_PROPS
                                 for q in entry["claims"].get(p, []) if q in labels}


def lookup_titles(lang, titles):
    """地区热词批量核验。保留调用方的原词为键，重定向、同名和未核实项留空。"""
    if lang not in LOCALES:
        raise ValueError("不支持的语言版本")
    original = {t: _title(t) for t in titles if isinstance(t, str) and 0 < len(t) <= 255
                and not any(c in t for c in "|:#\x1f")}
    matched = {}
    checked = {}
    with requests.Session() as session:
        fetch = _Fetcher(session, 12, None)
        for batch in _batches(dict.fromkeys(original.values())):
            items = _lookup(fetch, lang, batch) or {}
            matched.update({t: items[t] for t in batch if t in items})
        for batch in _batches(dict.fromkeys(matched.values()), 12):
            checked.update(_details(fetch, batch))
        _attach_labels(fetch, list(checked.values()))
    return {key: checked[matched[t]] for key, t in original.items()
            if t in matched and matched[t] in checked and checked[matched[t]]["names"]
            and checked[matched[t]]["titles"].get(lang) == t}


def _pageprops(data):
    """独立读取维基百科页面的实体编号，不跟随重定向，也不接纳消歧页面。"""
    pages = {}
    for page in data["query"]["pages"]:
        title = _title(page["title"])
        props = page.get("pageprops", {})
        qid = props.get("wikibase_item", "")
        if ("missing" in page or "invalid" in page or "redirect" in page
                or page.get("ns") != 0 or "disambiguation" in props or not QID.fullmatch(qid)):
            continue
        pages[title] = qid
    return pages


def _verify_titles(fetch, candidates):
    """逐语言批量反查全部页面。剔除错误映射和相应上榜记录，缺项单独留痕。"""
    missing = []
    total = 0
    for lang in LOCALES:
        targets = [c for c in candidates if lang in c["titles"]]
        total += len(targets)
        replies = {}
        for batch in _batches(dict.fromkeys(c["titles"][lang] for c in targets)):
            params = {"action": "query", "format": "json", "formatversion": "2",
                      "titles": "|".join(batch), "prop": "pageprops", "ppprop": "wikibase_item|disambiguation"}
            result = fetch.get(f"https://{lang}.wikipedia.org/w/api.php", params, _pageprops)
            if result is not None:
                replies.update({title: result.get(title) for title in batch})
        for entry in targets:
            title = entry["titles"][lang]
            actual = replies.get(title)
            if actual != entry["qid"]:
                reason = "unavailable" if title not in replies else ("qid_mismatch" if actual else "unverified")
                missing.append(dict(qid=entry["qid"], lang=lang, title=title, actual=actual, reason=reason))
                entry["titles"].pop(lang)
                entry["evidence"] = [row for row in entry["evidence"] if row["lang"] != lang]
    return {"titles_expected": total, "titles_verified": total - len(missing), "title_gaps": missing}


def _collect(fetch, start, languages, limit):
    """按日期轮询七个版本，合并重复上榜文章再轮流分配轻量查询。"""
    observed = {lang: 0 for lang in languages}
    checked = {lang: 0 for lang in languages}
    pages = {lang: defaultdict(list) for lang in languages}
    for offset in range(7):
        day = start + timedelta(days=offset)
        for lang in languages:
            url = f"{TOP}/{lang}.wikipedia/all-access/{day:%Y/%m/%d}"
            rows = fetch.get(url, {}, lambda data: _daily(data, lang, day))
            if rows is None:
                continue
            observed[lang] += 1
            for title, rank, views in rows:
                pages[lang][title].append(dict(url=url, rank=rank, views=views, date=day.isoformat(), lang=lang, title=title))

    batches = {}
    for lang, edition in pages.items():
        titles = sorted(edition, key=lambda t: (not TITLE_HINT.search(t), -sum(row["views"] for row in edition[t]), t))
        batches[lang] = iter(_batches(titles))
    matched = defaultdict(list)
    for _ in range(6):
        for lang, queue in batches.items():
            batch = next(queue, [])
            if not batch:
                continue
            results = _lookup(fetch, lang, batch)
            if results is None:
                continue
            checked[lang] += len(batch)
            for title in batch:
                if title in results:
                    matched[results[title]].append((lang, title))

    def priority(qid):
        """只用于分配核验顺序，日榜截断的观测值不能当成完整周流量。"""
        return -sum(r["views"] for lang, title in matched[qid] for r in pages[lang][title])

    candidates = []
    for batch in _batches(sorted(matched, key=priority), 12):
        result = _details(fetch, batch)
        for qid in batch:
            entry = result.get(qid)
            if not entry or not entry["names"]:
                continue
            evidence = [row for lang, title in entry["titles"].items()
                        for row in pages.get(lang, {}).get(title, [])]
            if evidence and any(entry["titles"].get(lang) == title for lang, title in matched[qid]):
                entry["evidence"] = evidence
                candidates.append(entry)
    verification = _verify_titles(fetch, candidates)
    candidates = [c for c in candidates if c["evidence"]]
    candidates.sort(key=lambda c: (-sum(row["views"] for row in c["evidence"]), c["qid"]))
    candidates = candidates[:limit]
    _attach_labels(fetch, candidates)
    coverage = {**verification, "expected_days": len(languages) * 7, "observed_days": sum(observed.values()),
                "by_language": observed, "distinct_pages": sum(map(len, pages.values())),
                "checked_by_language": checked, "pages_checked": sum(checked.values()),
                "shortlisted": len(matched), "cache_hits": fetch.hits,
                "errors": dict(fetch.errors), "skipped": fetch.skipped}
    return {"candidates": candidates, "coverage": coverage, "requests": fetch.count}


def discover_week(start: date, *, limit=12, request_budget=100, languages=None, cache_dir=None):
    """读取已结束的 UTC 自然周。无数据库写入，失败或缺失观测不按零流量处理。"""
    if start.weekday() or start + timedelta(days=7) > datetime.now(timezone.utc).date():
        raise ValueError("需要已结束自然周的周一日期")
    languages = tuple(LOCALES) if languages is None else tuple(dict.fromkeys(languages))
    if not languages or set(languages) - LOCALES.keys() or limit < 1 or request_budget < 0:
        raise ValueError("语言、候选数量或请求预算不合法")
    if cache_dir is None and has_app_context():
        cache_dir = current_app.config.get("DATA_DIR")
    directory = Path(cache_dir) / "discovery-v1" / start.isoformat() if cache_dir else None
    if directory:
        directory.mkdir(parents=True, exist_ok=True)
    with requests.Session() as session:
        return _collect(_Fetcher(session, request_budget, directory), start, languages, limit)
