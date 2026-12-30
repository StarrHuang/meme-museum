"""发布经复核的原帖样本。排名分母与可见档案分开，账号回查永不计分。"""
from collections import Counter
from datetime import date, datetime, timedelta
from functools import lru_cache
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

import click
from flask.cli import with_appcontext

from . import LOCALES
from .creator_intake import _hero, _require, _verify_bytes, fingerprint, SHA
from .meta_visuals import _observation_permalink
from .models import Entry, db
from .open_discovery import count_value, social_gateways, stamp
from .reference_leads import _bounded_get

ROOT = Path(__file__).parent / 'data' / 'social'
# 限定逐项审核过的日期与内容。外部原帖、用户上传和未签收草稿均不能自行进入名单。
EDITIONS = {'2026-12-29': 'dca2ab4183530512723b1fe98e792ae829583fc35979a409ec75c153d4abf8cc'}
PLATFORMS = {'tiktok': 'TikTok', 'x': 'X', 'instagram': 'Instagram', 'threads': 'Threads'}
CODES = {'T': 'tiktok', 'X': 'x', 'I': 'instagram', 'H': 'threads'}
MEDIA = {'photo', 'body_photo', 'motion'}
HOSTS = {
    'pbs.twimg.com': 'x.com', 'sonic.sega.jp': 'sonic.sega.jp',
    'i.ytimg.com': 'www.youtube.com', 'zukan.pokemon.co.jp': 'zukan.pokemon.co.jp',
    '64.media.tumblr.com': 'www.tumblr.com', 'cdn-v2.meme.com': 'meme.com',
    'ddlc.plus': 'ddlc.plus', 'www.dillybydally.com': 'www.dillybydally.com',
    'hikanatsu-anime.com': 'hikanatsu-anime.com', 'dandysworld.gg': 'dandysworld.gg',
}
KNOWN = {'bob-my-ghost-friend': 'Bob', 'susie-my-ghost-friend': 'Susie',
         'hatsune-miku': 'Hatsune Miku', 'q3244512': 'Harry Potter'}
REVIEW = dict(visible_name_or_source=True, visual_checked=True, depicts_real_people=False,
              commercial_promotion=False, unsafe=False, scope='basic')


def measure(bundle):
    """逐个样本重算名次。显示数字相同就并列，缺赞、无图、未建档各有独立状态。"""
    period = date.fromisoformat(bundle['period'])
    day = date.fromisoformat(bundle['collected'])
    _require(day > period, 'window_not_closed')
    routes = {r['key']: r for r in bundle['routes']}
    _require(list(routes) == list(social_gateways(period)) and len(routes) == len(bundle['routes']), 'routes')
    observed, identifiers, per_route = {}, set(), Counter()
    for tag, digest, published, source, label, visual, promo in bundle['sample']:
        _require(re.fullmatch('[TXIH][0-9]{3,6}', tag) and tag not in observed, 'tag')
        platform = CODES[tag[0]]
        _require(SHA.fullmatch(digest) and digest not in identifiers, 'duplicate_post')
        _require(source in routes and source.startswith(platform+'-'), 'source')
        _require(period-timedelta(days=6) <= date.fromisoformat(published) <= period, 'date')
        _require(visual in MEDIA | {'text','missing','preview'} and type(promo) is bool, 'visual')
        identifiers.add(digest)
        per_route[source] += 1
        observed[tag] = dict(platform=platform, source=source, published=published, digest=digest, label=label,
                             likes=count_value(label), visual=visual, promo=promo)
    for key, route in routes.items():
        _require(route['raw'] == sum(route.get(k, 0) for k in ('repeat','outside','nested','included'))
                 and per_route[key] == route.get('included', 0) and SHA.fullmatch(route['sha256'])
                 and datetime.fromisoformat(route['captured']).date() == day, 'route_count')
    for platform in PLATFORMS:
        rows = [r for r in observed.values() if r['platform'] == platform]
        counts = Counter(row['visual'] for row in rows)
        values = Counter(row['likes'] for row in rows if row['likes'] is not None)
        total = sum(values.values())
        verified = sum(counts[status] for status in MEDIA)
        _require(bundle['unique'][platform] == len(rows) + sum(
            route.get('outside', 0) for key, route in routes.items() if key.startswith(platform+'-')), 'unique')
        _require(bundle['stats'][platform] == dict(sample=len(rows), ranked=total, valid=verified,
                 popular=sum(n for likes, n in values.items() if likes >= 1000), status=dict(counts)), 'denominator')
        positions, skip = {}, 0
        for likes in sorted(values, reverse=True):
            positions[likes] = 1 + skip
            skip += values[likes]
        for row in rows:
            row.update(rank=positions.get(row['likes']), total=total, network=PLATFORMS[platform])
    return observed


