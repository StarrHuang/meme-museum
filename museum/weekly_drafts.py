"""将结构化事实转写为七语提案，限制每周初审、重复推理和图片曝光。"""
from hashlib import sha256
import json
from pathlib import Path

from flask import abort, current_app

from . import LOCALES
from .community import WikiRevision, _ai_moderate
from .model_evidence import model_checklist
from .models import db, Entry, User
from .trends import Trend


def text_map(*values):
    """按站点语言顺序构建七语字段。"""
    return dict(zip(LOCALES, values, strict=True))


FIELDS = {
    "P4584": text_map("First appearance", "首次登场", "Primera aparición", "Primeira aparição", "Première apparition", "初登場", "첫 등장"),
    "P170": text_map("Created by", "创作者署名", "Creación", "Criação", "Création", "作者", "창작자"),
    "P1080": text_map("Fictional universe", "所属世界", "Universo ficticio", "Universo ficcional", "Univers de fiction", "作品世界", "작품 세계"),
    "P1441": text_map("Appearances", "登场作品", "Apariciones", "Aparições", "Apparitions", "登場作品", "등장 작품"),
}
BASED = text_map("Based on", "设计原型", "Basado en", "Baseado em", "Inspiré de", "原案", "모티브")



def _sections(item):
    """每条事实链接原属性。不把作品列表的第一项写成首次登场。"""
    sections = []
    for prop, title in FIELDS.items():
        names = [item.get("claim_labels", {}).get(q) for q in item["claims"].get(prop, [])]
        names = [n for n in names if n and any(n.values())]
        if not names or (prop == "P4584" and len(names) != 1):
            continue
        if prop == "P1441":
            names = names[:3]
        if prop == "P170" and len(names) > 8:
            continue
        texts = {}
        for lang in LOCALES:
            values = [n.get(lang) or n.get("en") or next(iter(n.values())) for n in names]
            texts[lang] = ("、" if lang in ("zh", "ja") else ", ").join(dict.fromkeys(values))
        sections.append(dict(property=prop, title=title, text=texts,
                             url=f"https://www.wikidata.org/wiki/{item['qid']}#{prop}", source="Wikidata · " + prop))
    return sections


def _relations(item):
    """仅将有明确来源、能回到公开角色页的引用连成关系，不以共同热度推断衍生。"""
    ids = set(item["claims"].get("P144", ())) - {item["qid"]}
    if not ids:
        return []
    links = []
    for other in Entry.query.filter(Entry.kind == "character", Entry.status.in_(("basic", "published"))):
        if (other.details or {}).get("qid") in ids:
            links.append(dict(entry_slug=other.slug, label=BASED,
                              source_urls=[f"https://www.wikidata.org/wiki/{item['qid']}#P144"]))
    return links


def private_root():
    """文件保存在非网页目录。仅通过逐次验证的审核与公开路由按角度读取。"""
    return Path(current_app.config["DATA_DIR"]) / "weekly-evidence"


def view_path(view):
    """把核验器的规范相对路径限定在证据目录内。"""
    root = private_root().resolve()
    target = (root / view["path"].removeprefix("/memes/static/")).resolve()
    if not target.is_relative_to(root):
        abort(404)
    return target


def _model(entry):
    """不为模板或真人启用角色建模，资料不合格时只给审核员看缺口。"""
    if entry.kind != "character" or entry.details.get("depicts_real_people"):
        return None
    path = private_root() / (entry.slug + ".json")
    packet = None
    if path.is_file():
        try:
            packet = json.loads(path.read_text()) if path.stat().st_size <= 64_000 else {}
        except (OSError, ValueError):
            packet = {}
    return model_checklist(entry.slug, packet, static_root=private_root())


def _digest(value):
    """指纹不含会变化的名次、流量和抓取时间。"""
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _payload(entry, content):
    """审核只发送唯一事实值和必要署名，不发送网页、热度明细或重复的七份模板。"""
    return {"type": "virtual_archive", "qid": content["qid"], "names": list(dict.fromkeys(entry.names.values())),
            "facts": {s["property"]: list(dict.fromkeys(s["text"].values())) for s in content["sections"]},
            "based_on": [r["entry_slug"] for r in content["relations"]],
            "credits": [v["credit"] for v in (content["model"] or {}).get("views", [])]}


def _reviewable_model(entry, report):
    """复审前重复检查同一版本、同一角度和文件摘要，阻止审批时换图。"""
    if not report or report.get("state") != "needs_review":
        return None
    if entry.kind != "character" or entry.details.get("depicts_real_people"):
        abort(409)
    confirmed = model_checklist(entry.slug, report, static_root=private_root(), approved=True)
    if confirmed["state"] != "approved":
        abort(409)
    return confirmed


