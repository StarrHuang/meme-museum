"""公开馆藏、榜单、多语言导航与搜索引擎入口。"""
from datetime import date, datetime, timedelta, timezone
from xml.etree import ElementTree as ET
from flask import Blueprint, abort, current_app, g, redirect, render_template, request, Response
from sqlalchemy import func, or_, case
from . import LOCALES, translate as L, meanings, play
from .covers import cover_aliases, examples
from .collections import FEATURED, alias_matches, youtube_cover_id
from .exhibitions import EXHIBITS, exhibition, citations, depicts_real_people
from .frog import PIXEL_ENTRY, PIXEL_WORK, cover_for, gallery, portraits, work_credit, work_text, pixel_replies
from .studio import _eligible_source
from .models import Entry, Work, User, db
from . import social_pages, chart_issues, press
from .social_edition import catalogue as post_catalogue
from .creator_intake import approved_image, catalogue as creator_catalogue, record_for, appearances, appearances_for
from .regions import RegionDay, REGIONS
from .trends import Trend, WeeklyBaseline, weekly_rankings, available_weeks

bp=Blueprint("public",__name__)
PUBLIC=("basic","published")

def local(value,lang):
    """优先读取当前语言，保留原始语言的文本。"""
    if isinstance(value,dict):
        return value.get(lang) or value.get("en") or next((v for v in value.values() if isinstance(v,str)),"")
    return value or ""

def display_name(entry):
    """提供不随展示语言改变的档案链接文字。"""
    name=local(entry.names,g.lang)
    if g.lang=="zh":
        return {("q719748","鬼靈精"):"格林奇",("q429403","水野亞美"):"水野亚美",
                ("q2281","索倫"):"索伦",("milky-frog","奶蛙 / Milky Frog"):"奶蛙"}.get((entry.slug,name),name)
    return name

def public_summary(entry, lang):
    """去掉旧基础档案中已过时的无图说明。保留原始修订和所有事实。"""
    value=local(entry.summaries,lang)
    if entry.slug in ("milk-dragon","shrek","spongebob-squarepants") and (entry.details or {}).get("catalog_hero",{}).get("origin")=="publisher":
        suffixes=("本档案只使用事实文字，不包含节目素材。",
                  " This record uses factual text only and does not include show assets.",
                  " Esta ficha solo contiene texto factual, sin material de la serie.",
                  " Esta ficha contém apenas texto factual, sem materiais do programa.",
                  " Cette fiche contient uniquement des faits, sans éléments de la série.",
                  "この記録は事実情報のみで、番組素材を含みません。",
                  " 이 기록은 사실 정보만 담고 프로그램 자료는 포함하지 않습니다.",
                  "本档案不收录角色美术素材。","本档案只作事实介绍，不复制电影美术素材。",
                  " This record describes the character without reproducing film artwork.",
                  " No se copia arte del personaje."," Esta ficha no reproduce arte de la película.",
                  " Esta ficha não copia arte do personagem."," Esta ficha não reproduz arte do filme.",
                  " Aucune illustration n'est reproduite ici."," Cette fiche ne reproduit pas d'illustration du film.",
                  "この記録にはキャラクター画像を複製していません。","この記録では映画の美術素材を複製しません。",
                  " 이 기록에는 캐릭터 이미지가 복제되어 있지 않습니다."," 이 기록은 영화 이미지를 복제하지 않습니다.")
        for line in suffixes:
            value=value.removesuffix(line)
        value=value.replace("; this record contains no copied character art.",".")
    return value


def public_entries():
    """仅查询已允许公开的基础或完整档案。"""
    return Entry.query.filter(Entry.status.in_(PUBLIC))

def public_works():
    """作品和所属档案必须同时可见。"""
    return Work.query.join(Entry,Work.entry_slug==Entry.slug).filter(Work.status=="published",Entry.status.in_(PUBLIC))

def absolute_image(src):
    """为分享卡和结构化数据生成同一份受支持的绝对图片地址。"""
    if src and src.startswith("https://"):
        if approved_image(src):
            return src
        from .editions import catalogue
        from .intake import IMAGE
        if IMAGE.fullmatch(src) and '..' not in src and any(
                (entry.details or {}).get('intake_id') and (entry.details.get('catalog_hero') or {}).get('src')==src
                for entry in public_entries().filter(Entry.owner_id.is_(None),Entry.details['intake_id'].as_string().isnot(None))):
            return src
        from .scout import catalogue as acquisitions
        from .visual_proof import portraits as upgraded
        if src in {obj["src"] for obj in (*catalogue(), *acquisitions(), *upgraded())}:
            return src
        if src.startswith("https://i.imgflip.com/") and any(
                (e.details or {}).get("scout_id") and (e.details.get("catalog_hero") or {}).get("src") == src
                for e in public_entries().filter(Entry.slug.like("imgflip-%"), Entry.owner_id.is_(None))):
            return src
        from .cover_queue import WIKI_CDNS, _publisher_pairs
        from .reference_leads import _safe_url
        from urllib.parse import urlsplit
        if _safe_url(src) and urlsplit(src).hostname in WIKI_CDNS | {cdn for _, cdn in _publisher_pairs()}:
            return src
    if youtube_cover_id(src):
        return src
    if src and src.startswith("/memes/"):
        return current_app.config["PUBLIC_ORIGIN"] + src
    return None


