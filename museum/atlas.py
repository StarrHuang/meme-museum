"""公开探索、场景、角色关系与数据接口。只从已公开的馆藏投影，不读取待审正文。"""
from collections import defaultdict
import re
import unicodedata

from flask import Blueprint, abort, current_app, g, jsonify, request
from sqlalchemy import func, or_

from .models import Entry, User, Work, db
from . import play, meanings, translate as L
from .public import public_entries, public_works, page, display_name, local, public_summary
from .exhibitions import exhibition, depicts_real_people, EXHIBITS
from .frog import cover_for, gallery, work_text, work_credit
from .taxonomy import LABELS, TOPICS
from .editions import VisualEdition, visible as visual_editions
from .studio import _eligible_source

bp = Blueprint("atlas", __name__)
STYLE = {"milky-frog":"lemon","milk-egg":"lemon","capylulu":"terra","da-wan-ji":"aqua",
         "pleasant-goat":"grass","yoda":"moss","darth-vader":"noir","signal-moth":"mint",
         "q719748":"grass","q2281":"noir","q1750634":"terra","q429403":"aqua","q430178":"moss"}


def t(key):
    """读取当前语言短标签。"""
    return LABELS[key][g.lang]


def norm(text):
    """统一检索中的全半角、大小写及空白。"""
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def tag_matches(query):
    """跨语言关联同一情绪，命中多个场景的作品排在前面。"""
    hits = defaultdict(int)
    if query:
        for groups in TOPICS.values():
            for group in groups.values():
                terms = [norm(word) for word in [*group["tags"], *group["title"].values()]]
                if any((word in query if re.search('[^a-z0-9 ]', word) else
                        re.search(r'(?<![a-z])' + re.escape(word) + r'(?![a-z])', query)) for word in terms):
                    for slug in group["members"]:
                        hits[slug] += 1
    return hits


def record(entity, parent=None):
    """生成只含可展示字段的卡片。作品卡保留改编入口和父角色标识。"""
    work = isinstance(entity, Work)
    slug = entity.slug
    kind = "works" if work else "wiki"
    title = work_text(entity, "title", g.lang) if work else display_name(entity)
    src = entity.media_path if work else cover_for(entity)
    return dict(id=kind + "/" + slug, slug=slug, title=title, kind=kind,
                src=src or "", url=f"/memes/{g.lang}/{kind}/{slug}/",
                parent=entity.entry_slug if work else None,
                remix=bool(work and _eligible_source(entity, parent)), theme=STYLE.get(slug,"paper"))


def featured_works():
    """以不同角色的代表作品开场，保留无二创权限的历史实例。"""
    keys = ["milk-frog-side-eye","nai-wa-belly-laugh","yoda-speak","signal-moth-night-post",
            "vader-nooooo","milk-frog-starry-night","distracted-boyfriend-prog-pop","signal-moth-lost-frequency"]
    found = {w.slug: w for w in public_works().filter(Work.slug.in_(keys))}
    return [record(found[key]) for key in keys if key in found]


