"""以七语维基条目的实际链接和锚点为审核线索。只读 HTML，不抓图片或推断授权。"""
from collections import Counter
from html.parser import HTMLParser
import re
from urllib.parse import quote, unquote, urljoin, urlsplit

import requests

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