def page(template,title,description,typ="CollectionPage",index=True,**values):
    """生成对人和爬虫一致的页面元数据及结构化内容。"""
    lang=g.lang
    origin=current_app.config["PUBLIC_ORIGIN"]
    path=values.pop("canonical_path",None) or request.path
    canonical=origin+path
    alternates={code:origin+path.replace(f"/memes/{lang}/",f"/memes/{code}/",1) for code in LOCALES}
    extra=values.pop("structured",{})
    values.setdefault("seo_title", title)
    values.setdefault("seo_summary", description)
    structured={"@context":"https://schema.org","@type":typ,"@id":canonical,"url":canonical,"name":title,"description":description,"inLanguage":lang,**extra}
    if request.endpoint in {"public.entry","public.work"}:
        section="wiki" if request.endpoint=="public.entry" else "works"
        section_name="Wiki" if section=="wiki" else L("Collection","馆藏","Colección","Coleção","Collection","コレクション","컬렉션")
        trail=[("Meme Museum",f"{origin}/memes/{lang}/"),(section_name,f"{origin}/memes/{lang}/{section}/"),(title,canonical)]
        structured["breadcrumb"]={"@type":"BreadcrumbList","itemListElement":[{"@type":"ListItem","position":pos,"name":name,"item":href} for pos,(name,href) in enumerate(trail,1)]}
    image=values.get("social_image") or ""
    if image.startswith("/memes/static/exhibits/") and image.endswith(".svg"):
        image=image[:-4]+".png"
    values["social_image"]=absolute_image(image)
    def feature_frog():
        """只有公开展馆才提供首页入口。"""
        frog = public_entries().filter_by(slug="milky-frog",status="published").first()
        return cover_for(frog) if frog else None
    values.setdefault("cover_for",cover_for)
    return render_template(template,feature_frog=feature_frog,
                           can_remix=_eligible_source,work_title=lambda w: work_text(w,"title",lang),title=title,description=description,canonical=canonical,alternates=alternates,indexable=index,schema=structured,local=local,display_name=display_name,**values)

@bp.get("/")
def entrance():
    """永久指向默认语言入口，独立语言版本各有网址。"""
    return redirect("/memes/en/",301)

def chart(lang,edition="all",week=None):
    """公开可复查的周榜与历史。"""
    if edition not in (*LOCALES,"all"):
        abort(404)
    if week:
        try:
            if date.fromisoformat(week).weekday()!=0:
                abort(404)
        except ValueError:
            abort(404)
    result=weekly_rankings(region="global",locale=edition,week_start=week)
    rows=result["rankings"]
    if week and not rows:
        abort(404)
    entries={e.slug:e for e in public_entries().all()}
    rows=[r for r in rows if r["slug"] in entries]
    weeks=[item["week_start"] for item in available_weeks("global",edition)]
    edition_query=db.session.query(Trend.locale).distinct()
    if week:
        edition_query=edition_query.filter(Trend.week_start==date.fromisoformat(week))
    editions={code for code, in edition_query}
    title=L("Culture charts","文化趋势榜","Tendencias culturales","Tendências culturais","Tendances culturelles","カルチャーランキング","문화 트렌드 차트")
    desc=L("Follow fictional characters and meme templates through weekly public signals.","从每周公开数据追踪虚拟角色和表情模板。","Sigue personajes y plantillas con datos públicos semanales.","Acompanhe personagens e memes com sinais públicos semanais.","Suivez les personnages et les mèmes à partir de données publiques hebdomadaires.","公開データで架空のキャラクターとミームの週間動向を追跡。","공개 데이터로 캐릭터와 밈의 주간 동향을 확인하세요.")
    if week or edition!="all":
        title+=" · "+(LOCALES.get(edition) or L("All editions","全部语言版","Todas","Todas","Toutes","全言語版","모든 언어판"))+(" · "+week if week else "")
    frog = entries.get("milky-frog")
    image = cover_for(entries[rows[0]["slug"]]) if rows else None
    if not image and frog:
        image = cover_for(frog)
    highlights = []
    if not week and edition == "all":
        newcomers = [item for item in entries.values() if (item.details or {}).get("discovery")
                     and (item.details or {}).get("catalog_hero") and item.slug not in FEATURED]
        highlights = sorted(newcomers, key=lambda e: (e.created_at, e.slug), reverse=True)[:12]
        highlights += [entries[key] for key in FEATURED
                      if key in entries and (entries[key].details or {}).get("catalog_hero")]
    from .atlas import featured_works, groups
    front=not week and edition=="all"
    from .signals import live_entry_cards
    from .social import current
    from .english import current as english_chart
    english=english_chart(entries.values()) if front else None
    social=current(entries.values()) if front else None
    live = live_entry_cards(limit=5) if front else None
    if live and live.get("window_end"):
        live["through"] = (date.fromisoformat(live["window_end"][:10])-timedelta(days=1)).isoformat()
    animation = _animation_groups(entries.values()) if front else []
    posts = social_pages.edition_for(entries.values()) if front else None
    structured = {"mainEntity":{"@type":"ItemList","name":"Wikimedia · "+str(result.get("week_start") or title),
        "itemListElement":[{"@type":"ListItem","position":n,"url":current_app.config["PUBLIC_ORIGIN"]+f"/memes/{lang}/wiki/{r['slug']}/","name":display_name(entries[r["slug"]])} for n,r in enumerate(rows,1)]}}
    if front:
        title=L("Trending memes and fictional characters","热门表情包与虚拟角色榜","Memes y personajes en tendencia",
                "Memes e personagens em alta","Mèmes et personnages populaires","人気ミームとキャラクターランキング","인기 밈과 캐릭터 순위")
        if posts:
            image = cover_for(posts['featured'][0]['items_shown'][0])
        parts = social_pages.home_lists(posts, entries, display_name, social, english, live, animation)
        if parts:
            structured["hasPart"] = parts
    return page("chart.html",title,desc,front=front,issue_links=press.links(chart_issues.visible(entries)) if front else [],english=english,live=live,social=social,posts=posts,animation=animation,
                scenes=groups("situations") if front else [],featured=featured_works() if front else [],highlights=highlights,
                index=bool(rows or posts) or edition=="all",editions=editions,rows=rows,result=result,entries=entries,
                weeks=weeks,edition=edition,week=week,countries=REGIONS,social_image=image,structured=structured)

@bp.get("/<lang>/")
def home(lang):
    """展示最新可核验的跨语言文化数据。"""
    return chart(lang)