def find(query="", mode="all", offset=0, limit=60):
    """检索公开条目、别名和作品，静态映射只为可见项加权。"""
    query = norm(query)[:120]
    terms = tag_matches(query)
    base = public_entries()
    works = public_works()
    if query:
        from .collections import alias_matches
        from .covers import cover_aliases
        keys = set(terms) | set(alias_matches(query)) | set(cover_aliases(query))
        for slug in EXHIBITS:
            keys.update(m["slug"] for m in exhibition(slug)["memes"] if any(
                query in norm(text) for text in m["title"].values()))
        keys.update(m["slug"] for m in gallery()["works"] if any(
            query in norm(v) for v in m["title"].values()))
        base = base.filter(or_(Entry.slug.icontains(query, autoescape=True), Entry.slug.in_(keys),
                                *[Entry.names[c].as_string().icontains(query, autoescape=True)
                                  for c in ("en","zh","es","pt","fr","ja","ko")]))
        works = works.filter(or_(Work.title.icontains(query, autoescape=True), Work.slug.in_(keys),
                                 Work.entry_slug.in_(base.with_entities(Entry.slug)),
                                 Work.body.icontains(query, autoescape=True)))
    if mode == "templates":
        base = base.filter(Entry.kind == "template")
    if mode == "remix":
        works = works.filter(Work.allow_remix.is_(True))
    if mode == "gif":
        works = works.filter(Work.media_path.ilike("%.gif"))
    pool = []
    if mode in ("all", "wiki", "templates"):
        pool.extend(base.order_by(Entry.created_at.desc(),Entry.slug).limit(2000))
    if mode in ("all", "works","remix","gif"):
        pool.extend(works.order_by(Work.created_at.desc(),Work.slug).limit(2000))
    def score(obj):
        """匹配全名优先，同分优先有图，默认交错展示作品和角色。"""
        work = isinstance(obj, Work)
        title = work_text(obj,"title",g.lang) if work else display_name(obj)
        picture = obj.media_path if work else cover_for(obj)
        return (bool(query and norm(title)==query), terms.get(obj.slug,0), bool(query and query in norm(title)),
                bool(picture), bool(work and obj.allow_remix))
    pool.sort(key=score,reverse=True)
    if mode=="all" and not query:
        pool = sorted(pool, key=lambda x: not bool(x.media_path if isinstance(x, Work) else cover_for(x)))
        groups = [[x for x in pool if isinstance(x, typ)] for typ in (Work,Entry)]
        pool = [items[i] for i in range(max(map(len,groups))) for items in groups if i<len(items)]
    # 同页的作品共享一次角色查询，避免每张缩略图重复请求权限。
    selected = pool if mode == "remix" else pool[offset:offset+limit]
    needed = {obj.entry_slug for obj in selected if isinstance(obj, Work) and obj.allow_remix}
    parents = {obj.slug: obj for obj in public_entries().filter(Entry.slug.in_(needed))} if needed else {}
    if mode == "remix":
        pool = [x for x in pool if x.entry_slug in parents and _eligible_source(x, parents[x.entry_slug])]
    return [record(obj, parents.get(obj.entry_slug) if isinstance(obj, Work) else None)
            for obj in pool[offset:offset+limit]], len(pool)


def topic_cards(section, key):
    """保持策展顺序，并按当前公开状态剔除撤展项。"""
    members = TOPICS[section][key]["members"]
    q, column = (public_entries(), Entry.slug) if section == "collections" else (public_works(), Work.slug)
    rows = {obj.slug: obj for obj in q.filter(column.in_(members))}
    return [record(rows[x]) for x in members if x in rows]


def groups(section):
    """返回有内容的专题入口。"""
    return [dict(key=k,title=v['title'][g.lang],cards=items) for k,v in TOPICS[section].items()
            if (items:=topic_cards(section,k))]


def relation_rows(e):
    """馆编条目和社区引用共用同一个关系表示。"""
    d=e.details or {}
    rows=list(d.get("relations",d.get("related",[])) or [])
    if e.status=="published":
        if e.slug in EXHIBITS:
            rows+=exhibition(e.slug)["relations"]
        elif e.slug=="milky-frog":
            rows+=gallery()["relations"]
    for rel in rows:
        if isinstance(rel,str):
            rel={"slug":rel}
        if not isinstance(rel,dict):
            continue
        dest=rel.get("target") or rel.get("slug") or rel.get("entry_slug")
        if not isinstance(dest,str) or dest==e.slug:
            continue
        label=local(rel.get("title") or rel.get("label") or rel.get("relation"),g.lang) or t("related")
        sources=rel.get("source_urls") or [r["url"] for r in rel.get("sources",[]) if isinstance(r,dict) and r.get("url")]
        source=rel.get("url") or (sources[0] if sources else "")
        yield dest,label,source if str(source).startswith(("https://","http://")) else ""


def links(center):
    """双向查询正式关系，附原方向、真实来源和归属明确的作品，排除隐藏节点。"""
    pairs={}
    direct=list(relation_rows(center))
    ids=[f[0] for f in direct]
    rows=public_entries().filter(or_(Entry.slug.in_(ids), Entry.slug.in_([*EXHIBITS,"milky-frog"]),
              db.cast(Entry.details,db.Text).contains(center.slug,autoescape=True))).all()
    lookup={e.slug:e for e in rows}
    for slug,label,url in direct:
        if slug in lookup:
            pairs[slug]=dict(**record(lookup[slug]),label=label,source=url,incoming=False)
    for e in rows:
        for slug,label,url in relation_rows(e):
            if slug==center.slug and e.slug not in pairs:
                pairs[e.slug]=dict(**record(e),label=label,source=url,incoming=True)
    for w in public_works().filter(Work.entry_slug==center.slug).order_by(Work.slug).limit(24):
        pairs['w/'+w.slug]=dict(**record(w),label=t("works"),source=work_credit(w,g.lang).get("url"),incoming=False)
    return list(pairs.values())


