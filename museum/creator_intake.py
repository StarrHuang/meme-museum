"""从已核实的作者证据包增量建档。候选、观测、命名和图片审核分别校验。"""
from datetime import date, timedelta
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

import click
from flask.cli import with_appcontext
from PIL import Image
import requests

from . import LOCALES
from .animation_sources import ranks
from .collections import youtube_cover_id
from .models import Entry, db
from .reference_leads import _bounded_get

ROOT = Path(__file__).parent / 'data' / 'animation'
SHA = re.compile('[a-f0-9]{64}')
POST = {
    'YouTube': re.compile(r'https://www\.youtube\.com/(?:watch\?v=|shorts/)[a-zA-Z0-9_-]{11}'),
    'X': re.compile(r'https://x\.com/[A-Za-z0-9_]{1,15}/status/[0-9]{15,22}'),
    'Bluesky': re.compile(r'https://bsky\.app/profile/(did:plc:[a-z2-7]{24})/post/[a-z2-7]{13}'),
    'Newgrounds': re.compile(r'https://www\.newgrounds\.com/portal/view/[0-9]{5,9}'),
}
ART = {
    'cast': re.compile(r'https://images\.castingcall\.club/role_images/(?:image-)?\d+-([A-Za-z0-9-]+)\.png'),
    'x': re.compile(r'https://pbs\.twimg\.com/media/[\w-]{8,48}\.(?:jpg|png)', re.ASCII),
    'sky': re.compile(r'https://cdn\.bsky\.app/img/feed_thumbnail/plain/(did:plc:[a-z2-7]{24})/[a-z2-7]{40,100}'),
}
SITES = {'www.miyu.fr', 'www.glitchprod.com', 'www.cartoonbrew.com', 'filmfreeway.com'}
PRESS = 'https://spotlightdelaware.org/2026/12/14/delaware-animator-pitches-pilot-for-retro-comedy-series-about-hamster-heroes/'


def fingerprint(value):
    """使用稳定 JSON 编码保存可复算的身份和来源指纹。"""
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _require(ok, why):
    """任何验证缺口均使本批次整体回滚。"""
    if not ok:
        raise ValueError(why)


def _source(url):
    """接受原帖或本次已核实的作品发行与报道域名，拒绝附加跳转参数。"""
    if any(pattern.fullmatch(url) for pattern in POST.values()):
        return True
    if re.fullmatch(r'https://www\.bilibili\.com/video/BV[A-Za-z0-9]{10}/'
                    r'|https://www\.newgrounds\.com/art/view/[a-z0-9-]+/[a-z0-9-]+', url):
        return True
    parsed = urlsplit(url)
    return (parsed.scheme == 'https' and parsed.netloc in SITES and parsed.path.startswith('/')
            and not parsed.query and not parsed.fragment and '..' not in url and '\\' not in url)


def _picture(card):
    """将主图地址绑定到本次核图的作品、角色图卡或作者原帖。"""
    art, page = card['art'], card['page']
    image = art['image']
    video = youtube_cover_id(image)
    cast, x, sky = (s.fullmatch(image) for s in ART.values())
    if video:
        _require(page in ('https://www.youtube.com/watch?v='+video, 'https://www.youtube.com/shorts/'+video)
                 and re.fullmatch(r'UC[\w-]{22}', card['channel'], re.ASCII), 'video_binding')
    elif cast:
        _require(re.fullmatch(r'https://www\.castingcall\.club/projects/[a-z0-9-]+#jumptorole[0-9]+', page)
                 and page.endswith('#jumptorole'+str(card['role_id']))
                 and cast[1].replace('-', '').casefold() == card['name'].replace(' ', '').casefold(), 'role_binding')
    elif x:
        _require(POST['X'].fullmatch(page), 'x_binding')
    elif sky:
        post = POST['Bluesky'].fullmatch(page)
        _require(post and post[1] == sky[1], 'sky_binding')
    elif page == PRESS:
        _require(re.fullmatch(r'https://spotlightdelaware\.org/wp-content/uploads/2026/12/1215[69]\.jpg', image)
                 and card['credit'] == 'Marbardan · Spotlight Delaware', 'press_binding')
    else:
        raise ValueError('image_source')
    w, h = art['size']
    _require(type(w) is int and type(h) is int and min(w, h) >= 200 and w*h <= 8000000
             and 0 < art['bytes'] <= 4000000 and SHA.fullmatch(art['sha256']), 'image_limits')
    return video


