"""把已签收的社交原帖与当前可见的馆藏相交，页面与结构化数据从同一组记录生成。"""
from urllib.parse import urlsplit

from flask import current_app, g

from . import translate as L
from .meta_visuals import _observation_permalink
from .open_discovery import stamp
from .social_edition import EDITIONS, PLATFORMS, catalogue, edition, matches


def url(period, anchor=''):
    """用期末日期和原帖编号固定链接。"""
    return f'/memes/{g.lang}/rankings/social/{period}/' + (f'#{anchor}' if anchor else '')


def related_source(link):
    """注明追查资料的平台和可复算的日期。采集先后不等于作品发布先后。"""
    parsed = _observation_permalink(link)
    if parsed:
        platform, code, _ = parsed
        day = stamp(platform, code).date().isoformat() if platform in ('x', 'tiktok') else None
        return dict(url=link, platform=PLATFORMS[platform], day=day)
    host = urlsplit(link).hostname
    return dict(url=link, platform='Bluesky' if host == 'bsky.app' else host, day=None)


def edition_for(entries, period=None):
    """按平台逐帖合并角色，多角色情况保留一份赞数和一条原帖。"""
    visible = {e.slug:e for e in entries if matches(e)}
    if not visible.keys() & catalogue().keys():
        return None
    for current in ([period] if period else sorted(EDITIONS, reverse=True)):
        if current not in EDITIONS:
            continue
        data = edition(current)
        groups, featured, watch = [], [], {}
        for key, name in PLATFORMS.items():
            rows = []
            for event in data['events'].values():
                if event['platform'] != key:
                    continue
                if event.get('watch'):
                    watch.setdefault(event['watch'], []).append(event)
                    continue
                subjects = [visible[slug] for slug in event['subjects'] if slug in visible]
                if subjects:
                    rows.append(dict(**event, items_shown=subjects,
                                     fresh=any(item.slug in data['profiles'] for item in subjects)))
            rows.sort(key=lambda r:(r['rank'],r['tag']))
            if rows:
                groups.append(dict(name=name, key=key, rows=rows, stats=data['stats'][key]))
                first = next((r for r in rows if r['fresh']), None)
                if first:
                    featured.append(first)
        if not featured:
            continue
        for posts in watch.values():
            posts.sort(key=lambda r:r['rank'])
        related = {k:[related_source(v) for v in links] for k,links in data['previous'].items()}
        return dict(**data, groups=groups, watch=watch, related=related, featured=featured, url=url(current),
                    years=[s for s in public_periods(visible.values()) if s != current])
    return None


def entry_posts(entry, visible_periods=None):
    """只为正式关联的档案创建回链，按观测期和原帖的样本名次排序。"""
    if not matches(entry):
        return []
    history = []
    for period in sorted(EDITIONS, reverse=True):
        if visible_periods is not None and period not in visible_periods:
            continue
        data = edition(period)
        for post in sorted(data['events'].values(), key=lambda r:r['rank']):
            if entry.slug in post['subjects']:
                history.append(dict(**post, link=url(period, post['anchor']), collected=data['collected'],
                                    start=data['start'], end=period))
    return history


def title():
    """为七种语言说明榜单按原帖统计。"""
    return L('Meme & character posts', '角色与 Meme 原帖榜', 'Publicaciones de memes y personajes',
             'Posts de memes e personagens', 'Publications de mèmes et personnages',
             'キャラクターとミームの投稿ランキング', '캐릭터와 밈 원글 순위')


def _mention(item, display):
    """链接至本语言的可见档案，保留全站统一的实体标识。"""
    origin = current_app.config['PUBLIC_ORIGIN']
    return {'@type':'Thing', '@id':origin+f'/memes/en/wiki/{item.slug}/#identity', 'name':display(item),
            'url':origin+f'/memes/{g.lang}/wiki/{item.slug}/'}


def lists(data, display, *, preview=False):
    """用真实的平台名次描述已显示的原帖，未公开的内容仍占据样本中的位置。"""
    origin = current_app.config['PUBLIC_ORIGIN']
    result = []
    for group in data['groups']:
        posts = [r for r in data['featured'] if r['platform'] == group['key']] if preview else group['rows']
        if not posts:
            continue
        items = []
        for post in posts:
            subjects = post['items_shown']
            desc = {'@type':'SocialMediaPosting', 'url':post['post'],
                    'name':' · '.join(display(item) for item in subjects),
                    'mentions':[_mention(item, display) for item in subjects],
                    'interactionStatistic':{'@type':'InteractionCounter','interactionType':'https://schema.org/LikeAction',
                                            'userInteractionCount':post['likes']}}
            # 平台短码只能估算日期，避免把它声明为精确发布日期。
            if post['platform'] != 'instagram':
                desc['datePublished'] = post['published']
            if not preview:
                desc['creditText'] = post['account']
            items.append({'@type':'ListItem','position':post['rank'],'item':desc})
        anchor = origin+data['url']+'#'+group['key']
        result.append({'@type':'ItemList','name':f"{group['name']} · {data['start']} – {data['period']} · n={group['stats']['ranked']}",
                       'url':anchor, 'itemListElement':items, 'numberOfItems':len(items)})
    return result


def home_lists(data, entries, display, social, english, live, animation):
    """首页显示的各榜逐一列出。不同来源的分数与日期不能混作同一名次。"""
    parts = lists(data, display, preview=True) if data else []
    origin = current_app.config['PUBLIC_ORIGIN']+f'/memes/{g.lang}/'
    if animation:
        issue = animation[0]
        for platform, posts in issue['platforms'].items():
            items = [{'@type':'ListItem','position':p['event']['rank'],
                      'item':_mention(p['characters'][0],display)} for p in posts[:2]]
            parts.append({'@type':'ItemList', 'url':origin+'rankings/animation/',
                          'name':f"{platform} · {issue['start']} – {issue['end']}", 'itemListElement':items})
    sources = [('china', social, L('China social charts','中文社交热榜','Tendencias en China','Tendências na China',
                                   'Tendances en Chine','中国SNSランキング','중국 소셜 순위')),
               ('english', english, L('English social charts','英文社交热榜','Tendencias en inglés','Tendências em inglês',
                                       'Tendances anglophones','英語圏SNSランキング','영어권 소셜 순위')),
               ('live', live, L('Across the web','全网热榜','En la red','Na rede','Sur le Web','ネットの話題','웹 트렌드'))]
    for board, series, name in sources:
        if not series or not series.get('rows'):
            continue
        shown = series['rows'] if board == 'live' else series['rows'][:5]
        rows = [row for row in shown if row['slug'] in entries]
        if not rows:
            continue
        start = series.get('start') or str(series.get('window_start') or '')[:10]
        end = series.get('end') or series.get('through')
        label = f'{name} · {start} – {end}' if start and end else name
        parts.append({'@type':'ItemList','url':origin+'rankings/'+board+'/', 'name':label, 'itemListElement':[
            {'@type':'ListItem','position':row['rank'],'item':_mention(entries[row['slug']],display)} for row in rows]})
    return [{'@type':'CollectionPage', 'url':item['url'], 'name':item['name'], 'mainEntity':item}
            for item in parts]


def public_periods(entries):
    """仅生成可展示的日期页。新期入库前，不为缺失内容创建入口。"""
    visible = {entry.slug for entry in entries if matches(entry)}
    return [period for period in sorted(EDITIONS,reverse=True) if visible & edition(period)['profiles'].keys()]
