"""核实七语维基条目和图片线索，仅将可追溯的候选交给复审。"""
from collections import Counter
from hashlib import sha1, sha256
from html import unescape
from html.parser import HTMLParser
from io import BytesIO
import json
import re
from urllib.parse import quote, unquote, urljoin, urlsplit

import requests
from PIL import Image

from . import LOCALES
from .discovery import HEADERS, QID

IDENTITY = re.compile(r'"wgWikibaseItemId"\s*:\s*"(Q[1-9]\d*)"')
DESIGN = re.compile(
    r"^(?:creation|appearance|development|creación|criação|création)\b|"
    r"\b(?:design|conception|character description|character development|physical appearance|"
    r"diseño|apariencia|aparência|apparence)\b|"
    r"設計|设计|創作|创作|外觀|外观|形象|造型|外見|デザイン|制作背景|디자인|외모|창작", re.I)
MEME = re.compile(r"\bm[eè]mes?\b|\bimage macro\b|表情包|迷因|网络梗|網路梗|ミーム|밈", re.I)
NOT_ART = re.compile(r"\b(?:cosplay|cosplayer|actor|actress|replica|logo|icon|statue|impersonator|"
                     r"portrays?|portrayed|author|creator)\b|扮演|雕像|コスプレ|코스프레", re.I)
FILE = re.compile(r"^/wiki/(?:File|文件|檔案|图像|Archivo|Ficheiro|Fichier|ファイル|파일):(.+\.(?:png|webp|jpe?g|gif|svg))$", re.I)


def _key(text):
    """统一字母大小写和分隔符，仅用于判断标题有无角色名。"""
    return re.sub(r"[\W_]", "", text.casefold())


def _safe_url(raw):
    """剔除带凭据、非法字符或非 HTTPS 的链接。"""
    try:
        url = urlsplit(raw)
        return (len(raw) <= 2048 and not re.search(r"[\s\\\x00-\x1f]", raw)
                and url.scheme == "https" and url.hostname and "." in url.hostname
                and url.username is None and url.port in (443, None))
    except ValueError:
        return False


class _Article(HTMLParser):
    """提取页面标题、文件说明页和带角色名的实际外部引文。"""

    def __init__(self, page, title, aliases):
        """只保留每种类型最明确的一条线索。"""
        super().__init__()
        self.page, self.title, self.aliases = page, title, aliases
        self.leads = {}
        self.tag = self.target = ""
        self.parts = []
        self.infobox = False
        self.file = None

    def _add(self, role, title, url, priority):
        """实际引文优先于文章章节，保留原语言标题供核实。"""
        if priority > self.leads.get(role, (0,))[0] and _safe_url(url):
            self.leads[role] = priority, dict(role=role, title=title[:200], url=url)

    def handle_starttag(self, tag, attrs):
        """只跟踪有真实目标的章节、图片和外链。"""
        attr = dict(attrs)
        classes = (attr.get("class") or "").split()
        if tag == "td" and "infobox-image" in classes:
            self.infobox = True
        if tag == "div" and self.file and "infobox-caption" in classes:
            self.tag, self.target, self.parts = tag, self.file, []
        if tag in ("h2", "h3", "h4") and attr.get("id"):
            self.tag, self.target, self.parts = tag, attr["id"], []
        if tag != "a" or not attr.get("href"):
            return
        if "mw-file-description" in classes:
            target = urljoin(self.page, attr["href"])
            link = urlsplit(target)
            match = FILE.fullmatch(unquote(link.path))
            if (link.hostname in (urlsplit(self.page).hostname, "commons.wikimedia.org")
                    and match and not link.query and not link.fragment):
                name = match[1].replace("_", " ")
                if not NOT_ART.search(name):
                    if self.infobox:
                        self.file = target
                    if any(alias in _key(name) for alias in self.aliases):
                        self._add("art", name, target, 1)
        elif "external" in classes and not self.tag:
            self.tag, self.target, self.parts = tag, attr["href"], []

    def handle_data(self, data):
        """兼容标题和引文内部的斜体及其他行内元素。"""
        if self.tag:
            self.parts.append(data)

    def handle_endtag(self, tag):
        """将已有锚点或原文引文归类，不用关键词猜测网址。"""
        if tag == "td":
            self.infobox = False
            self.file = None
        if self.tag != tag:
            return
        text = " ".join("".join(self.parts).split())
        self.tag = ""
        if tag == "div":
            if not NOT_ART.search(text) and any(alias in _key(text) for alias in self.aliases):
                self._add("art", text, self.target, 2)
            return
        role = "meme" if MEME.search(text) else "design" if DESIGN.search(text) else None
        if role and tag == "a":
            if any(alias in _key(text) for alias in self.aliases):
                self._add(role, text, self.target, 2)
        elif role:
            self._add(role, f"{self.title} · {text}", self.page + "#" + quote(self.target, safe="()"), 1)