def observations(bundle):
    """以筛选前的所有可读原帖为分母。不同角色共享一条原帖的同一份名次。"""
    end = date.fromisoformat(bundle['end'])
    start = end - timedelta(days=6)
    _require(end.weekday() == 6, 'week_end')
    pools, events, seen = {}, {}, set()
    for platform, group in bundle['samples'].items():
        _require(platform in POST and platform != 'Newgrounds'
                 and date.fromisoformat(group['collected']) >= end, 'window')
        posts = group['posts']
        _require(posts and all(SHA.fullmatch(key) and type(v) is int and v >= 0
                               for key, v in posts.items()), 'unmeasured_sample')
        pools[platform] = ranks([dict(url=k, week=True, likes=v) for k, v in posts.items()])
    for code, source in bundle['sources'].items():
        platform, post, scope = source['platform'], source['post'], source['scope']
        _require(platform in POST and POST[platform].fullmatch(post) and post not in seen
                 and source['artist'].strip() and scope in ('week', 'related', 'archive', 'native')
                 and set(source) == {'artist','platform','published','post','scope'}, 'source')
        seen.add(post)
        # 平台原榜保留全体位置与自身统计周期，作者页不提供的点赞和精确发帖日留空。
        if scope == 'native':
            board = bundle['native'][platform]
            order = board['positions']
            _require(platform == 'Newgrounds' and source['published'] is None
                     and board['url'] == 'https://www.newgrounds.com/portal'
                     and board['board'] == 'Best of the Week'
                     and date.fromisoformat(board['seen']) >= end
                     and len(order) == len(set(order)) == 15 and all(SHA.fullmatch(k) for k in order),
                     'native_board')
            events[code] = dict(source, rank=order.index(sha256(post.encode()).hexdigest())+1,
                                total=len(order), board=board['board'], board_url=board['url'],
                                collected=board['seen'], start=start.isoformat(), end=end.isoformat())
            continue
        when = date.fromisoformat(source['published'])
        if platform == 'X':
            # 网页日期取决于访客时区，窗口和详情页都用原帖编号解出的 UTC 日期。
            from .open_discovery import stamp
            number = post.rsplit('/',1)[-1]
            _require(int(number) < 2**64 and stamp('x', number).date() == when, 'post_date')
        event = dict(source, start=start.isoformat(), end=end.isoformat())
        reading = pools[platform].get(sha256(post.encode()).hexdigest())
        if scope == 'week':
            _require(start <= when <= end and reading and reading['likes'] >= 1000, 'sample_missing')
            event.update(reading, collected=bundle['samples'][platform]['collected'])
        else:
            _require(when < start and not reading, 'separate_origin')
        events[code] = event
    return events


