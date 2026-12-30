"""奶蛙专题所用的策展素材、作品署名和逐件许可。"""
from functools import lru_cache
import json
from pathlib import Path

from .exhibitions import catalogued_example
from .models import Entry, User, Work, db

PIXEL_ENTRY = "nai-wa-codex-pet"
PIXEL_WORK = "nai-wa-belly-laugh"
PIXEL_ROOT = "/memes/static/pixel-frog/"
REPO = "https://github.com/Maple498/nai-wa-codex-pet"
REVISION = "8a7f6853f4e9e46bb83ab1304da1217e3f328060"
PIXEL_LICENSE = f"{REPO}/blob/{REVISION}/ASSET-LICENSE.md"


def pixel_replies():
    """只传递公开例句编号，不把用户自填的话写入分享链接或日志。"""
    from . import translate as L
    return {
        'laugh': L('Give me five minutes to laugh', '先让我笑五分钟', 'Dame cinco minutos para reírme',
                   'Me dá cinco minutos pra rir', 'Laisse-moi rire cinq minutes', 'ちょっと5分笑わせて', '잠깐만 5분만 웃을게'),
        'serious': L('Wait, you’re serious?', '啊？你认真的？', '¿En serio?', 'Peraí, é sério?',
                     'Attends, t’es sérieux ?', 'え、本気？', '잠깐, 진심이야?'),
        'go-on': L('Go on, I’m listening', '你接着说，我在听', 'Sigue, te escucho', 'Continua, tô ouvindo',
                   'Vas-y, je t’écoute', '続けて、聞いてるよ', '계속해, 듣고 있어'),
    }


@lru_cache(maxsize=1)
def gallery():
    """加载当前版本核实过的馆藏快照。"""
    return json.loads((Path(__file__).parent / "data/frog-gallery.json").read_text())


@lru_cache(maxsize=1)
def portraits():
    """读取可署名展示的馆藏照片清单。"""
    return json.loads((Path(__file__).parent / "data/portraits.json").read_text())


def cover_for(entry):
    """选择与当前角色有明确对应关系的封面。"""
    detail = entry.details or {}
    if detail.get('source_only'):
        return None
    if entry.slug == "milky-frog" and entry.status == "published":
        return gallery()["hero"]["src"]
    if entry.slug in portraits() and entry.status in {"basic","published"}:
        return portraits()[entry.slug]["src"]
    if entry.status in {"basic", "published"} and detail.get("catalog_hero"):
        return detail["catalog_hero"]["src"]
    if entry.status == "published":
        if media := detail.get("media_path") or detail.get("model_sheet"):
            return media
    from .social_edition import illustration
    if drawing := illustration(entry):
        return drawing['src']
    return None


def work_credit(work, lang):
    """返回馆编作品原始出处与许可范围。"""
    if work.slug == PIXEL_WORK and work.entry_slug == PIXEL_ENTRY:
        return dict(title="奶蛙 Codex Pet", credit="Maple498", url=REPO,
                    license_url=PIXEL_LICENSE)
    if work.entry_slug == "milky-frog":
        for row in gallery()["works"]:
            if row["slug"] == work.slug:
                credit = row["credit"]
                if isinstance(credit, dict):
                    credit = credit.get(lang) or credit["en"]
                return dict(title="Milk Frog Wiki", credit=credit, url=row["source_url"],
                            remix_url=row.get("external_remix_url"), license_url=row.get("permission_url"))
    example = catalogued_example(work)
    if example:
        return dict(title=example["source"], url=example["url"], credit=example.get("credit") or example["source"],
                    image_url=example.get("image_url"), license_url=example.get("license_url"))
    return {}


def _words(zh, en, es, pt, fr, ja, ko):
    """产生馆藏多语言正文。"""
    return dict(zip(("zh","en","es","pt","fr","ja","ko"), (zh,en,es,pt,fr,ja,ko)))