def public_issues():
    """查验所有被引用档案，未公开的角色不会出现在导出和索引中。"""
    needed = {hit[0] for item in chart_issues.catalogue().values() for hit in item["hits"]}
    slugs = {r[0] for r in public_entries().with_entities(Entry.slug).filter(Entry.slug.in_(needed))}
    return chart_issues.visible(slugs)


@bp.get("/<lang>/rankings/daily/")
@bp.get("/<lang>/rankings/daily/<day>/")
def day_view(lang, day=None):
    """逐日短地址定位到含该日的公开周刊，保留期末版本号。"""
    for (kind, end), issue in public_issues().items():
        if kind != "weekly":
            continue
        target = day or end
        try:
            stamp = date.fromisoformat(target)
        except ValueError:
            abort(404)
        if stamp.isoformat() == target and issue["start"] <= target <= end:
            return redirect(f"/memes/{lang}/{press.period_path(issue)}/#day-{target}", 302)
    abort(404)


@bp.get("/<lang>/rankings/weekly/", defaults={"kind": "weekly", "end": None})
@bp.get("/<lang>/rankings/monthly/", defaults={"kind": "monthly", "end": None})
@bp.get("/<lang>/rankings/weekly/<end>/", defaults={"kind": "weekly"})
@bp.get("/<lang>/rankings/monthly/<end>/", defaults={"kind": "monthly"})
@bp.get("/<lang>/rankings/weekly/<end>/<asset>", defaults={"kind": "weekly"})
@bp.get("/<lang>/rankings/monthly/<end>/<asset>", defaults={"kind": "monthly"})
def issue_page(lang, kind, end, asset=None):
    """当期短链、带日期的引用页及同一版本的明细文件。"""
    issues = public_issues()
    if not end:
        latest = next((v for (k, _), v in issues.items() if k == kind), None)
        if latest:
            return redirect(f"/memes/{lang}/{press.period_path(latest)}/", 302)
        abort(404)
    issue = issues.get((kind, end))
    if not issue or asset not in (None, "sources.csv", "data.csv", "card.png"):
        abort(404)
    rows = chart_issues.score(issue)
    entries = {e.slug: e for e in public_entries().filter(Entry.slug.in_([r["slug"] for r in rows]))}
    if len(entries) != len(rows):
        abort(404)
    names = {k: display_name(e) for k, e in entries.items()}
    packet = press.issue_packet(issue, rows, names)
    if asset in ("sources.csv", "data.csv"):
        stream = chart_issues.csv_text(issue, names, packet["url"], manifest=asset == "sources.csv")
        return Response(stream, mimetype="text/csv", headers={
            "Content-Disposition": f'attachment; filename="meme-charts-{kind}-{end}-{asset}"',
            "X-Robots-Tag": "noindex"})
    graphic = press.graphic_path(packet)
    if asset == "card.png":
        if not graphic.is_file():
            abort(404)
        return Response(graphic.read_bytes(), mimetype="image/png", headers={"Cache-Control": "public, max-age=900"})
    thumb = request.path + "card.png" if graphic.is_file() else None
    title = f"{packet['title']} · {packet['dates']}"
    values = [f"#{r['rank']} {r['name']} ({r['count']})" for r in packet["rows"]]
    desc = f"{packet['scope']} · {packet['sample']} · {packet['metric']} — " + ", ".join(values)
    ordered = [{"@type": "ListItem", "position": r["rank"], "name": names[r["slug"]],
                "url": press.permalink("wiki/" + r["slug"])} for r in rows]
    schema = {"temporalCoverage": issue["start"] + "/" + end,
              "publisher": {"@type": "Organization", "name": "Meme Museum", "url": current_app.config["PUBLIC_ORIGIN"] + f"/memes/{lang}/"},
              "mainEntity": {"@type": "ItemList", "name": title, "numberOfItems": len(rows),
                             "itemListElement": ordered},
              "hasPart": [{"@type": "Dataset", "name": title, "description": desc, "url": packet["url"],
                           "temporalCoverage": issue["start"] + "/" + end, "variableMeasured": packet["metric"],
                           "distribution": [{"@type": "DataDownload", "encodingFormat": "text/csv",
                                             "contentUrl": packet["url"] + file} for file in ("data.csv", "sources.csv")]}]}
    if thumb:
        schema["image"] = absolute_image(thumb)
    history = [{"url": f"/memes/{lang}/{press.period_path(v)}/",
                "label": press.section(v), "end": v["end"]} for v in issues.values()]
    heading = L("Trending Memes", "热门表情包与角色", "Memes en tendencia", "Memes em alta",
                "Mèmes populaires", "人気ミーム", "인기 밈")
    dated_title = f"{heading} · {press.section(issue)} · {packet['dates']}"
    return page("issue.html", title, desc, seo_title=dated_title if kind == "weekly" else title,
                structured=schema, social_image=thumb, share_packet=packet,
                issue=issue, history=history, coverage=chart_issues.coverage(issue),
                days=play.day_rows(issue, rows),
                rows=rows, names=names, entries=entries, board_labels=chart_issues.BOARDS,
                platforms={**chart_issues.PLATFORMS, **({"douyin": "抖音", "xiaohongshu": "小红书", "weibo": "微博",
                            "kuaishou": "快手", "zhihu": "知乎", "bilibili": "B站"} if lang == "zh" else {})},
                issue_links=press.links(issues), current_posts_url=social_pages.url(end)
                if kind == "weekly" and end in social_pages.public_periods(public_entries()) else None)