def validate(bundle):
    """逐一核验模型回执、实名出处、作品关联和读数，拒绝把相似度当作身份。"""
    events = observations(bundle)
    review = bundle['review']
    _require(review['model'].startswith('gemini-') and all(SHA.fullmatch(v)
             for v in bundle['digests'].values()) and bundle['digests'], 'receipt')
    calls = review['calls']
    _require([sum(c[k] for c in calls.values()) for k in ('prompt','output','thoughts','total')]
             == review['totals'], 'usage_mismatch')
    _require('S1' in calls and all(c['total'] == c['prompt']+c['output']+c['thoughts']
             and c['boards'] and all(SHA.fullmatch(h) for h in c['boards'].values())
             for c in calls.values()), 'screen_receipt')
    verdicts = {v['id']: v for v in review['screen']}
    _require(len(verdicts) == len(review['screen']) == len(bundle['entries']), 'screen_count')
    used, slugs, images = set(), set(), set()
    for card in bundle['entries']:
        slug, art = card['slug'], card['art']
        _require(re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', slug) and slug not in slugs
                 and art['sha256'] not in images, 'duplicate')
        _require(card['name'].strip() and card['credit'].strip() and card['work'].strip()
                 and set(card['summaries']) == set(LOCALES)
                 and all(v.strip() for v in card['summaries'].values()), 'localization')
        _require(type(card.get('focal_x', 50)) is int and 0 <= card.get('focal_x', 50) <= 100,
                 'image_position')
        _picture(card)
        if ART['x'].fullmatch(art['image']):
            event = events.get(card['source'], {})
            _require(event.get('platform') == 'X'
                     and card['page'].split('/')[3].casefold() == event['post'].split('/')[3].casefold(),
                     'artist_mismatch')
        _require(card['source'] in events and card['proofs'] and all(
            _source(p['url']) and p['title'].strip() for p in card['proofs'])
            and any(p['url'] != card['page'] for p in card['proofs']), 'identity_sources')
        verdict = verdicts[card['screen']]
        _require(verdict['call'].startswith('S') and verdict['call'] in calls
                 and verdict == dict(id=card['screen'], slug=slug, sha256=art['sha256'],
                                     verdict='PASS', call=verdict['call'])
                 and all(k in calls for k in card['checks'])
                 and any(calls[k]['grounded'] is True for k in card['checks']), 'unscreened')
        gate = card.get('eligibility', {})
        _require(all(gate.get(k) is False for k in ('paid_label','product','depicts_real_people'))
                 and all(gate.get(k) is True for k in ('artist_verified','identity_verified','source_checked'))
                 and gate.get('published_art_sha256') == art['sha256']
                 and not any(card.get(k) for k in ('depicts_real_people','paid_label','product','advertisement')),
                 'ineligible')
        used.add(card['source'])
        slugs.add(slug)
        images.add(art['sha256'])
    _require(used == set(events), 'unlinked')
    return events


@lru_cache(maxsize=1)
def catalogue():
    """仅加载随代码评审发布的只读证据包，不向网页或文件上传开放导入。"""
    records = {}
    for path in sorted(ROOT.glob('????-??-??.json')):
        bundle = json.loads(path.read_text(encoding='utf-8'))
        _require(path.stem == bundle['end'], 'date')
        events = validate(bundle)
        for card in bundle['entries']:
            _require(card['slug'] not in records, 'duplicate_slug')
            event = events[card['source']]
            receipt = next(v for v in bundle['review']['screen'] if v['id'] == card['screen'])
            ident = fingerprint([card, event, receipt, bundle['review']['calls'][receipt['call']]])
            records[card['slug']] = dict(card=card, event=event, identity=ident)
    return records


def approved_image(src):
    """精确匹配与审核指纹一起发布的原图，仅为这些图开放巡检与分享。"""
    return any(src == rec['card']['art']['image'] for rec in catalogue().values())


def record_for(entry):
    """只有公开馆编档案与证据包一致时才展示所属原帖及观测结果。"""
    row = catalogue().get(entry.slug)
    if (row and entry.owner_id is None and entry.status in ('basic', 'published')
            and (entry.details or {}).get('creator_evidence') == row['identity']):
        return row
    return None


def _verify_bytes(art, fetch):
    """下载一张、解码一张，确保图片实际字节与已审图一致，拒绝动态替换。"""
    raw, mime = fetch(art['image'], 4000000)
    _require(len(raw) == art['bytes'] and sha256(raw).hexdigest() == art['sha256'], 'art_changed')
    with Image.open(BytesIO(raw)) as image:
        _require(image.format in ('JPEG','WEBP','PNG') and Image.MIME.get(image.format) == mime
                 and list(image.size) == art['size'] and not getattr(image, 'is_animated', False), 'art_type')
        image.verify()
    return raw