def seed_frog():
    """把经来源核验的编辑馆藏导入现有库，保留用户修订和下架状态。"""
    data = gallery()
    curator = User.query.filter_by(handle="museum-collections").first()
    if curator is None:
        curator = User(handle="museum-collections", role="archive", password_hash="!")
        db.session.add(curator)
        db.session.flush()
    elif curator.role != "archive":
        raise ValueError("Reserved archive handle already in use")
    frog = db.session.get(Entry, "milky-frog")
    if frog.status == "basic" and not frog.owner_id:
        frog.status = "published"
    pixel = db.session.get(Entry, PIXEL_ENTRY)
    if pixel is None:
        pixel = Entry(slug=PIXEL_ENTRY, kind="character", status="published",
            names=_words("像素奶蛙","Pixel Naiwa","Naiwa píxel","Naiwa pixel","Naiwa pixel","ピクセル奶蛙","픽셀 나이와"),
            summaries=_words("Maple498 将捧腹大笑的奶蛙重绘成像素桌宠。触碰时，它会抱住肚子笑起来。",
                "Maple498 drew Naiwa as a pixel desktop pet that holds its belly and laughs on hover.",
                "Maple498 dibujó a Naiwa como mascota de píxeles que se agarra la barriga al reír.",
                "Maple498 desenhou Naiwa como mascote pixelado que segura a barriga ao rir.",
                "Maple498 a dessiné Naiwa en compagnon pixelisé qui se tient le ventre en riant.",
                "Maple498 が奶蛙をピクセルのデスクトップペットに描き直した。触れるとお腹を抱えて笑う。",
                "Maple498가 나이와를 배를 잡고 웃는 픽셀 데스크톱 펫으로 다시 그렸다."),
            sources=[{"url": REPO, "title":"Maple498 · 奶蛙 Codex Pet"},{"url":PIXEL_LICENSE, "title":"CC BY 4.0 · ASSET-LICENSE"}],
            details={"media_path":PIXEL_ROOT+"poster.png", "license":"CC-BY-4.0","allow_remix":True,
                     "allow_ai":False,"allow_story":False,
                     "relations":[{"slug":"milky-frog","label":{"en":"Pixel adaptation of","zh":"像素重绘原型"},"source_urls":[REPO]}]})
        db.session.add(pixel)
    db.session.flush()
    if db.session.get(Work, PIXEL_WORK) is None:
        db.session.add(Work(slug=PIXEL_WORK, entry_slug=PIXEL_ENTRY, author_id=curator.id,
            title="奶蛙捧腹笑 · Belly Laugh", language="zh", media_path=PIXEL_ROOT+"belly-laugh.gif",
            body="Maple498 的五帧像素动画。原始 GIF 依 CC BY 4.0 收录。许可覆盖像素重绘与动画编排。", license="CC-BY-4.0", allow_remix=True, allow_ai=False, allow_story=False,kind="gif",status="published"))
    for row in data["works"]:
        if db.session.get(Work, row["slug"]) is not None:
            continue
        title = row["title"]
        db.session.add(Work(slug=row["slug"], entry_slug="milky-frog", author_id=curator.id,
            title=title["zh"] if isinstance(title, dict) else title, language="zh",
            media_path=row["src"], body=row["alt"]["zh"], license="Attributed reproduction", allow_remix=False,
            allow_ai=False, allow_story=False, kind="image",status="published"))
    for row in data.get("relations", []):
        slug = row["slug"]
        if db.session.get(Entry, slug) is None:
            names = row["title"]
            summaries = row["description"]
            db.session.add(Entry(slug=slug,kind="character",status="published" if row.get("src") else "basic",
                names=names if isinstance(names,dict) else {"zh":names},
                summaries=summaries if isinstance(summaries,dict) else {"zh":summaries},
                sources=[{"title":row.get("credit", "家族图鉴"),"url":row["source_url"]}], details={
                    "media_path":row.get("src"),
                    "relations":[{"slug":"milky-frog","source_urls":[row["source_url"]]}]}))
    db.session.commit()


def work_text(work, field, lang):
    """在七语馆藏中保留原始作品名及对应翻译。"""
    if work.entry_slug == "milky-frog":
        for row in gallery()["works"]:
            if row["slug"] == work.slug:
                words = row[field]
                return words.get(lang) or words["en"]
    if work.slug == PIXEL_WORK:
        if field == "title":
            return _words("捧腹大笑 · 像素奶蛙","Belly Laugh · Pixel Naiwa","Carcajada · Naiwa píxel","Gargalhada · Naiwa pixel","Fou rire · Naiwa pixel","大笑いするピクセル奶蛙","배꼽 웃음 · 픽셀 나이와")[lang]
        if lang != "zh":
            return "Maple498 · 奶蛙 Codex Pet · CC BY 4.0"
    example = catalogued_example(work)
    if example:
        values = example["title" if field == "title" else "text"]
        return values.get(lang) or values["en"]
    return work.title if field == "title" else work.body