def find_leads(candidate):
    """优先英文及热度最高的另一语种，每个角色最多两次请求，身份不符或失败则跳过。"""
    qid = candidate.get("qid")
    titles = candidate.get("titles") or {}
    if not isinstance(qid, str) or not QID.fullmatch(qid) or not isinstance(titles, dict):
        return []
    traffic = Counter()
    for row in candidate.get("evidence", []):
        if row.get("lang") in LOCALES and isinstance(row.get("views"), int):
            traffic[row["lang"]] += row["views"]
    langs = [lang for lang in LOCALES if isinstance(titles.get(lang), str) and titles[lang].strip()]
    langs.sort(key=lambda lang: (lang != "en", -traffic[lang]))
    aliases = {_key(name.split(" (")[0]) for name in (*titles.values(), *candidate.get("names", {}).values())
               if isinstance(name, str)}
    aliases = {alias for alias in aliases if len(alias) >= 2}
    best = {}
    for lang in langs[:2]:
        title = titles[lang]
        page = f"https://{lang}.wikipedia.org/wiki/{quote(title.replace(' ', '_'), safe='()')}"
        try:
            response = requests.get(page, headers=HEADERS, timeout=(4, 8), allow_redirects=False)
            if response.status_code != 200 or len(response.content) > 4_000_000:
                continue
            html = response.content.decode("utf-8")
            scripts = re.findall(r"<script\b[^>]*>(.*?)</script>", html, re.I | re.S)
            if {key for script in scripts for key in IDENTITY.findall(script)} != {qid}:
                continue
            article = _Article(page, title, aliases)
            article.feed(html)
            article.close()
        except (requests.RequestException, ValueError):
            continue
        for role, (score, row) in article.leads.items():
            if score > best.get(role, (0,))[0]:
                best[role] = score, row
        if len(best) == 3:
            break
    return [best[role][1] for role in ("art", "design", "meme") if role in best]


def _bounded_get(url, limit, **kwargs):
    """只读取成功且不跳转的有限响应，按解压后的字节数再次限制。"""
    with requests.get(url, headers=HEADERS, timeout=(4, 8), allow_redirects=False,
                      stream=True, **kwargs) as response:
        if response.status_code != 200 or int(response.headers.get("Content-Length", "0")) > limit:
            raise ValueError("上游未提供可核验文件")
        data = bytearray()
        for chunk in response.iter_content(65536):
            if len(data) + len(chunk) > limit:
                raise ValueError("文件超出预算")
            data.extend(chunk)
        return bytes(data), response.headers.get("Content-Type", "").partition(";")[0].lower()


def _art_source(candidate, lead):
    """仅接受已经按实体核验的语言版内、与角色名匹配的文件说明页。"""
    hosts = {f"{lang}.wikipedia.org" for lang in LOCALES if candidate.get("titles", {}).get(lang)}
    source = urlsplit(lead["url"])
    match = FILE.fullmatch(unquote(source.path))
    if (not hosts or source.hostname not in hosts | {"commons.wikimedia.org"} or not match
            or not _safe_url(lead["url"]) or source.query or source.fragment):
        return None
    name = match[1].replace("_", " ")
    if re.search(r"[/\\|:#?\x00-\x1f]", name) or NOT_ART.search(name + " " + lead["title"]):
        return None
    aliases = {_key(s.split(" (")[0]) for s in (*candidate["titles"].values(),
               *candidate.get("names", {}).values()) if isinstance(s, str)}
    if not any(len(a) >= 2 and (a in _key(name) or a in _key(lead["title"])) for a in aliases):
        return None
    return source.hostname, name


def _metadata(info, field):
    """仅抽取原始元数据中可阅读的署名与许可文本，不保留外部 HTML。"""
    value = info.get("extmetadata", {}).get(field, {}).get("value", "")
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", value)).split())[:320]