@bp.get("/<lang>/rankings/social/")
@bp.get("/<lang>/rankings/social/<period>/")
def social_posts(lang, period=None):
    """固定日期页可直接引用，短地址指向有真实可见记录的最近一期。"""
    entries = public_entries().all()
    posts = social_pages.edition_for(entries, period)
    if not posts:
        abort(404)
    if not period:
        return redirect(posts['url'], 302)
    dates = posts['start']+' – '+period
    desc = L("Explore posts by likes in each platform sample, with source art and credits.",
             "按各平台样本内的累计赞数查看角色和表情包，追到原帖、作者与主图出处。",
             "Consulta publicaciones por Me gusta en cada muestra, con ilustraciones y créditos.",
             "Veja posts por curtidas em cada amostra com arte e créditos.",
             "Retrouvez les publications par mentions J’aime dans chaque échantillon, avec images et crédits.",
             "各サービスの標本内でのいいね数と、投稿・原画・作者を確認できます。",
             "플랫폼 표본별 좋아요 순위와 함께 원글과 그림 출처를 확인하세요.")
    headline = social_pages.title()
    schema = dict(mainEntity=social_pages.lists(posts, display_name),
                  dateModified=posts['collected'], temporalCoverage=posts['start']+'/'+period)
    return page('post_chart.html',headline+' · '+dates,dates+' · TikTok, X, Instagram, Threads. '+desc,
                issue_links=press.links(chart_issues.visible({e.slug for e in entries})),
                headline=headline,posts=posts,animation=_animation_groups(entries), structured=schema,
                social_image=cover_for(posts['featured'][0]['items_shown'][0]))

@bp.get("/<lang>/charts/<edition>/")
@bp.get("/<lang>/charts/<edition>/<week>/")
def history(lang,edition,week=None):
    """历史周与语言版具有独立可分享地址。"""
    if edition=="all" and not week:
        return redirect(f"/memes/{lang}/",301)
    return chart(lang,edition,week)

def _animation_groups(entries):
    """同周同平台先按原帖合并，再按原帖的样本排名排序。单独展示往期和关系发现。"""
    works = {}
    for obj in entries:
        primary = record_for(obj)
        for row in ([primary] if primary else []) + appearances_for(obj):
            ev = row['event']
            group = works.setdefault(ev['post'], dict(event=ev, work=row['card']['work'],
                                                       characters=[], anchors={}, frames={}))
            group['characters'].append(obj)
            group['anchors'][obj.slug] = row.get('anchor', obj.slug)
            if 'frame' in row['card']:
                group['frames'][obj.slug] = row['card']['frame']
    weeks = {}
    order = {key: i for i, key in enumerate(dict.fromkeys([*creator_catalogue(), *appearances()]))}
    for item in works.values():
        event = item['event']
        group = weeks.setdefault(event['end'], dict(start=event['start'], end=event['end'],
                                                      platforms={}, additional=[], native=[]))
        item['characters'].sort(key=lambda e: order[e.slug])
        if event['scope'] == 'week':
            group['platforms'].setdefault(event['platform'], []).append(item)
        elif event['scope'] == 'native':
            group['native'].append(item)
        else:
            group['additional'].append(item)
    for group in weeks.values():
        for rows in group['platforms'].values():
            rows.sort(key=lambda v: (v['event']['rank'], v['event']['post']))
        group['platforms'] = dict(sorted(group['platforms'].items(), key=lambda p: (-len(p[1]), p[0])))
        group['native'].sort(key=lambda v: (v['event']['platform'], v['event']['rank']))
        group['additional'].sort(key=lambda v: (v['event']['scope'], v['work']))
    return [weeks[key] for key in sorted(weeks, reverse=True)]


@bp.get("/<lang>/rankings/animation/")
def animation_chart(lang):
    """只列能直接追溯角色和图源的作品，保留所有原始位置及分母。"""
    items = public_entries().filter(Entry.slug.in_(creator_catalogue().keys() | appearances().keys())).all()
    groups = _animation_groups(items)
    if not groups:
        abort(404)
    title = L('Original animation charts and character credits','原创动画榜与角色出处','Animación original y créditos de personajes',
              'Animação original e créditos de personagens','Animation originale et crédits des personnages',
              'オリジナルアニメの投稿とキャラクターの出典','오리지널 애니메이션 순위와 캐릭터 출처')
    desc = L('Posts from the week rank by total likes at collection within each platform sample. Only verified characters are shown. Newgrounds uses its own weekly chart.',
             '各平台当周发布的原帖按采集时的累计赞数排名。只展示已核实角色的作品，保留原帖在样本中的名次。Newgrounds 沿用平台周选。',
             'Las publicaciones de la semana se ordenan por los «Me gusta» acumulados al recoger cada muestra. Solo se muestran personajes verificados. Newgrounds usa su propia lista semanal.',
             'Os posts da semana são ordenados pelas curtidas acumuladas até a coleta em cada plataforma. Só aparecem personagens verificados. O Newgrounds usa sua própria lista semanal.',
             'Les publications de la semaine gardent leur rang par cumul de J’aime au relevé, par plateforme. Seuls les personnages vérifiés sont présentés. Newgrounds suit son propre classement.',
             '週内の投稿を収集時点の累計いいね数でサービスごとに集計。キャラクターを確認できた作品だけ元の順位で掲載します。Newgrounds は公式の週間順位です。',
             '해당 주 게시물을 플랫폼별 수집 시점의 누적 좋아요 수로 집계합니다. 캐릭터가 확인된 작품만 표본 내 순위로 표시합니다. Newgrounds는 자체 주간 순위를 따릅니다.')
    origin = current_app.config['PUBLIC_ORIGIN']
    listings = []
    for group in groups:
        for platform, rows in group['platforms'].items():
            listings.append({'@type':'ItemList','name':platform+' · '+group['start']+' – '+group['end'],
                             'itemListElement':[{'@type':'ListItem','position':row['event']['rank'],
                               'item':{'@type':'CreativeWork','url':row['event']['post'],'name':row['work'],
                                 'mentions':[{'@type':'Thing','name':display_name(e),
                                     'url':origin+f'/memes/{lang}/wiki/{e.slug}/'} for e in row['characters']]}}
                                 for row in rows]})
        for row in group['native']:
            event = row['event']
            listings.append({'@type':'ItemList','name':event['platform']+' · '+event['board'],
                             'url':event['board_url'],'itemListElement':[{'@type':'ListItem',
                             'position':event['rank'],'name':row['work'],'url':event['post']}]})
    first = groups[0]
    rows = next(iter(first['platforms'].values()), None) or first['native'] or first['additional']
    social_weeks = social_pages.public_periods(public_entries())
    return page('animation.html',title,desc,animation=groups,structured={'mainEntity':listings},
                current_posts_url=social_pages.url(social_weeks[0]) if social_weeks else '',
                social_image=cover_for(rows[0]['characters'][0]))