def build_record(row):
    """从作品署名和单独核验的角色卡生成基础档案，保留同作品双向链接。"""
    card, event = row['card'], row['event']
    art = card['art']
    width, height = art['size']
    names = dict.fromkeys(LOCALES, card['name'])
    names['zh'] = card.get('chinese', card['name'])
    hero = dict(src=art['image'], credit=card['credit'], url=card['page'], alt=card['summaries'],
                width=width, height=height, origin='publisher', reviewed_media_sha256=art['sha256'],
                focal_x=card.get('focal_x', 50),
                framing='wide' if width > height else 'tall' if height > width else 'default')
    if video := youtube_cover_id(art['image']):
        hero['video_id'] = video
    else:
        hero['original_url'] = art['image']
    sources = [dict(title=card['credit'], url=card['page']), *card['proofs'],
               dict(title=event['artist']+' · '+event['platform']+' · '+(event['published'] or event['board']),
                    url=event['post'])]
    if event.get('board_url'):
        sources.append(dict(title=event['platform']+' · '+event['board'], url=event['board_url']))
    unique = {s['url']: s for s in reversed(sources)}
    relations = [dict(slug=key, label=card['work'], source_urls=[card['page'], other['card']['page']])
                 for key, other in catalogue().items()
                 if key != card['slug'] and other['card']['work'] == card['work']]
    details = dict(creator_evidence=row['identity'], catalog_hero=hero, depicts_real_people=False,
                   allow_ai=False, allow_remix=False, allow_story=False, relations=relations)
    return Entry(slug=card['slug'], names=names, summaries=card['summaries'], kind='character',
                 status='basic', sources=list(reversed(list(unique.values()))), details=details)


def stage(*, fetch=_bounded_get):
    """在同一事务中增量建档和写入本地图像特征。保留所有旧档及人工复审状态。"""
    from .similarity import ImageSample, enroll_verified
    records = catalogue()
    _require(records, 'empty_catalogue')
    created, skipped, indexed = [], [], 0
    old = Entry.query.all()
    existing = {entry.slug: entry for entry in old}
    occupied = {((entry.details or {}).get('catalog_hero') or {}).get('reviewed_media_sha256')
                for entry in old}
    for slug, row in records.items():
        art = row['card']['art']
        obj = existing.get(slug)
        if obj:
            _require(record_for(obj) and obj.kind == 'character', 'slug_conflict:'+slug)
            skipped.append(slug)
            continue
        _require(art['sha256'] not in occupied and not db.session.get(ImageSample, art['sha256']),
                 'art_conflict:'+slug)
        _require(not any(any(s.get('url') == row['card']['page'] for s in (e.sources or []))
                         and row['card']['name'].casefold() == (e.names.get('en') or '').casefold()
                         for e in old), 'name_conflict:'+slug)
        raw = _verify_bytes(art, fetch)
        db.session.add(build_record(row))
        db.session.flush()
        _require(enroll_verified(slug, art['image'], art['sha256'], raw), 'index:'+slug)
        db.session.flush()
        del raw
        indexed += 1
        created.append(slug)
        occupied.add(art['sha256'])
    return dict(created=created, retained=len(skipped), indexed=indexed)


@click.command('creator-intake')
@click.option('--apply', is_flag=True, help='提交已核验的基础档案。默认只验收并回滚。')
@with_appcontext
def creator_intake_command(apply):
    """校验所有来源，单笔事务写入基础档案和视觉检索特征。"""
    try:
        outcome = stage()
        if apply:
            db.session.commit()
        else:
            db.session.rollback()
    except (KeyError, OSError, TypeError, ValueError, requests.RequestException,
            Image.DecompressionBombError) as exc:
        db.session.rollback()
        raise click.ClickException(str(exc) if isinstance(exc, ValueError) else type(exc).__name__) from exc
    click.echo(json.dumps(dict(applied=apply, **outcome)))