def _rights(info):
    """开放声明和链接须相符，仍要人工核对作品身份、署名和展示范围。"""
    label = _metadata(info, "LicenseShortName")
    license_url = _metadata(info, "LicenseUrl")
    if license_url.startswith("http://creativecommons.org/"):
        license_url = "https://" + license_url[7:]
    if not _safe_url(license_url):
        license_url = ""
    decision = "unknown"
    if re.search(r"fair use|non[- ]free|all rights reserved|copyrighted|\bNC\b|\bND\b", label, re.I):
        decision = "restricted"
    elif not _metadata(info, "Restrictions"):
        slug = re.fullmatch(r"CC (BY(?:-SA)?) (\d\.\d)", label, re.I)
        if ((label in {"CC0", "CC0 1.0"} and license_url.startswith(
                "https://creativecommons.org/publicdomain/zero/1.0/")) or
                (slug and license_url.startswith(
                    f"https://creativecommons.org/licenses/{slug[1].lower()}/{slug[2]}/"))):
            decision = "open_candidate"
    return label or "unknown", license_url, decision


def _art_bytes(info, name):
    """只从维基媒体图床获取对应文件，检查真实格式、原件摘要和缩略图比例。"""
    width, height = info["width"], info["height"]
    if not (isinstance(width, int) and isinstance(height, int) and min(width, height) >= 80):
        raise ValueError("文件尺寸过小")
    preview = info["size"] > 2_000_000 or width * height > 4_000_000 or info["mime"] == "image/svg+xml"
    image = info["thumburl" if preview else "url"]
    link = urlsplit(image)
    parts = unquote(link.path).split("/")
    if (not _safe_url(image) or link.hostname not in {"upload.wikimedia.org", "thumb.wikimedia.org"}
            or link.fragment or not link.path.startswith("/wikipedia/") or ".." in parts
            or name.replace(" ", "_") != parts[-2 if preview else -1]):
        raise ValueError("图床与原件不符")
    raw, mime = _bounded_get(image, 2_000_000)
    if not preview and (mime != info["mime"] or len(raw) != info["size"]
                        or sha1(raw).hexdigest() != info["sha1"]):
        raise ValueError("原件已发生变化")
    with Image.open(BytesIO(raw), formats=["JPEG", "PNG", "WEBP"]) as im:
        w, h = im.size
        if (Image.MIME[im.format] != mime or w * h > 4_000_000 or min(w, h) < 80 or getattr(im, "is_animated", False)
                or (not preview and im.size != (width, height))
                or abs(w * height - width * h) > max(width, height)):
            raise ValueError("图片格式或尺寸不符")
        im.load()
    return dict(image=image, mime=mime, width=w, height=h, sha256=sha256(raw).hexdigest(), preview=preview)


def find_art(candidate, leads):
    """最多请求一次文件元数据和一次图像。任何候选都须先经复审，不替代三视图。"""
    try:
        qid = candidate["qid"]
        if (not QID.fullmatch(qid) or candidate.get("kind", "character") != "character"
                or candidate.get("depicts_real_people") or "Q5" in candidate.get("claims", {}).get("P31", [])):
            return []
        lead = next((row for row in leads if row.get("role") == "art"), None)
        source = _art_source(candidate, lead) if lead else None
        if not source:
            return []
        host, name = source
        params = dict(action="query", format="json", formatversion=2, prop="imageinfo",
                      titles="File:" + name, iiprop="url|size|mime|sha1|extmetadata", iiurlwidth=640,
                      iiextmetadatafilter="Artist|Attribution|Credit|LicenseShortName|LicenseUrl|Restrictions")
        raw, _ = _bounded_get(f"https://{host}/w/api.php", 160_000, params=params)
        page, = json.loads(raw)["query"]["pages"]
        if (page.get("ns") != 6 or page["title"].partition(":")[2].replace("_", " ") != name
                or page.get("imagerepository") not in {"local", "shared"}):
            return []
        info, = page["imageinfo"]
        filedata = _art_bytes(info, name)
        license_name, license_url, rights = _rights(info)
        credit = _metadata(info, "Attribution") or _metadata(info, "Artist") or _metadata(info, "Credit")
        return [dict(role="art", title=lead["title"], url=lead["url"], qid=qid, state="needs_review",
                     credit=credit, license=license_name, license_url=license_url, rights_status=rights, **filedata)]
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, OSError, SyntaxError,
            Image.DecompressionBombError, requests.RequestException):
        return []