@bp.get("/<lang>/charts/creations/")
def creative_chart(lang):
    """过去七天按不同作者数和公开作品数计算馆内热度。"""
    since=datetime.now(timezone.utc)-timedelta(days=7)
    counts=public_works().join(User,Work.author_id==User.id).filter(Work.created_at>=since,User.role!="archive").with_entities(Work.entry_slug,func.count(func.distinct(Work.author_id)),func.count(Work.slug)).group_by(Work.entry_slug).order_by(func.count(func.distinct(Work.author_id)).desc(),func.count(Work.slug).desc(),Work.entry_slug).all()
    title=L("Creation charts","创作热度榜","Creación popular","Criações em alta","Palmarès des créations","創作ランキング","창작 차트")
    desc=L("Last seven days, ordered by distinct contributing creators, then published works.","近七日按参与创作者人数排序，人数相同时按公开作品数排序。","Últimos siete días, por autores distintos y luego por obras.","Últimos sete dias, por autores distintos e depois obras.","Sept derniers jours, par nombre de créateurs puis d’œuvres.","過去7日間の作者数、次に作品数で集計。","최근 7일간 창작자 수와 공개 작품 수 순입니다.")
    return page("listing.html",title,desc,items=[(db.session.get(Entry,s),f"{a} × {w}") for s,a,w in counts],mode="heat")

@bp.get("/<lang>/wiki/")
@bp.get("/<lang>/works/")
@bp.get("/<lang>/wiki/page/<int:number>/")
@bp.get("/<lang>/works/page/<int:number>/")
def directory(lang,number=1):
    """支持多语言姓名和原文搜索，使用静态内链发现内容。"""
    is_wiki="/wiki/" in request.path
    if number<1:
        abort(404)
    directory_url=f"/memes/{lang}/"+("wiki/" if is_wiki else "works/")
    if number==1 and "/page/" in request.path:
        return redirect(directory_url,301)
    q=request.args.get("q","").strip().casefold()[:120]
    if is_wiki:
        query=public_entries().order_by(case((Entry.status=="published",0),else_=1),case((Entry.slug=="milky-frog",0),else_=1),Entry.slug)
        if q:
            columns=[Entry.slug]+[field[code].as_string() for field in (Entry.names,Entry.summaries) for code in LOCALES]
            query=query.filter(or_(Entry.slug.in_([*alias_matches(q), *cover_aliases(q)]), *(column.icontains(q,autoescape=True) for column in columns)))
        title=L("Meme Wiki","角色与模板图鉴","Índice de personajes","Índice de personagens","Index des personnages","キャラクター名鑑","캐릭터 도감")
        desc=L("Find meme characters and templates in seven languages. Trace their origins, meanings, creators and related memes.","用七种语言查找表情包、角色和模板，追溯原作、用法和衍生关系。","Busca personajes y plantillas por sus nombres en siete idiomas.","Pesquise personagens e modelos por seus nomes em sete idiomas.","Retrouvez personnages et modèles par leurs noms dans sept langues.","7言語の名前からキャラクターやテンプレートを探せます。","일곱 언어의 이름으로 캐릭터와 밈 템플릿을 찾아보세요.")
    else:
        query=public_works().order_by(Work.created_at.desc(),Work.slug)
        if q:
            columns=[Work.title,Work.body,Work.entry_slug]+[Entry.names[code].as_string() for code in LOCALES]
            query=query.filter(or_(*(column.icontains(q,autoescape=True) for column in columns)))
        title=L("Meme collection","Meme 作品库","Colección de memes","Coleção de memes","Collection de mèmes","ミームコレクション","밈 컬렉션")
        desc=L("Find original images, animations and stories. Follow each work back to its creator.","发现图片、动图与故事，从每件作品追溯到创作者。","Descubre imágenes, animaciones e historias y sus autores.","Descubra imagens, animações e histórias e seus autores.","Découvrez images, animations, récits et leurs auteurs.","画像、アニメ、物語を作者とともに発見。","이미지와 애니메이션, 이야기와 작가를 찾아보세요.")
    batch=query.paginate(page=number,per_page=30,error_out=False)
    if number>1 and not batch.items:
        abort(404)
    if number>1:
        title+=f" · {number}"
    return page("listing.html",title,desc,index=not bool(q),items=[(obj,None) for obj in batch.items],batch=batch,directory_url=directory_url,mode="wiki" if is_wiki else "works",q=request.args.get("q",""))

def _interest(entry, observations):
    """逐日汇总同一周、同一组已核对的语言页面。独立补样不产生榜单名次。"""
    if not entry.details.get("discovery"):
        return None
    if observations:
        rows = [r for r in observations if r.week_start == observations[0].week_start]
    else:
        rows = WeeklyBaseline.query.filter_by(slug=entry.slug).order_by(WeeklyBaseline.week_start.desc()).all()
        rows = [r for r in rows if r.week_start == rows[0].week_start]
    if not rows:
        return None
    start = rows[0].week_start
    days = [start + timedelta(days=i) for i in range(7)]
    dates = [day.strftime("%Y%m%d") for day in days]
    if any([d["date"] for d in (r.daily_views or [])] != dates or
           sum(d["views"] for d in r.daily_views) != r.views for r in rows):
        return None
    values = [sum(r.daily_views[i]["views"] for r in rows) for i in range(7)]
    return dict(start=start, end=days[-1], total=sum(values), peak=max(values) or 1,
                days=list(zip(days, values)), editions=sorted(rows, key=lambda r: -r.views))