def approve_weekly(entry, row):
    """仅接收本馆生成且未变更的提案。权限、人物标记与此前版本均不能被自动扩大。"""
    author = db.session.get(User, row.author_id)
    changes = row.changes
    if (row.revision_type != "weekly-discovery" or not author or author.role != "archive"
            or author.handle != "museum-collections" or entry.owner_id is not None
            or changes.get("qid") != entry.details.get("qid") or not entry.details.get("discovery")
            or changes.get("digest") != _digest({k: v for k, v in changes.items() if k != "digest"})):
        abort(409)
    model = _reviewable_model(entry, changes.get("model"))
    if not changes["sections"] and not model:
        abort(409)
    details = dict(entry.details)
    if changes["sections"]:
        details["catalog_sections"] = changes["sections"]
    if model:
        details["approved_model"] = model
        if not details.get("catalog_hero") and not details.get("media_path"):
            front = model["views"][0]
            details["catalog_hero"] = {
                "src": f"/memes/en/plates/{entry.slug}/front/{front['sha256']}/",
                "alt": entry.names, "credit": front["credit"], "url": front["source"],
                "license": front["rights"], "license_url": front["permission_url"]}
    known = {r["url"] for r in entry.sources}
    entry.sources = [*entry.sources, *(r for r in row.sources if r["url"] not in known)]
    entry.details = details
    entry.status = "published"


def prepare_drafts(queue, quota, week, *, supplement=None, refresh=False):
    """全部生成可追溯稿件。只按限额给有变化且证据合格的高关注档案调用一次初审。"""
    from .reference_leads import find_leads
    from .cover_queue import collect_cover
    curator = User.query.filter_by(handle="museum-collections", role="archive").one()
    counts = db.session.query(Trend.slug, db.func.sum(Trend.views), db.func.count(Trend.id)).filter_by(
        region="global", week_start=week).group_by(Trend.slug).all()
    expected = {e.slug: len(e.details.get("article_titles", {})) for e in
                Entry.query.filter(Entry.slug.in_([c["slug"] for c in queue]))}
    traffic = {slug: views for slug, views, n in counts if expected.get(slug) == n}
    traffic.update(supplement or {})
    results, calls = [], 0
    for candidate in sorted(queue, key=lambda c: -traffic.get(c["slug"], 0)):
        entry = db.session.get(Entry, candidate["slug"])
        item = candidate["item"]
        if (not entry or entry.status not in ("basic", "published") or entry.owner_id is not None
                or not entry.details.get("discovery") or entry.details.get("qid") != item["qid"]):
            continue
        query = WikiRevision.query.filter_by(entry_slug=entry.slug)
        prior = query.filter_by(record_mode="weekly").order_by(WikiRevision.id.desc()).first()
        model = _model(entry)
        sections = _sections(item)
        if prior and not refresh:
            leads = prior.changes.get("leads", [])
        else:
            leads = find_leads(item)
        cover_state = collect_cover(entry, item, leads, week)
        doc = {"qid": item["qid"], "sections": sections, "relations": _relations(item),
               "model": model, "leads": leads, "names": entry.names}
        doc["digest"] = _digest(doc)
        row = prior
        if not prior or prior.changes.get("source_digest", prior.changes.get("digest")) != doc["digest"]:
            if prior and prior.status in ("pending", "ai_blocked"):
                prior.status = "superseded"
            version = db.session.query(db.func.max(WikiRevision.version)).filter_by(entry_slug=entry.slug).scalar() or 0
            row = WikiRevision(entry_slug=entry.slug, author_id=curator.id, revision_type="weekly-discovery",
                               record_mode="weekly", language="en", base_version=version, changes=doc,
                               sources=entry.sources, status="ai_blocked", ai_status="unavailable")
            db.session.add(row)
        if row.status == "ai_blocked" and row.ai_status == "unavailable":
            eligible = not model or model["state"] in ("missing", "needs_review")
            views = (model or {}).get("views", [])
            if not eligible or not (views or sections):
                row.ai_reason = "Evidence incomplete"
            elif entry.slug not in traffic:
                row.ai_reason = "Waiting for full week"
            elif calls >= quota:
                row.ai_reason = "Weekly review budget reached"
            elif not current_app.config.get("AI_MODERATION_ADAPTER"):
                row.ai_reason = "Local review service unavailable"
            else:
                payload = _payload(entry, doc)
                if len(json.dumps(payload, ensure_ascii=False).encode()) > 4096:
                    row.ai_reason = "Review packet too large"
                else:
                    calls += 1
                    row.ai_status, row.ai_reason = _ai_moderate(payload, [str(view_path(v)) for v in views] or None)
                    if row.ai_status in ("passed", "flagged"):
                        row.status = "pending"
        db.session.flush()
        results.append({"slug": entry.slug, "revision": row.id, "status": row.status, "ai": row.ai_status,
                        "cover": cover_state, "views": traffic.get(entry.slug), "facts": len(row.changes["sections"]), "leads": len(leads), "model": model["state"] if model else "excluded",
                        "missing": model["missing"] if model else []})
    return results, calls