def as_list(cards):
    """构造与屏幕实际顺序一致的公开链接列表。"""
    return {"mainEntity":{"@type":"ItemList","itemListElement":[{"@type":"ListItem","position":i+1,
            "name":card["title"],"url":current_app.config["PUBLIC_ORIGIN"]+card["url"]} for i,card in enumerate(cards)]}}


def grid_page(title, cards, **kwargs):
    """仅对有独立内容且无筛选参数的列表开放索引。"""
    first=next((item["src"] for item in cards if item["src"]),None)
    desc=" · ".join(row["title"] for row in cards[:5]) or title
    return page("atlas/grid.html",title,desc,index=bool(cards) and not request.args and not kwargs.get("personal"),
                cards=cards,structured=as_list(cards),social_image=first,**kwargs)


@bp.get("/<lang>/explore/")
@bp.get("/<lang>/templates/")
@bp.get("/<lang>/saved/")
def explore(lang):
    """支持场景、关键字、模板、个人收藏与本机以图搜索。"""
    personal=request.path.endswith("/saved/")
    q=request.args.get("q","").strip()[:120]
    mode="templates" if request.path.endswith("/templates/") else request.args.get("type","all")
    if mode not in ("all","templates","works","wiki","remix","gif"):
        abort(404)
    if request.path.endswith("/templates/") and not q:
        return template_shelf(lang, None)
    n=max(1,request.args.get("page",1,type=int))
    cards,total=find(q,mode,(n-1)*60,60 if not personal else 1000)
    title=t("saved" if personal else "templates" if mode=="templates" else "explore")
    return grid_page(title,cards,mode=mode,q=q,personal=personal,total=total,number=n,
                     sections=[] if personal else [(k,groups(k)) for k in ("emotions","situations")])


def meaning_cards():
    """释义只跟随公开且仍有来源的档案，不从搜索硬凑条目。"""
    entries = {e.slug: e for e in public_entries().filter(Entry.slug.in_(meanings.definitions()))}
    return [dict(**record(entries[k]), **note) for k in meanings.definitions()
            if k in entries and (note := meanings.guide(entries[k]))]


@bp.get("/<lang>/meme-meaning/")
def meaning_index(lang):
    """用具体例子区分可复用格式和每次分享的上下文。"""
    cards = meaning_cards()
    label = meanings.label()
    definition = meanings.definition()
    source = "https://dictionary.cambridge.org/dictionary/english/meme"
    data = as_list(cards)
    data.update(citation=[source], about={"@type": "DefinedTerm", "name": "meme", "description": definition})
    seo_title = L("Meme Meaning: What Is a Meme? Examples & Origins", "什么是梗？表情包的含义、出处与用法",
                  "Qué es un meme y cómo se usa", "O que é um meme? Origem e exemplos",
                  "Qu’est-ce qu’un mème ? Origines et exemples", "ミームとは？意味と使い方", "밈이란? 뜻과 사용 예시")
    return page("atlas/guide.html", label, definition, index=bool(cards) and not request.args, seo_title=seo_title,
                cards=cards, structured=data, definition_source=source,
                social_image=next((c["src"] for c in cards if c["src"]), None))


def playable():
    """任何时候仅返回满足工厂双重授权的公开作品。"""
    cards, _ = find(mode="remix", limit=2000)
    lookup = {card["slug"]: card for card in cards}
    return {slug: lookup[slug] for slug in (*play.PARENTS, *lookup) if slug in lookup}