@bp.get("/<lang>/wiki/<slug>/")
def entry(lang,slug):
    """展示来源、版本与可追溯的作品关联。"""
    e=public_entries().filter_by(slug=slug).first_or_404()
    works=public_works().filter(Work.entry_slug==slug).all()
    detail=e.details or {}
    from .social_edition import illustration
    drawing = illustration(e)
    if drawing:
        detail = dict(detail, catalog_hero=drawing)
    related=[]
    for rel in detail.get("relations",detail.get("related",[])):
        key=(rel.get("slug") or rel.get("target") or rel.get("entry_slug")) if isinstance(rel,dict) else rel
        other=public_entries().filter_by(slug=key).first() if isinstance(key,str) else None
        if other:
            related.append((other,local(rel.get("label",rel.get("relation","")),lang) if isinstance(rel,dict) else "",rel.get("source_urls",[]) or [s["url"] for s in rel.get("sources",[]) if s.get("url")] if isinstance(rel,dict) else []))
    observations=Trend.query.filter_by(slug=slug).order_by(Trend.week_start.desc(),Trend.locale).limit(50).all()
    owner=db.session.get(User,e.owner_id) if e.owner_id else None
    template="entry.html"
    exhibit={"portrait": portraits().get(slug)}
    exhibit["animation_record"] = record_for(e)
    if slug=="milky-frog" and e.status=="published":
        template="frog.html"
        relation_slugs=[row["slug"] for row in gallery()["relations"]]
        visible={row.slug for row in public_entries().filter(Entry.slug.in_(relation_slugs))}
        exhibit=dict(visible_relation_slugs=visible,gallery=gallery(),remix_work=public_works().filter(Work.slug==PIXEL_WORK).first())
    description=public_summary(e,lang)
    references=[s["url"] for s in e.sources if s.get("url")]
    exhibit['animation_appearances'] = appearances_for(e)
    for credit in exhibit['animation_appearances']:
        references.append(credit['event']['post'])
        references.extend(p['url'] for p in credit['card']['proofs'])
    if slug in EXHIBITS and e.status=="published":
        data=exhibition(slug)
        targets=[row["target"] for row in data["relations"] if row.get("target")]
        visible={obj.slug for obj in public_entries().filter(Entry.slug.in_(targets))}
        template="curated.html"
        exhibit=dict(data=data,visible=visible,published={w.slug for w in works})
        description=local(data["intro"],lang)
        references=list(dict.fromkeys(citations(data)+references))
    image=cover_for(e)
    exhibit["social_image"]=image
    metadata={"image":absolute_image(image)} if image else {}
    if drawing:
        description = local(drawing['version'],lang)
        metadata["creditText"] = drawing["credit"]
        references = list(dict.fromkeys([drawing['url'], *references]))
    if detail.get("discovery") and e.kind == "character" and e.slug == str(detail.get("qid")).lower():
        example = examples().get(detail["qid"])
        if example:
            exhibit["example"] = example
            references.append(example["url"])
    if slug in ('milky-frog', PIXEL_ENTRY) and e.status == 'published':
        pixel = public_works().filter(Work.slug==PIXEL_WORK, Work.entry_slug==PIXEL_ENTRY).first()
        exhibit['remix_work'] = pixel if _eligible_source(pixel) else None
        if exhibit['remix_work']:
            exhibit['replies'] = pixel_replies()
    exhibit["interest"] = _interest(e, observations)
    periods = None
    if social_pages.matches(e) and e.slug not in post_catalogue():
        periods = social_pages.public_periods(public_entries().filter(Entry.slug.in_(post_catalogue())).all())
    exhibit["post_links"] = social_pages.entry_posts(e, periods)
    if exhibit["post_links"]:
        row = post_catalogue().get(e.slug)
        exhibit["post_card"] = row["card"] if row else None
        metadata["mentions"] = [{"@type":"SocialMediaPosting","url":r["post"],"creditText":r["account"]}
                                for r in exhibit["post_links"]]
        references.extend(current_app.config["PUBLIC_ORIGIN"]+r["link"] for r in exhibit["post_links"])
        references.extend(r['post'] for r in exhibit["post_links"] if r['post'] not in references)
        if row:
            metadata["creditText"] = row['card']['credit']
            metadata["isBasedOn"] = row['card']['origin']
    if exhibit["interest"]:
        references.extend(row.source_url for row in exhibit["interest"]["editions"])
    # 同一档案可在多个刊期出现。每种榜只链接最近一次实际命中的刊期。
    if any(hit[0] == slug for issue in chart_issues.catalogue().values() for hit in issue["hits"]):
        mentions = {}
        for (kind, end), issue in public_issues().items():
            if kind in mentions or not any(hit[0] == slug for hit in issue["hits"]):
                continue
            row = next(r for r in chart_issues.score(issue) if r["slug"] == slug)
            href = press.permalink(press.period_path(issue)) + "#rank-" + slug
            mentions[kind] = dict(label=press.section(issue), end=end, url=href, rank=row["rank"])
        if mentions:
            exhibit["chart_mentions"] = list(mentions.values())
    guide = meanings.guide(e)
    if guide:
        exhibit["guide"] = guide
        exhibit["seo_title"] = meanings.title(display_name(e))
        exhibit["seo_summary"] = guide["meaning"]
        metadata["mainEntity"] = {"@type": "DefinedTerm", "name": display_name(e),
                                  "description": guide["meaning"], "url": press.permalink("wiki/"+slug)+"#meaning"}
        references = list(dict.fromkeys([guide["source"], *references]))
    aliases = sorted(set(e.names.values()) | set(detail.get("aliases", [])))
    exhibit["share_packet"] = press.record(e, display_name(e), guide['meaning'] if guide else description, media=image, author=owner, exhibit=exhibit)
    return page(template,display_name(e),description,"WebPage",index=bool(description),item=e,owner=owner,observations=observations,works=works,related=related,detail=detail,**exhibit,structured={**metadata,"about":{"@type":"Thing","@id":current_app.config["PUBLIC_ORIGIN"]+f"/memes/en/wiki/{e.slug}/#identity","name":display_name(e),"alternateName":aliases,**({"sameAs":"https://www.wikidata.org/wiki/"+detail["qid"]} if detail.get("qid") else {})},"citation":references})

