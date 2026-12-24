"""从公开榜单生成待核对象。只有可信本地审查端能递交视觉回执，不接收外部名次。"""
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import fcntl
import json
import os
import re
import sys
import unicodedata
from urllib.parse import urlsplit

import click
from flask import current_app
from flask.cli import with_appcontext
from PIL import Image
from . import LOCALES
from .english import BOARDS, source, identify, index_names
from .models import Entry, db
from .reference_leads import _bounded_get, _safe_url

CUES=re.compile(r'\b(?:memes?|cosplay|fan art|cartoon|mascot)\b',re.I)
AD=re.compile(r'#(?:ad|sponsored|\w*partner)\b|paid partnership',re.I)
IMAGE=re.compile(r'https://(?:i\.ytimg\.com/vi/[A-Za-z0-9_-]{11}/hqdefault\.jpg|i\.kym-cdn\.com/entries/icons/(?:facebook|original)/[0-9/]+/[\w.-]+\.(?:jpg|png)|i\.imgflip\.com/[a-z0-9]+\.(?:jpg|png))')
VIDEO=re.compile(r'https://www.tiktok.com/embed/v2/[0-9]{15,24}')


def normalize(text):
    """只合并大小写和空白，避免拼写相似即合并身份。"""
    return ' '.join(unicodedata.normalize('NFKC',text).casefold().split())


def digest(value):
    """稳定绑定观察和审核证据。"""
    return sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def events(data,end):
    """保留公开原始位置、日期、出处及经验证的媒体地址。"""
    start=str(end-timedelta(days=6))
    for key,page in sorted(data.items()):
        if not start<=page['day']<=str(end) or page['board'] not in BOARDS:
            continue
        rows=page.get('rows',[])
        for rank,title,_ in rows:
            url=page.get('videos',{}).get(str(rank),'')
            yield dict(board=page['board'],date=page['day'],rank=rank,total=len(rows),
                       title=title,url=source(key,page),video=url if VIDEO.fullmatch(url) else '',
                       disclosed=bool(AD.search(title)))


def discover(data,entries,end):
    """无需已有档案，另发现跨日重复短语和没有角色名的视频。"""
    names=index_names(entries)
    groups=defaultdict(list)
    for ev in events(data,end):
        if not ev['disclosed'] and not identify(ev['title'],names):
            groups[normalize(ev['title'])].append(ev)
    out=[]
    for title,items in groups.items():
        dates=len({x['date'] for x in items})
        platforms=len({x['board'].split('/')[0] for x in items})
        kind='cue' if CUES.search(title) else 'video' if any(x['video'] for x in items) else 'repeat'
        if kind=='repeat' and (dates<2 and platforms<2 or len(title.split())<2):
            continue
        out.append(dict(id=digest(items),title=title,kind=kind,days=dates,platforms=platforms,
                        events=items,best=min(x['rank'] for x in items)))
    return sorted(out,key=lambda r:(r['kind']!='cue',-r['platforms'],-r['days'],r['best'],r['title']))


def scan(folder,end=None):
    """每日生成私有核图队列，滚动窗口以外的旧回执单独留存。"""
    end=end or datetime.now(timezone.utc).date()-timedelta(days=1)
    path=Path(folder)/'english-days.json'
    data=json.loads(path.read_text()) if path.exists() else {}
    entries=Entry.query.filter(Entry.status.in_(['basic','published'])).all()
    return discover(data,entries,end)


def verify_card(card,packet,fetch=_bounded_get):
    """禁止模型直写。核身份、独立出处、原图摘要及安全标记。"""
    if not packet or digest(packet['events'])!=packet['id'] or packet['id']!=card.get('id') or card.get('decision')!='verified':
        raise ValueError('stale')
    if any(card.get(k) is not True for k in ('viewed','safe','independent','identity_verified')) or card.get('real_person') is not False:
        raise ValueError('review')
    if not str(card.get('model','')).startswith('gemini-') or len(card.get('visual',''))<16:
        raise ValueError('blind')
    if card.get('kind') not in ('template','character') or not re.fullmatch('[a-z0-9]+(?:-[a-z0-9]+)*',card['slug']) or len(card['slug'])>110:
        raise ValueError('identity')
    for k in ('names','summaries'):
        if set(card[k])!=set(LOCALES) or not all(isinstance(x,str) and 1<=len(x.strip())<=400 for x in card[k].values()):
            raise ValueError('locales')
    if not card.get('credit') or not card.get('version') or not all(_safe_url(card[k]) for k in ('origin','evidence','page')):
        raise ValueError('sources')
    if urlsplit(card['origin']).hostname==urlsplit(card['evidence']).hostname:
        raise ValueError('independent source required')
    src=card['image']
    if not IMAGE.fullmatch(src) or '..' in src:
        raise ValueError('image host')
    if src.startswith('https://i.ytimg.com/') and card['origin']!='https://www.youtube.com/watch?v='+src.split('/')[4]:
        raise ValueError('video')
    raw,mime=fetch(src,4_000_000)
    if sha256(raw).hexdigest()!=card['sha256'] or mime not in ('image/png','image/jpeg','image/webp'):
        raise ValueError('image changed')
    with Image.open(BytesIO(raw)) as im:
        if im.width*im.height>18000000 or min(im.size)<120:
            raise ValueError('dimensions')
        size=im.size
        im.verify()
    return size


