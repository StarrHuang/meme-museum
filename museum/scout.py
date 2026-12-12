"""每周补采公开模板榜和授权图源观察池。内容与出处由登记表约束，热度由外部观测决定。"""
import fcntl
import json
import re
import sys
from io import BytesIO
from PIL import Image
from datetime import datetime, timedelta
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

import click
import requests
from flask import current_app
from flask.cli import with_appcontext

from .discovery import _Fetcher, _details
from .models import Entry, db, now
from .reference_leads import _bounded_get
from .regions import key
from .trends import _fetch_daily

FEED = "https://api.imgflip.com/get_memes"
DATA = Path(__file__).parent / "data"


class ScoutRun(db.Model):
    """保留抓取时刻、分源结果和未核验模板队列，重试只补失败项。"""
    __tablename__ = "museum_scout_runs"
    monday = db.Column(db.Date, primary_key=True)
    report = db.Column(db.JSON, nullable=False)


@lru_cache
def catalogue():
    """只消费经过发布流程固定的图源清单，远端没有修改出站域名的权限。"""
    return json.loads((DATA / "signal-collection.json").read_text())


def verify_media(record, checked=None):
    """仅在入馆时核对原始字节，其后交给现有周巡检。"""
    url = record["src"]
    if not re.fullmatch(r"https://(?:i\.imgflip\.com/[0-9a-z]+\.(?:jpg|png)|the-one-piece\.net/img/chara/cr-(?:luffy|zoro)\.webp)", url):
        return False
    raw, mime = checked or _bounded_get(url, 4_000_000)
    return mime in {"image/png", "image/jpeg", "image/webp"} and sha256(raw).hexdigest() == record["sha"]


def template_chart():
    """记录榜内顺序与稳定编号，不转发远端文本、网址或图片到公共页面。"""
    raw, _ = _bounded_get(FEED, 1_000_000)
    data = json.loads(raw)
    if data.get("success") is not True or not isinstance(data.get("data", {}).get("memes"), list):
        return {}
    board = {}
    for rank, item in enumerate(data["data"]["memes"][:100], 1):
        if not isinstance(item, dict):
            continue
        ident = item.get("id")
        name, src = item.get("name"), item.get("url")
        if (not isinstance(ident, str) or not re.fullmatch(r"[1-9][0-9]{0,15}", ident)
                or not isinstance(name, str) or not 0 < len(name) <= 150
                or not isinstance(src, str) or not re.fullmatch(r"https://i\.imgflip\.com/[a-z0-9]+\.(?:jpg|png)", src)):
            continue
        board.setdefault(ident, dict(name=name, rank=rank, src=src))
    return board


def character_signals(records, monday):
    """用 Wikidata 的实体类型、逐语言标题、已结束周的七日实测交叉确认角色。"""
    ids = [item["external"] for item in records]
    if not ids:
        return {}
    with requests.Session() as session:
        matches = _details(_Fetcher(session, 1, None), ids)
    signals = {}
    for record in records:
        item = matches.get(record["external"], {})
        if item.get("kind") != "character" or item.get("titles") != record["titles"]:
            continue
        start, end = monday - timedelta(days=7), monday - timedelta(days=1)
        days, url = _fetch_daily("en", item["titles"]["en"], start, end)
        if days:
            signals[record["external"]] = dict(url=url, title="Wikipedia (EN)", date=str(end),
                start=str(start), views=sum(day["views"] for day in days), days=days)
    return signals


def admit(record, signal, *, checked=None):
    """识别重名、旧档案和私有稿，阻断错配、改图与权限继承。"""
    slug, ident = record["slug"], record["external"]
    existing = db.session.get(Entry, slug)
    if existing:
        return "known" if (existing.details or {}).get("scout_id") == ident else "conflict"
    labels = {key(s) for s in record["names"].values()}
    for entry in Entry.query.all():
        details = entry.details or {}
        if (ident in (details.get("scout_id"), details.get("qid")) or
                any(key(name) in labels for name in entry.names.values()) or
                any(details.get("article_titles", {}).get(lang) == title for lang, title in record.get("titles", {}).items())):
            return "conflict"
    if not verify_media(record, checked=checked):
        return "image-mismatch"
    character = record["kind"] == "character"
    hero = dict(src=record["src"], url=record["page"], credit=record["credit"] if character else "Imgflip",
                alt=record["names"], width=record["width"], height=record["height"],
                origin="publisher" if character else "template", reviewed_media_sha256=record["sha"],
                framing="wide" if record["width"] > record["height"] else "tall")
    if character:
        hero["original_url"] = record["src"]
    details = dict(scout_id=ident, discovery=signal, catalog_hero=hero, depicts_real_people=False,
                   allow_remix=False, allow_ai=False, allow_story=False)
    if character:
        details.update(qid=ident, article_titles=record["titles"])
    from .weekly_drafts import text_map
    crew = {"monkey-d-luffy": "roronoa-zoro", "roronoa-zoro": "monkey-d-luffy"}
    if slug in crew:
        label = text_map("Straw Hat Pirates", "草帽海贼团", "Sombrero de Paja", "Chapéus de Palha",
                         "Équipage du Chapeau de paille", "麦わらの一味", "밀짚모자 일당")
        details["relations"] = [dict(slug=crew[slug], label=label, source_urls=[record["source"]])]
    elif slug == "mocking-spongebob":
        label = text_map("Character", "原角色", "Personaje", "Personagem", "Personnage", "元のキャラクター", "원작 캐릭터")
        details["relations"] = [dict(slug="spongebob-squarepants", label=label, source_urls=[record["source"]])]
    sources = [dict(url=record["source"], title="ONE PIECE" if character else record["credit"]),
               dict(url=record["page"], title=hero["credit"]), dict(url=signal["url"], title=signal["title"])]
    if character:
        sources.append(dict(url="https://www.wikidata.org/wiki/"+ident, title="Wikidata · "+ident))
    db.session.add(Entry(slug=slug, kind=record["kind"], status="basic", names=record["names"],
                         summaries=record["summaries"], sources=sources, details=details))
    db.session.flush()
    return "new"