@bp.get("/<lang>/works/<slug>/")
def work(lang,slug):
    """显示作品出处、创作者、上游与续作。"""
    w=public_works().filter(Work.slug==slug).first_or_404()
    e=db.session.get(Entry,w.entry_slug)
    u=db.session.get(User,w.author_id)
    parent=public_works().filter(Work.slug==w.parent_slug).first() if w.parent_slug else None
    children=public_works().filter(Work.parent_slug==slug).all()
    credit=work_credit(w,lang)
    metadata={"datePublished":w.created_at.date().isoformat(),"creator":{"@type":"Organization" if u.role=="museum" else "Person","name":u.handle,"url":current_app.config["PUBLIC_ORIGIN"]+f"/memes/{lang}/creators/{u.handle}/"}}
    if credit:
        metadata={"creditText":credit["credit"],"isBasedOn":credit["url"]}
        if credit.get("license_url"):
            metadata["license"]=credit["license_url"]
    if w.media_path:
        metadata["image"]=absolute_image(w.media_path)
    packet = press.record(e, work_text(w, "title", lang), "", work=w, media=w.media_path, author=u, source=credit)
    eligible = _eligible_source(w, e)
    starters = play.suggestions(w.slug, w.entry_slug) if eligible else {}
    if eligible:
        packet['remix'] = f"/memes/{lang}/studio/?work={w.slug}"
        if starters:
            packet['caption'] = next(iter(starters.values()))
    name = work_text(w,"title",lang)
    return page("work.html",name,work_text(w,"alt",lang) or display_name(e),"CreativeWork",item=w,entry=e,author=u,parent=parent,children=children,share_packet=packet,
                starters=starters, seo_title=name+" · "+play.title() if eligible else name, work_source=credit,reference_only=depicts_real_people(e),social_image=w.media_path,structured=metadata)


@bp.get("/<lang>/creators/<handle>/")
def creator(lang,handle):
    """通过作者的公开作品发现其创作。"""
    u=User.query.filter_by(handle=handle).first_or_404()
    records=[(w,None) for w in public_works().filter(Work.author_id==u.id).all()]
    return page("creator.html",u.handle,L("Published works","已发布作品","Obras publicadas","Obras publicadas","Œuvres publiées","公開作品","공개 작품"),"ProfilePage",index=bool(records),mode="creator",items=records,creator=u)

@bp.get("/<lang>/method/")
def method(lang):
    """公开统计口径与编辑、许可和广告规则。"""
    title=L("Chart methodology","榜单与馆藏规则","Metodología","Metodologia","Méthodologie","集計と収録の方針","집계 및 수록 기준")
    return page("method.html",title,L("Sources, coverage and editorial policy.","数据来源、覆盖与编辑政策。","Fuentes, cobertura y política editorial.","Fontes, cobertura e política editorial.","Sources, couverture et politique éditoriale.","出典、カバレッジ、編集方針。","출처, 범위 및 편집 정책."),"AboutPage")

@bp.get("/<lang>/credits/")
def credits(lang):
    """给跨页面缩略图保留可直接访问的作者与原许可。"""
    label=L("Image credits","图片署名","Créditos de imágenes","Créditos das imagens","Crédits images","画像クレジット","이미지 출처")
    collection = [e for e in public_entries().order_by(Entry.slug) if (e.details or {}).get("catalog_hero")]
    return page("credits.html",label,label,photos=portraits(),frog=gallery(),collection=collection)


