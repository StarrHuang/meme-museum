"""把单件馆藏与定期榜单整理成可复制、可核对的公开引用。"""
from __future__ import annotations

from hashlib import sha256
import json
import re
from urllib.parse import urlencode, urlsplit

from flask import current_app, g

from . import chart_issues as charts, translate as L
from .exhibitions import depicts_real_people
from .frog import PIXEL_ENTRY, PIXEL_ROOT, PIXEL_WORK, gallery, portraits


def permalink(target):
    """从站点配置创建公开链接，避免把访客的查询、草稿或登录态转发出去。"""
    return f"{current_app.config['PUBLIC_ORIGIN']}/memes/{g.lang}/{target}/"


def section(item):
    """月结、月内进度和周刊的名称保持区分。"""
    if item["kind"] == "weekly":
        return L("Weekly", "周榜", "Semanal", "Semanal", "Hebdo", "週間", "주간")
    if charts.provisional(item):
        return L("Month to date", "本月至今", "Mes hasta la fecha", "Mês até agora", "Mois en cours", "月間速報", "이달 누적")
    return L("Monthly", "月榜", "Mensual", "Mensal", "Mensuel", "月間", "월간")


def period_path(issue):
    """固定期末日，后续补刊不会覆盖已引用的数字。"""
    return f"rankings/{issue['kind']}/{issue['end']}"


def links(issues):
    """最新刊期只从当前公开的集合中选择。"""
    output = []
    for kind in ("weekly", "monthly"):
        issue = next((v for (k, _), v in issues.items() if k == kind), None)
        if issue:
            output.append(dict(kind=kind, path=period_path(issue), label=section(issue)))
    return output


def _fit(text, limit=240):
    """保守计算非拉丁字符的占位，给 X 缩短后的链接留足空间。"""
    length = 0
    for i, char in enumerate(text):
        length += 1 if ord(char) <= 0x10ff else 2
        if length > limit - 2:
            return text[:i].rstrip() + "…"
    return text


def _plain(text):
    """保留署名，去掉会触发自动提及的符号、控制符和额外的可点击地址。"""
    if not isinstance(text, str):
        return ""
    return " ".join(re.sub(r"https?://\S+|[\u202a-\u202e\u2066-\u2069]", "", text or "",
                           flags=re.I).replace("@", "＠").split())


def _packet(key, text, draft, **values):
    """预填可编辑的 Web Intent，不加载站外脚本，不申请授权或发帖。"""
    url = permalink(key)
    intent = "https://x.com/intent/tweet?" + urlencode({"text": _fit(draft), "url": url + "?via=x"})
    return dict(key=key, url=url, intent=intent, quote=text, **values)


def _record(entry, work, exhibit, author, source, media):
    """只为已核许可与文件路径的本地素材绘制完整插图。其他项目用文字引用。"""
    image = ""
    credit = _plain(source.get("credit", ""))
    if work and not source:
        credit = _plain(author.handle)
    if not work and author:
        credit = _plain(author.handle)
    hero = ((exhibit.get("data") or {}).get("hero") or (entry.details or {}).get("catalog_hero") or {})
    byline = hero.get("credit", "")
    if isinstance(byline, dict):
        byline = byline.get(g.lang) or byline.get("en", "")
    if not work and not credit and isinstance(byline, str):
        credit = _plain(byline)
    if depicts_real_people(entry):
        return "", credit
    if entry.slug == PIXEL_ENTRY and (not work or work.slug == PIXEL_WORK):
        if media in (PIXEL_ROOT + "belly-laugh.gif", PIXEL_ROOT + "poster.png"):
            image, credit = PIXEL_ROOT + "poster.png", "Maple498 · Naiwa Codex Pet · CC BY 4.0"
    elif entry.slug == "milky-frog":
        rec = next((r for r in gallery()["works"] if r["slug"] == work.slug), {}) if work else gallery()["hero"]
        if rec.get("src") == media and rec.get("license") == "Credit on repost · Neta Milk Frog Wiki":
            image, credit = media, "Neta · Milk Frog Wiki / 奶蛙百科"
    elif not work and entry.slug in portraits():
        rec = portraits()[entry.slug]
        if rec["src"] == media and rec["license"] in {"CC BY-SA 4.0", "CC BY 2.0"}:
            image, credit = media, rec["credit"] + " · " + rec["license"]
    if not work and not credit:
        row = exhibit.get("post_card") or (exhibit.get("animation_record") or {}).get("card") or {}
        label = row.get("credit")
        if isinstance(label, str):
            credit = _plain(label)
    return image, credit