def _source(url):
    """只接受发布包中逐项核验过的官网、作者、作品及考证站点链接。"""
    parts = urlsplit(url)
    allowed = set(HOSTS.values()) | {'www.webtoons.com', 'www.reddit.com', 'knowyourmeme.com',
                                    'dandysworldwiki.org', 'bsky.app', 'www.tiktok.com'}
    return parts.scheme == 'https' and parts.netloc in allowed and '..' not in url and '\\' not in url


def _event(item, row, collected):
    """校对作者路径、时间、原帖号摘要及画面。窗口外的回查仅可作来源链接。"""
    parsed = _observation_permalink(item['post'])
    _require(parsed and parsed[0] == row['platform'] and parsed[2] == item['post']
             and fingerprint(list(parsed[:2])) == row['digest'], 'post_conflict')
    _require(item['account'] == '@'+parsed[2].split('/')[3].lstrip('@'), 'account')
    if parsed[0] in ('x','tiktok'):
        _require(stamp(*parsed[:2]).date().isoformat() == row['published'], 'post_time')
    observed = datetime.fromisoformat(item['observed'])
    _require(observed.tzinfo and observed.date().isoformat() == collected, 'capture_day')
    _require(not row['promo'] and row['visual'] in MEDIA and row['rank']
             and len(set(item['frames'])) >= (2 if row['visual'] == 'motion' else 1)
             and all(SHA.fullmatch(v) for v in item['frames']), 'no_visual_receipt')
    watch = item['role'] == 'watch'
    _require(item['role'] in ('watch','fan','creator','repost') and watch == bool(item.get('watch'))
             and watch != bool(item['subjects']) and len(set(item['subjects'])) == len(item['subjects']), 'scope')
    return dict(**item, **row, anchor='post-'+item['tag'].lower())


def _validate_card(card, bundle, events):
    """将角色名、独立核图、AI 初审与获准发布的原图指纹绑定，不能借用同帖其他角色的结论。"""
    consent = card.get('eligibility') or {}
    _require(set(consent) == set(REVIEW) and all(type(consent[k]) is type(v) and consent[k] == v
             for k, v in REVIEW.items()), 'ineligible')
    _require(not any(card.get(k) for k in ('allow_ai','allow_remix','allow_story')), 'rights')
    for key in ('names','summaries'):
        _require(set(card[key]) == set(LOCALES) and all(s.strip() for s in card[key].values()), 'languages')
    _require(re.fullmatch('[a-z0-9]+(-[a-z0-9]+)*', card['slug']) and card['kind'] in ('character','template')
             and card['credit'].strip() and card['work'].strip(), 'profile')
    _require(card['posts'] and len(set(card['posts'])) == len(card['posts'])
             and set(card['posts']) == {tag for tag, event in events.items()
             if card['slug'] in event['subjects']}, 'post_set')
    _require(all(events[t]['likes'] >= 1000 for t in card['posts']), 'insufficient_engagement')
    art, screen = card['art'], card['panel']
    _require(all(_source(url) for url in [card['page'], card['origin'], *(a['url'] for a in card['proofs'])]), 'source')
    image, page = urlsplit(art['image']), urlsplit(card['page'])
    _require(image.scheme == 'https' and HOSTS.get(image.netloc) == page.netloc
             and not image.fragment and '..' not in image.path and '\\' not in image.path
             and SHA.fullmatch(art['sha256']) and 0 < art['bytes'] <= 4_000_000
             and min(art['size']) >= 144 and max(art['size']) <= 4096, 'art')
    if page.netloc == 'x.com':
        _require(page.path.split('/')[1].lower() == events[card['posts'][0]]['account'][1:].lower(), 'artist')
    _require(card['checks'] and all(k in bundle['checks'] and k not in ('plates','blind-a','blind-b','field')
             for k in card['checks'])
             and 'plates' in bundle['checks'] and SHA.fullmatch(bundle['panel']['sheet'])
             and bundle['panel']['results'].get(screen) == dict(sha256=art['sha256'], decision='PASS'), 'screen')