def _capture(monday, timestamp, row):
    """把本期已获证据冻结，重试不能刷榜或擦除失败追踪。"""
    report = dict(row.report or {})
    outcomes = dict(report.get("outcomes", {}))
    report["attempts"] = report.get("attempts", 0) + 1
    report["checked"] = timestamp.isoformat()
    if not report.get("board"):
        try:
            report["board"] = template_chart()
            report["observed"] = timestamp.isoformat()
        except (requests.RequestException, ValueError, TypeError, AttributeError):
            report["board"] = {}
    board = report["board"]
    remaining = [r for r in catalogue() if outcomes.get(r["slug"], {}).get("state") in (None, "unavailable")]
    characters = [r for r in remaining if r["kind"] == "character"]
    try:
        signals = character_signals(characters, monday)
    except (requests.RequestException, ValueError, OSError):
        signals = {}
    for record in remaining:
        ident, slug = record["external"], record["slug"]
        signal = None
        state = "unavailable"
        if record["kind"] == "template" and board:
            item = board.get(ident)
            if not item:
                state = "not-ranked"
            elif item["name"] != record["names"]["en"] or item["src"] != record["src"]:
                state = "source-changed"
            else:
                signal = dict(url=FEED, title="Imgflip", date=report["observed"][:10], rank=item["rank"])
        elif ident in signals:
            if signals[ident]["views"] > 0:
                signal = signals[ident]
            else:
                state = "no-views"
        if signal:
            try:
                state = admit(record, signal)
            except (requests.RequestException, ValueError, OSError):
                state = "unavailable"
        outcomes[slug] = dict(state=state, signal=signal)
    report["outcomes"] = outcomes
    report["complete"] = bool(board) and all(o["state"] != "unavailable" for o in outcomes.values())
    row.report = report
    db.session.add(row)
    db.session.commit()
    return report


def compact(report):
    """展示真实新增、异常和本周新增待辨认的模板，不把全部候选计入新增。"""
    prior = db.session.query(ScoutRun).order_by(ScoutRun.monday.desc()).offset(1).first()
    known = set()
    older = set(prior.report.get("board", {})) if prior else set()
    for (previous,) in db.session.query(ScoutRun.report).order_by(ScoutRun.monday.desc()).limit(12):
        known.update(k for k, v in previous.get("assessed", {}).items() if v["decision"] != "hold")
    known.update(r["external"] for r in catalogue())
    known.update(report.get("assessed", {}))
    known.update((e.details or {}).get("scout_id") for e in Entry.query.all())
    known.add("112126428")  # 已有的真人模板《分心男友》只供查阅。
    queue = [{"id": ident, **v, "digest": digest(report, ident)} for ident, v in report.get("board", {}).items()
             if ident not in known]
    queue.sort(key=lambda item: (item["id"] in older, item["rank"]))
    return {**{k: v for k, v in report.items() if k != "board"}, "templates": len(report.get("board", {})),
            "review": queue[:max(0, 12 - len(report.get("assessed", {})))]}