def record(entry, title, summary, *, media=None, work=None, author=None, source=None, exhibit=None):
    """分享文字始终分开标明原出处与本站，实名模板只提供公开档案引用。"""
    source, exhibit = source or {}, exhibit or {}
    image, credit = _record(entry, work, exhibit, author, source, media)
    if not credit and not work:
        for ref in entry.sources or []:
            url = ref.get("url", "") if isinstance(ref, dict) else ""
            if isinstance(url, str) and re.fullmatch(r"https://[A-Za-z0-9.-]+(?:/.*)?", url):
                credit = urlsplit(url).hostname
                break
    target = "works/" + work.slug if work else "wiki/" + entry.slug
    kind = (L("Collection", "作品库", "Colección", "Coleção", "Collection", "作品集", "작품 모음")
            if work else "Meme Wiki")
    name = _plain(title)
    words = [name]
    if credit:
        words.append(credit)
    words.append("via Meme Museum")
    text = "\n".join(words)
    draft = " · ".join([_fit(name, 92)] + ([_fit(credit, 96)] if credit else []) + ["via Meme Museum"])
    # 文字摘要仅用公开档案内容。作品正文不自动复制到卡片或发帖草稿。
    excerpt = (entry.names.get(g.lang) or entry.names.get("en", "")) if work else summary
    return _packet(target, text, draft, image=image, title=name, eyebrow=kind, excerpt=_plain(excerpt)[:300],
                   credit=credit, type="record", alt=" · ".join(words))


def graphic_path(data):
    """预览按站点、语言及渲染数据寻址。自托管部署不会无意链接到别人的馆。"""
    raw = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return charts.ROOT / "images" / (data["key"].split("/")[1] + "-" + data["end"] + "-" +
                                     g.lang + "-" + sha256(raw).hexdigest()[:16] + ".png")


def issue_packet(issue, rows, names):
    """网页、下载图、引用文本及 X 草稿共用同一排序和覆盖范围。"""
    cover = charts.coverage(issue)
    key = period_path(issue)
    title = "Meme Charts · " + section(issue)
    dates = f"{issue['start']} – {issue['end']}"
    metric = L("Platform-days", "上榜平台天数", "Días por plataforma", "Dias por plataforma",
               "Jours par plateforme", "掲載延べ日数", "플랫폼별 누적 일수")
    sample = (f"{cover['observed']}/{cover['expected']} " +
              L("daily lists", "份日榜", "listas diarias", "listas diárias", "listes journalières", "件の日別チャート", "일간 차트"))
    names_in = L("Names on social charts", "社交榜题名提及", "Nombres en redes", "Nomes nas redes",
                 "Noms sur les réseaux", "SNS の話題名", "소셜 차트 등장 이름")
    leaders = [dict(rank=r["rank"], name=names[r["slug"]], count=r["count"]) for r in rows if r["rank"] <= 3][:4]
    lines = [f"#{r['rank']} {r['name']} · {r['count']}" for r in leaders]
    head = [title + " · Meme Museum", dates, f"{names_in} · {sample}", metric]
    draft = "\n".join(head)
    for line in lines:
        trial = draft + "\n" + _plain(line)
        if trial != _fit(trial):
            break
        draft = trial
    text = "\n".join(head + lines)
    packet = _packet(key, text, draft, title=title, type="chart", dates=dates, metric=metric,
                     rows=leaders, end=issue["end"], sample=sample, scope=names_in, alt=text.replace("\n", ". "))
    return packet