def validate(bundle):
    """对比完整采样台账与所有可展示的条目，识别重复、漏审和不一致的名次。"""
    _require(bundle['model'].startswith('gemini-'), 'model')
    measured = measure(bundle)
    events, profiles = {}, {}
    for item in bundle['signals']:
        tag = item['tag']
        _require(tag in measured and tag not in events, 'signal')
        events[tag] = _event(item, measured[tag], bundle['collected'])
    for name, anchors in bundle['previous'].items():
        _require(any(r.get('watch') == name for r in events.values()) and all(_source(v) for v in anchors), 'history')
    for call in bundle['checks'].values():
        _require(SHA.fullmatch(call['response']) and call['input'] > 0 and call['output'] > 0
                 and type(call['search_results']) is bool, 'review')
    images = set()
    for card in bundle['profiles']:
        slug = card['slug']
        _validate_card(card, bundle, events)
        _require(slug not in profiles and slug not in KNOWN and card['art']['sha256'] not in images, 'duplicate_profile')
        images.add(card['art']['sha256'])
        profiles[slug] = dict(card=card, identity=fingerprint([card, [events[k] for k in card['posts']],
                                 bundle['panel']['sheet'], bundle['checks']['plates']['response']]))
    for event in events.values():
        _require(set(event['subjects']) <= profiles.keys() | KNOWN.keys(), 'unknown_subject')
    for slug, rec in profiles.items():
        for other in rec['card']['links']:
            _require(other != slug and (other == 'monika-ddlc' or
                     other in profiles and slug in profiles[other]['card']['links']), 'relation')
    art_notes = {}
    for slug, note in bundle.get('illustrations', {}).items():
        event, art = events.get(note['tag']), note['art']
        _require(event and event['role']=='fan' and event['platform']=='x' and slug in KNOWN
                 and event['subjects']==[slug] and note['review'] in bundle['checks']
                 and note['review'] not in ('field','blind-a','blind-b') and SHA.fullmatch(note['sheet'])
                 and re.fullmatch('[A-Z][0-9]{0,2}',note['panel']), 'fan_source')
        _require(re.fullmatch(r'https://pbs\.twimg\.com/media/[a-zA-Z0-9_-]+\.(?:jpg|png)',art['image'])
                 and SHA.fullmatch(art['sha256']) and art['sha256'] not in images and 0 < art['bytes'] <= 4000000
                 and len(art['size'])==2 and min(art['size'])>=144 and max(art['size'])<=4096
                 and set(note['summary'])==set(LOCALES) and all(note['summary'].values()), 'fan_picture')
        images.add(art['sha256'])
        art_notes[slug] = dict(**note, post=event['post'], account=event['account'])
    return dict(period=bundle['period'], start=(date.fromisoformat(bundle['period'])-timedelta(days=6)).isoformat(),
                collected=bundle['collected'], stats=bundle['stats'], previous=bundle['previous'],
                profiles=profiles, events=events, illustrations=art_notes, samples=len(measured), routes=len(bundle['routes']))


@lru_cache(maxsize=8)
def edition(period):
    """只读取随发行版封存的公开台账。"""
    _require(period in EDITIONS, 'period')
    bundle = json.loads((ROOT/(period+'.json')).read_text(encoding='utf-8'))
    _require(fingerprint(bundle) == EDITIONS[period], 'edition_changed')
    return validate(bundle)


@lru_cache(maxsize=1)
def catalogue():
    """首发身份保留在首期，之后再出现的帖子只增加观测。"""
    out = {}
    for period in sorted(EDITIONS):
        for key, profile in edition(period)['profiles'].items():
            out.setdefault(key, dict(**profile, period=period))
    return out


@lru_cache(maxsize=1)
def illustrations():
    """旧档案的同人插画单独署名。不能计作新档、官方美术或角色检索参考图。"""
    return {key:note for period in sorted(EDITIONS) for key,note in edition(period)['illustrations'].items()}