def scout(timestamp=None):
    """按当前 UTC 周互斥运行。单周最多三轮，间隔六小时；成功后仅回读。"""
    timestamp = timestamp or now()
    monday = timestamp.date() - timedelta(days=timestamp.weekday())
    with (Path(current_app.config["DATA_DIR"]) / "scout.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"status": "busy"}
        row = db.session.get(ScoutRun, monday) or ScoutRun(monday=monday)
        report = row.report or {}
        if report and (report["complete"] or report["attempts"] >= 3 or
                       timestamp < datetime.fromisoformat(report["checked"]) + timedelta(hours=6)):
            return {**compact(report), "reused": True}
        return compact(_capture(monday, timestamp, row))


def digest(report, ident):
    """将审查回执与本期、榜位、标题和具体 URL 绑定。"""
    return sha256(json.dumps([report["observed"], ident, report["board"][ident]], sort_keys=True).encode()).hexdigest()


def assess(row, receipt):
    """接收运营端对新模板的核图回执，生成仅供浏览的基础节点。完整内容和授权始终隔离。"""
    from .weekly_drafts import text_map
    row = db.session.query(ScoutRun).filter_by(monday=row.monday).with_for_update().populate_existing().one()
    report = dict(row.report)
    ident = receipt.get("id")
    candidate = next((item for item in compact(report)["review"] if item["id"] == ident), None)
    if not candidate or receipt.get("digest") != candidate["digest"]:
        raise ValueError("不在本次待核图队列或已处理")
    state = receipt.get("decision")
    model = receipt.get("model")
    if not isinstance(model, str) or not re.fullmatch(r"gemini-[a-z0-9.-]{2,42}", model):
        raise ValueError("必须记录 Gemini 实际模型")
    if state not in ("verified", "hold", "excluded"):
        raise ValueError("未知结论")
    note = receipt.get("note")
    if not isinstance(note, str) or not 8 <= len(note) <= 400:
        raise ValueError("缺少审图说明")
    audit = {"decision": state, "model": model, "note": note, "checked": now().isoformat()}
    if state == "verified":
        if (any(receipt.get(k) is not True for k in ("searched", "visual_match", "safe", "fictional", "established"))
                or receipt.get("real_person") is not False or not re.fullmatch(r"[A-Za-z0-9 .!?,&'()-]{3,80}", candidate["name"])):
            raise ValueError("身份或风险不明确")
        if not re.fullmatch(r"https://knowyourmeme\.com/memes/[a-z0-9-]{2,120}", str(receipt.get("source"))):
            raise ValueError("缺少独立的模板出处")
        raw, mime = _bounded_get(candidate["src"], 4_000_000)
        fingerprint = sha256(raw).hexdigest()
        if fingerprint != receipt.get("sha256"):
            raise ValueError("源图已经变更")
        with Image.open(BytesIO(raw), formats=["JPEG", "PNG"]) as im:
            if min(im.size) < 128 or im.width*im.height > 10_000_000 or Image.MIME[im.format] != mime:
                raise ValueError("图像不合格")
            width, height = im.size
            im.verify()
        name = candidate["name"]
        summary = text_map("Meme template", "表情模板", "Plantilla de meme", "Modelo de meme", "Modèle de mème",
                           "ミームテンプレート", "밈 템플릿")
        record = dict(slug="imgflip-"+ident, kind="template", external=ident, src=candidate["src"],
                      page="https://imgflip.com/memetemplate/"+ident, source=receipt["source"], credit="Know Your Meme",
                      names=dict.fromkeys(summary, name), width=width, height=height, sha=fingerprint,
                      summaries={k: name+" · "+v for k,v in summary.items()})
        if isinstance(receipt.get("zh"), str) and re.fullmatch(r"[一-龥·]{2,24}", receipt["zh"]):
            record["names"]["zh"] = receipt["zh"]
        signal = dict(url=FEED, title="Imgflip", rank=candidate["rank"], date=report["observed"][:10])
        audit.update(sha256=fingerprint, source=receipt["source"], outcome=admit(record, signal, checked=(raw, mime)))
        if audit["outcome"] == "new":
            report["outcomes"] = {**report["outcomes"], record["slug"]: {"signal": signal, "state": "new"}}
    report["assessed"] = {**report.get("assessed", {}), ident: audit}
    row.report = report
    db.session.commit()
    return audit


@click.command("weekly-scout")
@click.option("--status", is_flag=True, help="只读最近一次快照")
@click.option("--apply", is_flag=True, help="从标准输入读取单个新模板核图回执")
@with_appcontext
def scout_command(status, apply):
    """采集公开热门模板并核实角色观察池。"""
    if status or apply:
        row = ScoutRun.query.order_by(ScoutRun.monday.desc()).first()
        if apply:
            if not row or status or row.monday != now().date()-timedelta(days=now().weekday()):
                raise click.ClickException("未选中本周待审数据")
            try:
                receipt = json.loads(sys.stdin.read(8193))
                if not isinstance(receipt, dict):
                    raise ValueError("需要单个核图回执")
                data = assess(row, receipt)
            except (ValueError, OSError, requests.RequestException) as exc:
                raise click.ClickException("回执或图源未通过校验") from exc
        else:
            data = compact(row.report) if row else {"status": "absent"}
    else:
        data = scout()
    click.echo(json.dumps(data, ensure_ascii=False))