@bp.get("/<lang>/templates/<section>/")
def template_shelf(lang, section):
    """把有授权的创作入口和只可查阅的资料分开呈现。"""
    topics = play.collections()
    if section and section not in topics:
        abort(404)
    allowed = playable()
    tabs = [(k, label) for k, (label, _, group) in topics.items()
            if any(slug in allowed for slug, _ in group)]
    if section:
        heading, desc, picks = topics[section]
        archive, total = [], 0
    else:
        heading = play.title()
        desc = L("Pick a meme template, change the caption and save a PNG or GIF. Look up the meaning and source of classic formats.",
                 "挑一张表情，换字后存成图片或 GIF。经典模板还可以查梗义、出处和例子。",
                 "Elige una plantilla, cambia el texto y guarda un PNG o GIF. Consulta el origen de los clásicos.",
                 "Escolha um modelo, mude o texto e salve em PNG ou GIF. Veja a origem dos clássicos.",
                 "Choisissez un modèle, changez le texte et enregistrez un PNG ou un GIF. Retrouvez aussi les origines des classiques.",
                 "画像を選んでセリフを入れ、PNGやGIFで保存。定番ミームの由来も調べられます。",
                 "문구를 바꾸고 PNG나 GIF로 저장하세요. 유명한 짤의 유래도 알아보세요.")
        picks = [(slug, None) for slug in allowed]
        archive, total = find(mode="templates", limit=2000)
    playable_cards = []
    for slug, keys in picks:
        if slug not in allowed:
            continue
        card = allowed[slug]
        replies = play.suggestions(slug, card["parent"])
        lines = [(key, replies[key]) for key in (keys or list(replies)[:2]) if key in replies]
        playable_cards.append(dict(card, lines=lines))
    if section and not playable_cards:
        abort(404)
    cards = playable_cards + archive
    schema = as_list(cards)
    if section:
        base = current_app.config['PUBLIC_ORIGIN'] + f"/memes/{lang}/templates/"
        schema['isPartOf'] = {"@type":"CollectionPage", "name":play.title(), "url":base}
    return page("atlas/templates.html", heading, desc, index=bool(cards) and not request.args,
                playable=playable_cards, archive=archive, tabs=tabs, section=section,
                structured=schema, library_title=play.title(),
                social_image=next((card['src'] for card in cards if card['src']), None))


@bp.get("/<lang>/collections/")
def collections(lang):
    """专题展厅以真实档案为封面。"""
    shows=groups("collections")
    return page("atlas/collections.html",t("collections")," · ".join(x["title"] for x in shows),
                shows=shows,index=bool(shows),social_image=shows[0]["cards"][0]["src"] if shows else None)


@bp.get("/<lang>/collections/<key>/",defaults={"section":"collections"})
@bp.get("/<lang>/emotions/<key>/",defaults={"section":"emotions"})
@bp.get("/<lang>/situations/<key>/",defaults={"section":"situations"})
def topic(lang,key,section):
    """独立且可分享的心情、场景或专题。"""
    spec=TOPICS[section].get(key)
    if not spec or not (cards:=topic_cards(section,key)):
        abort(404)
    return grid_page(spec['title'][lang],cards,section=section,sections=[(section,groups(section))])


@bp.get("/<lang>/creators/")
def creators(lang):
    """仅显示有公开作品的作者和馆编账号。"""
    counts=public_works().with_entities(Work.author_id,func.count(Work.slug).label("n")).group_by(Work.author_id).subquery()
    result=[]
    for u,n in db.session.query(User,counts.c.n).join(counts,User.id==counts.c.author_id).order_by(counts.c.n.desc(),User.handle).limit(72):
        objects=public_works().filter(Work.author_id==u.id,Work.media_path.isnot(None)).order_by(Work.created_at.desc()).limit(3)
        result.append(dict(handle=u.handle,count=n,items=[record(w) for w in objects]))
    return page("atlas/creators.html", t("creators")," · ".join(x["handle"] for x in result[:6]),authors=result,index=bool(result))


@bp.get("/<lang>/universe/")
@bp.get("/<lang>/universe/<slug>/")
def universe(lang,slug=None):
    """每个节点可以作为新的起点，保留无脚本环境下的来源和普通内链。"""
    roots=public_entries().order_by(Entry.slug).limit(240).all()
    e=public_entries().filter_by(slug=slug or "milky-frog").first()
    if not e and not slug and roots:
        e=roots[0]
    if not e:
        abort(404)
    cards=links(e)
    return page("atlas/universe.html",display_name(e)+" · "+t("universe"),public_summary(e,lang) or t("universe"),
                center=record(e),nodes=cards,roots=roots,index=bool(cards) and slug is None,
                social_image=cover_for(e),structured=as_list(cards))


@bp.get("/<lang>/developers/")
def developers(lang):
    """公开数据的稳定查询入口，不对第三方素材重新授权。"""
    return page("atlas/developers.html",t("developers"),"Meme Museum · JSON API · MCP")