def illustration(entry):
    """已有主图、撤稿、仅链接或身份改变时不使用同人插画。"""
    note = illustrations().get(entry.slug)
    if not note or not matches(entry) or any((entry.details or {}).get(k) for k in (
            'catalog_hero','source_only','media_path','model_sheet','depicts_real_people')):
        return None
    row = _hero(dict(art=note['art'],credit=note['account'],page=note['post'],summaries=note['summary']))
    return dict(row, origin='fan', version=note['summary'])


def approved(src):
    """封面巡检和分享只放行登记的完整地址，禁止扩展到整个域名。"""
    return (any(src == row['card']['art']['image'] for row in catalogue().values())
            or any(src == item['art']['image'] for item in illustrations().values()))


def matches(entry):
    """撤稿、换图、用户抢注或脱离签收记录的条目不显示原帖背书。"""
    if entry is None or entry.owner_id is not None or entry.status not in ('basic','published'):
        return False
    if entry.slug in KNOWN:
        return (entry.names or {}).get('en') == KNOWN[entry.slug]
    row = catalogue().get(entry.slug)
    if not row:
        return False
    card, detail = row['card'], entry.details or {}
    return (entry.kind == card['kind'] and detail.get('social_evidence') == row['identity']
            and (entry.names or {}).get('en') == card['names']['en']
            and detail.get('catalog_hero') == _hero(card)
            and card['page'] in {s.get('url') for s in (entry.sources or [])})


def new_entry(row):
    """生成禁止改编的基础档，作者与二次传播的发帖人分开署名。"""
    card = row['card']
    citations = [dict(title=card['credit'], url=card['page']), *card['proofs']]
    for tag in card['posts']:
        event = edition(row['period'])['events'][tag]
        citations.append(dict(title=event['account']+' · '+event['network']+' · '+event['published'], url=event['post']))
    sources = {ref['url']:ref for ref in reversed(citations)}
    relations = []
    for other in card['links']:
        related = catalogue().get(other)
        urls = [card['page']] + ([related['card']['page']] if related else [])
        relations.append(dict(slug=other, label=card['work'], source_urls=list(dict.fromkeys(urls))))
    detail = dict(social_evidence=row['identity'], depicts_real_people=False, aliases=card.get('aliases', []),
                  allow_ai=False, allow_remix=False, allow_story=False, relations=relations, catalog_hero=_hero(card))
    return Entry(slug=card['slug'], names=card['names'], summaries=card['summaries'], kind=card['kind'],
                 status='basic', sources=list(reversed(list(sources.values()))), details=detail)


def stage(*, fetch=_bounded_get):
    """逐图限量验真，整批入库。既有档案和非本批来源保持原状，冲突时由调用方回滚。"""
    from .similarity import ImageSample, enroll_verified
    old = {entry.slug:entry for entry in Entry.query.all()}
    if catalogue().keys() - old.keys():
        for slug, note in illustrations().items():
            if slug in old and illustration(old[slug]):
                _verify_bytes(note['art'], fetch)
    occupied = {((e.details or {}).get('catalog_hero') or {}).get('reviewed_media_sha256') for e in old.values()}
    created, retained = [], 0
    for slug, row in catalogue().items():
        art = row['card']['art']
        if slug in old:
            _require(matches(old[slug]), 'slug_conflict:'+slug)
            retained += 1
            continue
        _require(not any((e.names.get('en') or '').casefold() == row['card']['names']['en'].casefold()
                         and row['card']['page'] in {s.get('url') for s in e.sources or []}
                         for e in old.values()), 'identity_conflict:'+slug)
        _require(art['sha256'] not in occupied and not db.session.get(ImageSample, art['sha256']), 'image_conflict:'+slug)
        raw = _verify_bytes(art, fetch)
        db.session.add(new_entry(row))
        db.session.flush()
        _require(enroll_verified(slug, art['image'], art['sha256'], raw), 'index:'+slug)
        db.session.flush()
        del raw
        created.append(slug)
        occupied.add(art['sha256'])
    return dict(created=created, indexed=len(created), retained=retained)


@click.command('social-edition')
@click.option('--apply', is_flag=True, help='核验通过后提交。默认回滚。')
@with_appcontext
def social_edition_command(apply):
    """将已审核的角色和模板作为基础档案发布，不能通过命令导入未经核验的文件。"""
    try:
        result = stage()
        if apply:
            db.session.commit()
        click.echo(json.dumps(dict(applied=apply, **result)))
    finally:
        db.session.rollback()