def admit(card,packet,fetch=_bounded_get):
    """只新增不可改编的基础档案，拒绝跨名称、跨文件和跨来源的重复入馆。"""
    existing=db.session.get(Entry,card['slug'])
    if existing and (existing.details or {}).get('intake_id')==card['id']:
        return 'known'
    labels={normalize(x) for x in card['names'].values()}
    for entry in Entry.query.all():
        hero=(entry.details or {}).get('catalog_hero') or {}
        if (entry.slug==card['slug'] or labels.intersection(normalize(x) for x in entry.names.values())
            or hero.get('reviewed_media_sha256')==card['sha256'] or hero.get('src')==card['image']
            or (entry.details or {}).get('intake_origin')==card['origin']):
            raise ValueError('conflict')
    w,h=verify_card(card,packet,fetch)
    ev=max(packet['events'],key=lambda x:((1+x['total']-x['rank'])/x['total'],x['date']))
    hero=dict(src=card['image'],url=card['page'],credit=card['credit'],alt=card['names'],
              origin='template',framing='wide' if w>h else 'tall',width=w,height=h,reviewed_media_sha256=card['sha256'])
    details=dict(intake_id=packet['id'],intake_origin=card['origin'],scout_id='intake:'+packet['id'],
                 catalog_hero=hero,depicts_real_people=False,allow_ai=False,allow_remix=False,allow_story=False,
                 discovery={**ev,'title':BOARDS[ev['board']]+' · '+ev['title']})
    if packet['kind']=='video':
        if not ev['video'] or not card.get('frame_sha256') or not re.fullmatch('[a-f0-9]{64}',card['frame_sha256']) or card.get('video')!=ev['video']:
            raise ValueError('video evidence')
        details['visual_match']=dict(video=ev['video'],sha256=card['frame_sha256'])
    elif not identify(ev['title'],index_names([Entry(slug=card['slug'],names=card['names'])])):
        raise ValueError('title mismatch')
    sources=[dict(url=card['origin'],title=card['version']),dict(url=card['evidence'],title=urlsplit(card['evidence']).hostname),
             dict(url=ev['url'],title=ev['title'])]
    db.session.add(Entry(slug=card['slug'],kind=card['kind'],status='basic',names=card['names'],
                         summaries=card['summaries'],details=details,sources=sources))
    db.session.flush()
    return 'new'


def review(folder,cards=()):
    """本地独占回执，逐项事务处理，失败不覆盖已有档案或阻断下一项。"""
    path=Path(folder)/'intake.json'
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        state=json.loads(path.read_text()) if path.exists() else {}
        queue={p['id']:p for p in scan(folder)}
        outcomes={}
        for c in cards:
            ident=c['id']
            if ident in state and state[ident]['decision'] in ('verified','excluded'):
                outcomes[ident]='known'
                continue
            if ident not in queue:
                outcomes[ident]='stale'
                continue
            try:
                if c['decision']=='verified':
                    status=admit(c,queue[ident])
                elif c['decision'] in ('excluded','deferred') and c.get('reason'):
                    status=c['decision']
                else:
                    raise ValueError('decision')
                db.session.commit()
                state[ident]=dict(c,packet=queue[ident],checked=datetime.now(timezone.utc).isoformat())
                outcomes[ident]=status
            except Exception as exc:
                db.session.rollback()
                outcomes[ident]=str(exc)[:60] if isinstance(exc,ValueError) else type(exc).__name__
        if not cards:
            return dict(outcomes={},pending=[p for i,p in queue.items() if i not in state],reviewed=len(state),
                        deferred=[queue[i] for i,v in state.items() if v['decision']=='deferred' and i in queue])
        temp=path.with_suffix('.tmp')
        temp.write_text(json.dumps(state,ensure_ascii=False))
        temp.chmod(0o600)
        os.replace(temp,path)
        pending=[p for i,p in queue.items() if i not in state]
        return dict(outcomes=outcomes,pending=pending,reviewed=len(state),deferred=[queue[k] for k,v in state.items() if v['decision']=='deferred' and k in queue])


@click.command('social-intake')
@click.option('--apply',is_flag=True)
@with_appcontext
def intake_command(apply):
    """输出发现队列或消费来自本地核验端的批量回执。"""
    cards=json.loads(sys.stdin.read(400000)) if apply else []
    if not isinstance(cards,list) or len(cards)>200 or sum(x['decision']=='verified' for x in cards)>12:
        raise click.ClickException('batch')
    click.echo(json.dumps(review(current_app.config['DATA_DIR'],cards),ensure_ascii=False))