def _sitemap_paths():
    """根据真实公开对象生成 XML，不枚举草稿、搜索或管理页面。"""
    tails=["","credits/","wiki/","works/","studio/","method/","charts/creations/"]
    tails += [f"wiki/{e.slug}/" for e in public_entries() if any((e.summaries or {}).values())]
    tails += [f"works/{w.slug}/" for w in public_works()]
    tails += [f"creators/{u.handle}/" for u in User.query.join(Work,User.id==Work.author_id).join(Entry,Work.entry_slug==Entry.slug).filter(Work.status=="published",Entry.status.in_(PUBLIC)).distinct()]
    observed=db.session.query(Trend.locale,Trend.week_start).distinct().all()
    tails += [f"charts/{code}/{week.isoformat()}/" for code,week in observed]
    tails += [f"charts/all/{week.isoformat()}/" for week in sorted({week for _,week in observed})]
    for kind,count in (("wiki",public_entries().count()),("works",public_works().count())):
        tails.extend(f"{kind}/page/{n}/" for n in range(2,(count+29)//30+1))
    for row in RegionDay.query:
        if row.items:
            tails.append(f"regions/{row.region.lower()}/{row.day.isoformat()}/")
    from .atlas import public_tails
    tails.extend(public_tails())
    tails.extend(press.period_path(item) + "/" for item in public_issues().values())
    tails.extend("rankings/social/"+end+"/" for end in social_pages.public_periods(public_entries()))
    if any(record_for(obj) or appearances_for(obj) for obj in
           public_entries().filter(Entry.slug.in_(creator_catalogue().keys() | appearances().keys()))):
        tails.append('rankings/animation/')
    from .signals import live_ranking
    from .english import current as english_chart
    if english_chart(public_entries().all())['seen']:
        tails.append("rankings/english/")
    from .social import current as social_chart
    if social_chart(public_entries().all())["rows"]:
        tails.append("rankings/china/")
    current = live_ranking()
    if current.get("indexable"):
        tails.append("rankings/live/")
    # 同期只提交一个入口。新档到来时，上一期才进入按日期归档的站点地图。
    for period in current.get("periods", [])[1:]:
        week = period["week_start"]
        if live_ranking(week).get("indexable"):
            tails.append("rankings/live/" + week + "/")
    tails.extend(f"wiki/{e.slug}/design/" for e in public_entries().filter(Entry.status=="published",Entry.slug.in_([*EXHIBITS,"milky-frog"])))
    tails.extend(f"wiki/{slug}/memes/" for slug, in public_works().with_entities(Work.entry_slug).distinct())
    return sorted(set(tails))

def _xml_urls(urls,index=False):
    """按 sitemap 协议输出页面或分片列表。"""
    root=ET.Element("sitemapindex" if index else "urlset",xmlns="http://www.sitemaps.org/schemas/sitemap/0.9")
    for url in urls:
        ET.SubElement(ET.SubElement(root,"sitemap" if index else "url"),"loc").text=url
    return Response(ET.tostring(root,encoding="utf-8",xml_declaration=True),mimetype="application/xml")

@bp.get("/sitemap.xml")
def sitemap():
    """小型馆藏直接返回页面，大型馆藏按语言和页数拆分。"""
    paths=_sitemap_paths()
    origin=current_app.config["PUBLIC_ORIGIN"]
    if len(paths)*len(LOCALES)>10000:
        return _xml_urls((f"{origin}/memes/sitemaps/{lang}/{n}.xml" for lang in LOCALES for n in range(1,(len(paths)+9999)//10000+1)),index=True)
    return _xml_urls(f"{origin}/memes/{lang}/{tail}" for lang in LOCALES for tail in paths)

@bp.get("/sitemaps/<lang>/<int:n>.xml")
def sitemap_part(lang,n):
    """稳定排序保证分片不会因为数据库扫描顺序而丢失对象。"""
    paths=_sitemap_paths()[(n-1)*10000:n*10000] if n>0 else []
    if not paths:
        abort(404)
    origin=current_app.config["PUBLIC_ORIGIN"]
    return _xml_urls(f"{origin}/memes/{lang}/{tail}" for tail in paths)

@bp.get("/<lang>/regions/<region>/")
@bp.get("/<lang>/regions/<region>/<day>/")
def region_chart(lang,region,day=None):
    """按地理市场呈现可验证的搜索趋势，保留空样本。"""
    from .regions import REGIONS, RegionDay, feed
    region=region.upper()
    if region not in REGIONS:
        abort(404)
    query=RegionDay.query.filter_by(region=region)
    if day:
        try:
            obs=query.filter_by(day=date.fromisoformat(day)).first_or_404()
        except ValueError:
            abort(404)
    else:
        obs=query.order_by(RegionDay.day.desc()).first()
    dates=[d.isoformat() for (d,) in query.with_entities(RegionDay.day).order_by(RegionDay.day.desc()).limit(30)]
    return page("region.html",REGIONS[region]+" · Google Trends"+(" · "+day if day else ""),L("Exact character and template matches in regional trending searches.","地区热搜中精确匹配的角色与模板。","Personajes y plantillas identificados en búsquedas regionales.","Personagens e modelos nas buscas regionais.","Personnages et modèles identifiés dans les recherches régionales.","地域の急上昇検索に一致するキャラクターとテンプレート。","지역 인기 검색어에서 확인된 캐릭터와 템플릿."),index=bool(obs and obs.items),region=region,obs=obs,dates=dates,countries=REGIONS,source=feed(region))

@bp.get("/<lang>/rankings/english/")
def english_chart(lang):
    """单列英文平台热榜，按公开原始记录提供分数明细。"""
    from .english import current
    entries={e.slug:e for e in public_entries().all()}
    social=current(entries.values())
    title=L("English social charts","英文社交热榜","Tendencias en inglés","Tendências em inglês","Tendances anglophones","英語圏SNSランキング","영어권 소셜 순위")
    description=L("Seven days of public trends","近七天英文榜单及原始名次","Siete días de datos","Sete dias de dados","Sept jours de données","過去7日間","최근 7일")+" · X / Threads / TikTok / Instagram Reels"
    rows=social["rows"]
    return page("english.html", title, description, social=social, entries=entries, index=bool(social["seen"]),
        social_image=cover_for(entries[rows[0]["slug"]]) if rows else None,
        structured={"mainEntity":{"@type":"ItemList","itemListElement":[{"@type":"ListItem","position":row["rank"],
                    "url":current_app.config["PUBLIC_ORIGIN"]+f"/memes/{lang}/wiki/{row['slug']}/",
                    "name":display_name(entries[row["slug"]])} for row in rows]}})

@bp.get("/<lang>/rankings/china/")
def china_chart(lang):
    """单列中文平台热榜，按公开原始记录提供分数明细。"""
    from .social import current
    entries={e.slug:e for e in public_entries().all()}
    social=current(entries.values())
    from .observations import public_posts
    from datetime import datetime, timezone, timedelta
    social['posts']=public_posts(current_app.config['DATA_DIR'],datetime.now(timezone.utc).date()-timedelta(days=1),entries.values())
    title=L("China social charts","中文社交热榜","Tendencias en China","Tendências na China","Tendances en Chine","中国SNSランキング","중국 소셜 순위")
    description=L("Seven days of public charts in China","按七天公开日榜追踪角色与表情包，逐条查看出处、原始名次和热度。","Siete días de listas públicas en China","Sete dias de listas públicas na China","Sept jours de classements publics en Chine","中国の公開ランキング7日間","중국 공개 순위 7일")
    rows=social["rows"]
    return page("china.html", title, description, social=social, entries=entries, index=bool(rows),
        social_image=cover_for(entries[rows[0]["slug"]]) if rows else None,
        structured={"mainEntity":{"@type":"ItemList","itemListElement":[{"@type":"ListItem","position":row["rank"],
                    "url":current_app.config["PUBLIC_ORIGIN"]+f"/memes/{lang}/wiki/{row['slug']}/",
                    "name":display_name(entries[row["slug"]])} for row in rows]}})