@bp.get("/<lang>/api/v1/search")
def api_search(lang):
    """只开放公开条目和作品发现，限制请求规模。"""
    mode=request.args.get("type","all")
    if mode not in {"all","works","wiki","templates","gif","remix"}:
        abort(400)
    cards,total=find(request.args.get("q",""),mode,max(0,request.args.get("offset",0,type=int)),
                     min(60,max(1,request.args.get("limit",24,type=int))))
    return jsonify(results=cards,total=total,language=lang)


@bp.get("/<lang>/api/v1/records/<slug>")
def api_record(lang,slug):
    """公开可核实的角色身份、来源、关系和模板标记。"""
    e=public_entries().filter_by(slug=slug).first_or_404()
    return jsonify(**record(e),entity=e.kind,language=lang,names=e.names,summary=public_summary(e,lang),
                   references=[s["url"] for s in e.sources if s.get("url")],relations=links(e),
                   reference_only=depicts_real_people(e),license_scope="metadata only")


def public_tails():
    """站点地图仅纳入有真实馆藏的页面。"""
    tails=["explore/","collections/","creators/","universe/","developers/"]
    if meaning_cards():
        tails.append("meme-meaning/")
    available = playable()
    if public_entries().filter_by(kind="template").first() or available:
        tails.append("templates/")
    for section, (_, _, picks) in play.collections().items():
        if any(slug in available for slug, _ in picks):
            tails.append(f"templates/{section}/")
    for section in TOPICS:
        tails.extend(section+"/"+g["key"]+"/" for g in groups(section))
    tails.extend(f"wiki/{key}/versions/" for key, in public_entries().join(VisualEdition,VisualEdition.entry_slug==Entry.slug).filter(VisualEdition.state=="visible").with_entities(Entry.slug).group_by(Entry.slug).having(func.count()>1))
    from .dimension import SIGNAL_MOTH_SHEET
    from .radar import RadarRankingSnapshot, equivalent_week
    moth=public_entries().filter_by(slug="signal-moth",status="published").first()
    if moth and (moth.details or {}).get("model_sheet")==SIGNAL_MOTH_SHEET:
        tails.append("wiki/signal-moth/model/")
    for snap in RadarRankingSnapshot.query.all():
        if snap.result.get("indexable") and not equivalent_week(snap.board, snap.result):
            tails.append(f"rankings/{snap.board}/{snap.week_start.isoformat()}/")
    return tails


def install(app):
    """为全站设置统一发现入口。"""
    app.jinja_env.globals.update(t=t,meaning_label=meanings.label,public_summary=public_summary,visual_editions=visual_editions,theme_for=lambda slug:STYLE.get(slug,"paper"))


@bp.get("/<lang>/wiki/<slug>/memes/")
def entry_memes(lang,slug):
    """只为存在公开作品的角色建立独立作品索引。"""
    obj=public_entries().filter_by(slug=slug).first_or_404()
    cards=[record(w) for w in public_works().filter(Work.entry_slug==slug).order_by(Work.slug).limit(200)]
    if not cards:
        abort(404)
    return grid_page(display_name(obj)+" · "+t("works"),cards,entry=obj)


@bp.get("/<lang>/wiki/<slug>/design/")
def design(lang,slug):
    """独立设计资料页只呈现可追溯的已发布视觉依据。"""
    e=public_entries().filter_by(slug=slug,status="published").first_or_404()
    if slug=="milky-frog":
        notes=[gallery()["turnaround"],gallery()["hero"]]
    elif slug in EXHIBITS:
        notes=exhibition(slug)["design"]
    else:
        abort(404)
    sources=list(dict.fromkeys(s.get("url") or s.get("source_url") for s in notes))
    intro=public_summary(e,lang)
    return page("atlas/design.html",display_name(e)+" · "+t("design"),intro or display_name(e),
                entry=e,notes=notes,intro=intro,social_image=cover_for(e),structured={"citation":sources})


@bp.get("/<lang>/wiki/<slug>/versions/")
def versions(lang,slug):
    """以图示区分发行方的不同造型。单个版本不生成重复索引。"""
    e=public_entries().filter_by(slug=slug).first_or_404()
    rows=visual_editions(e)
    if len(rows)<2:
        abort(404)
    return page("atlas/compare.html",display_name(e)+" · "+t("versions"),
                " · ".join(local(v.title,lang) for v in rows),subject=e,editions=rows,social_image=cover_for(e),
                structured={"citation":sorted({v.evidence["url"] for v in rows}),
                            "image":[v.evidence["src"] for v in rows]})
