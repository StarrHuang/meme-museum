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
from html import unescape
from .organic import AD, WEEK_IMAGE, WEEK_PAGE, recent

import click
from flask import current_app
from flask.cli import with_appcontext
from PIL import Image
from . import LOCALES
from .english import BOARDS, source, identify, index_names
from .models import Entry, db
from .reference_leads import _bounded_get, _safe_url

CUES=re.compile(r'\b(?:memes?|cosplay|fan art|cartoon|mascot)\b',re.I)
PUBLISHERS={
    'zukan.pokemon.co.jp':re.compile(r'https://zukan\.pokemon\.co\.jp/detail/[0-9]{4}'),
    'www.southparkshop.com':re.compile(r'https://www\.southparkshop\.com/'),
    'www.paramountplus.com':re.compile(r'https://www\.paramountplus\.com/sneak-peak/meet-the-characters-from-dora-the-explorer/'),
    'kasaneteto.jp':re.compile(r'https://kasaneteto\.jp/about/'),
    'ddlc.plus':re.compile(r'https://ddlc\.plus/'),
    'gkids.com':re.compile(r'https://gkids\.com/films/howls-moving-castle/'),
    'thespastudios.com':re.compile(r'https://thespastudios\.com/en/our-work-klaus'),
    'www.tv-tokyo.co.jp': re.compile(r'https://www\.tv-tokyo\.co\.jp/anime/boruto/chara/'),
    'frieren-anime.jp': re.compile(r'https://frieren-anime\.jp/character/chara_group1/1-1/'),
    'haikyu.jp':re.compile(r'https://haikyu\.jp/movie/mv2024/movie-special/movie-actionvis/'),
    'swebtoon-phinf.pstatic.net':re.compile(r'https://www\.webtoons\.com/zh-hant/local/[a-z0-9-]+/list\?title_no=[0-9]+'),
    'piapro.net':re.compile(r'https://piapro\.net/intl/en_character\.html'),
    'cmsapi-frontend.naruto-official.com':re.compile(r'https://naruto-official\.com/en/news/[0-9]{2}_[0-9]+'),
    'www.smashbros.com': re.compile(r'https://www\.smashbros\.com/en_US/fighter/[0-9]+\.html'),
    'cdn.shopify.com': re.compile(r'https://petethecat\.com/pages/bio'),
    'burst.beyblade.com': re.compile(r'https://burst\.beyblade\.com/characters/[a-z0-9-]+/'),
    'www.marvelrivals.com': re.compile(r'https://www\.marvelrivals\.com/heroes/(?:0arjd4dso01gy/)?index\.html'),
}
IMAGE=re.compile(r'https://(?:zukan\.pokemon\.co\.jp/zukan-api/up/images/index/[a-f0-9]{32}\.png|'
                 r'www\.southparkshop\.com/cdn/shop/files/ShopBy_(?:Cartman|Stan)-FINAL\.png\?v=[0-9]{10}&width=420|'
                 r'www\.paramountplus\.com/sneak-peak/wp-content/uploads/2024/07/DoraTheExplorer_S7_Nordics_Thumb_NO_LOGO_16\.9_1920x1080_NB_122120\.jpg|'
                 r'kasaneteto\.jp/assets/images/about/profile/img_about_profile\.png|'
                 r'www\.tv-tokyo\.co\.jp/anime/boruto/images/sp/chara/img_chara17\.png|'
                 r'frieren-anime\.jp/wp-content/uploads/2023/08/chara01_full1\.png|'
                 r'haikyu\.jp/c/themes/h/assets/img/movie/special/actionvis/01_[0-9]{2}\.jpg|'
                 r'thespastudios\.com/en/images/our-work/klaus/gallery/klaus_0[1-6]\.jpg|'
                 r'gkids\.com/wp-content/uploads/2024/05/HOWLS_HowlsMovingCastle_KeyStill_5\.jpg|'
                 r'ddlc\.plus/cdn-cgi/image/format=auto/https://cdn\.prod\.website-files\.com/61166a7cfab35c1054c77494/[a-f0-9]{24}_(?:Monika|Sayori|Yuri|Natsuki)-hc-724\.png|'
                 r'swebtoon-phinf\.pstatic\.net/[0-9]{8}_[0-9]+/[a-zA-Z0-9_]+/[a-zA-Z0-9_]+\.(?:jpg|png)\?type=crop540_540|piapro\.net/intl/images/ch_img_[a-z0-9_]+\.png|'
                 r'cmsapi-frontend\.naruto-official\.com/site/api/naruto/Image/get\?path=/naruto/jp/news/[0-9]{4}/[0-9]{2}/[0-9]{2}/[a-zA-Z0-9]+/[\w-]+\.(?:png|jpg)|'
                 r'www\.smashbros\.com/assets_v2/img/fighter/[a-z0-9_]+/main[0-9]*\.png|'
                 r'cdn\.shopify\.com/s/files/1/2715/7740/files/[a-zA-Z0-9_-]+_480x480\.jpg\?v=[0-9]+|'
                 r'memestand\.com/images/[a-z0-9-]+\.jpg|i\.ytimg\.com/vi/[A-Za-z0-9_-]{11}/hqdefault\.jpg|i\.kym-cdn\.com/entries/icons/(?:facebook|original)/[0-9/]+/[\w.-]+\.(?:jpg|png)|i\.imgflip\.com/[a-z0-9]+\.(?:jpg|png)|'
                 r'burst\.beyblade\.com/wp-content/uploads/[0-9]{4}/[0-9]{2}/[\w-]+\.(?:jpg|png)|'
                 r'www\.marvelrivals\.com/pc/gw/[0-9]+/img/heroes/[a-z0-9]+/card-image_[0-9a-f]+\.png)')
VIDEO=re.compile(r'https://www\.tiktok\.com/embed/v2/[0-9]{15,24}')


def normalize(text):
    """只合并大小写和空白，避免拼写相似即合并身份。"""
    return ' '.join(unicodedata.normalize('NFKC',text).casefold().split())


def digest(value):
    """稳定绑定观察和审核证据。"""
    return sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def events(data,end):
    """保留公开原始位置、日期、出处及经验证的媒体地址。"""
    start=str(end-timedelta(days=6))
    paid={u for p in data.values() for u in p.get('paid_videos',[])}
    for key,page in sorted(data.items()):
        if not start<=page['day']<=str(end) or page['board'] not in BOARDS:
            continue
        rows=page.get('rows',[])
        for rank,title,_ in rows:
            url=page.get('videos',{}).get(str(rank),'')
            yield dict(board=page['board'],date=page['day'],rank=rank,total=len(rows),
                       title=title,url=source(key,page),video=url if VIDEO.fullmatch(url) else '',
                       disclosed=url in paid or bool(AD.search(title)))


def discover(data,entries,end):
    """无需已有档案，另发现跨日重复短语和没有角色名的视频。"""
    entries=list(entries)
    names=index_names(entries)
    groups=defaultdict(list)
    matched={((e.details or {}).get('visual_match') or {}).get('video') for e in entries if getattr(e,'details',None)}
    for ev in events(data,end):
        video=ev['video']
        if not ev['disclosed'] and video not in matched and not identify(ev['title'],names):
            groups[(video, '' if video else normalize(ev['title']))].append(ev)
    out=[]
    for (video,title),items in groups.items():
        if video:
            title=normalize(items[0]['title'])
        dates=len({x['date'] for x in items})
        platforms=len({x['board'].split('/')[0] for x in items})
        kind='video' if video else 'cue' if CUES.search(title) else 'repeat'
        if kind=='repeat' and (dates<2 and platforms<2 or len(title.split())<2):
            # 覆盖无空格的热标签与单日爆发。待查词只进入本机队列。
            if not any(e['board'] in ('threads','tiktok/hashtags') or e['board'].startswith('x/') for e in items):
                continue
            kind='topic'
        out.append(dict(id=digest(items),title=title,kind=kind,days=dates,platforms=platforms,
                        events=items,best=min(x['rank'] for x in items)))
    return sorted(out,key=lambda r:(r['kind']!='cue',-r['platforms'],-r['days'],r['best'],r['title']))


CN_CUE=re.compile('表情包|手绘|卡通|动漫|动画|吉祥物|二创|同人|角色|手抄报|技能|游戏|手书|漫画|图标|建模|玩梗|番剧|手办|联动')
CN_PAID=re.compile('带货|折扣码|优惠券|直播间|下单|商品链接|赞助|商业合作|广告推广|付费合作|有偿推广|购买链接|官方商城')


def chinese_packets(data,entries,end):
    """发现跨日或跨平台的新题及单日创作线索。未经核图的题名只进入私有队列。"""
    from .social import aliases,matches,BOARDS as boards,ROOT
    start=str(end-timedelta(days=6))
    known=aliases(entries)
    groups=defaultdict(list)
    for key,page in sorted(data.items()):
        board=page['board']
        day=page['day']
        rows=page.get('rows') or []
        if (not start<=day<=str(end) or board not in boards or key!=board+'/'+day
                or [r[0] for r in rows]!=list(range(1,len(rows)+1))):
            continue
        for n,title,_ in rows:
            if not title or matches(title,known) or AD.search(title) or CN_PAID.search(title):
                continue
            groups[normalize(title)].append(dict(board='zh/'+board,date=day,rank=n,total=len(rows),
                    title=title,url=ROOT+key+'/',video='',disclosed=False))
    packets=[]
    for title,items in groups.items():
        days=len({x['date'] for x in items})
        platforms=len({x['board'].split('/')[1] for x in items})
        if not CN_CUE.search(title) and days<2 and platforms<2:
            continue
        packets.append(dict(id=digest(items),title=title,kind='zh-topic',days=days,platforms=platforms,
                            events=items,best=min(x['rank'] for x in items)))
    return sorted(packets,key=lambda p:(not bool(CN_CUE.search(p['title'])),-p['platforms'],-p['days'],p['best']))


def scan(folder,end=None):
    """每日生成私有核图队列，滚动窗口以外的旧回执单独留存。"""
    end=end or datetime.now(timezone.utc).date()-timedelta(days=1)
    path=Path(folder)/'english-days.json'
    data=json.loads(path.read_text()) if path.exists() else {}
    entries=Entry.query.filter(Entry.status.in_(['basic','published'])).all()
    out=discover(data,entries,end)
    cn=Path(folder)/'social-days.json'
    if cn.exists():
        out.extend(chinese_packets(json.loads(cn.read_text()),entries,end))
    from .observations import recent_posts
    seen={entry.slug for entry in entries}
    for post in recent_posts(folder,end):
        if post['slug'] in seen:
            continue
        seen.add(post['slug'])
        ev=dict(board='meta',platform={'tiktok':'TikTok','x':'X'}.get(post['platform'],post['platform'].title()),date=post['timestamp'][:10],
                rank=None,title=post['slug'],url=post['url'],disclosed=False,video='',
                slug=post['slug'],proof=digest(post['frames']))
        out.append(dict(id=digest([ev]),title=post['slug'],kind='visual-post',days=1,
                        platforms=1,best=None,events=[ev]))
    week=recent(folder,end)
    origins={(e.details or {}).get('intake_origin') for e in entries}
    for row in week.get('rows',[]):
        if not row['post'] or row['post'] in origins or not row['image'] or AD.search(row['title']):
            continue
        event=dict(board='weekly',date=week['end'],start=week['start'],rank=row['rank'],total=len(week['rows']),
                   title=row['title'],url=row['page'],video=row['video'],disclosed=False,post=row['post'],image=row['image'])
        out.append(dict(id=digest([event]),title=normalize(row['title']),kind='video' if row['video'] else 'weekly',
                        days=1,platforms=1,best=row['rank'],events=[event]))
    return sorted(out,key=lambda row:(row['events'][0]['board']!='weekly',row['kind']=='topic'))


def verify_card(card,packet,fetch=_bounded_get):
    """禁止模型直写。核身份、独立出处、原图摘要及安全标记。"""
    if not packet or digest(packet['events'])!=packet['id'] or packet['id']!=card.get('id') or card.get('decision')!='verified':
        raise ValueError('stale')
    if any(card.get(k) is not True for k in ('viewed','safe','independent','identity_verified')) or card.get('real_person') is not False:
        raise ValueError('review')
    if any(card.get(k) for k in ('product','paid_label')):
        raise ValueError('promotion')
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
    event=packet['events'][0]
    if event['board']=='weekly' or WEEK_IMAGE.fullmatch(src):
        if (event['board']!='weekly' or card['kind']!='template' or not WEEK_PAGE.fullmatch(card['page'])
                or not WEEK_IMAGE.fullmatch(src) or src!=event['image'] or card['page']!=event['url']
                or card['origin']!=event['post'] or card.get('screened') is not True or not card.get('usage')):
            raise ValueError('weekly identity')
        raw_page,mime=fetch(card['page'],1500000)
        if mime!='text/html' or urlsplit(src).path.encode() not in raw_page or card['origin'].encode() not in raw_page:
            raise ValueError('weekly source')
    publisher=PUBLISHERS.get(urlsplit(src).hostname)
    if publisher:
        if card['kind']!='character' or not publisher.fullmatch(card['page']):
            raise ValueError('publisher')
        # 部分出品方的页面只在审核工作站可读。此时须提供与预审摘要完全一致的公开图片标签，
        # 仍重新匹配图片标签、匹配原图链接并在线核对每个原图字节。审核回执不保存页面内容。
        path=urlsplit(src).path
        pins={
            'haikyu.jp':'16b1c6a6b225d9ac7db1d2d504fa9e619840a8c055ab0f3c121a8ea300224584',
            'frieren-anime.jp':'776f4e5967ad9420c36e3ce63800a695559e70431332265dd84cbee06d3c8f28',
        }
        if urlsplit(src).hostname in pins and card.get('verified_img_tag'):
            import base64
            html=base64.b64decode(card['verified_img_tag'],validate=True)
            if sha256(html).hexdigest()!=pins[urlsplit(src).hostname]:
                raise ValueError('publisher snapshot changed')
            mime='text/html'
        else:
            html,mime=fetch(card['page'],4_000_000)
        linked=path.encode() in html
        if urlsplit(src).hostname=='www.tv-tokyo.co.jp':
            linked=b'src="../images/sp/chara/img_chara17.png"' in html
        if urlsplit(src).hostname=='www.marvelrivals.com' and '/heroes/0arjd4dso01gy/' in card['page']:
            if '/img/heroes/0arjd4dso01gy/' not in path:
                raise ValueError('different character')
        if urlsplit(src).hostname=='zukan.pokemon.co.jp':
            # 图鉴也会列出进化形态，只接受当前详情卡的主图。
            linked=(f'<img src="{src}" class="img" alt="').encode() in html
        if urlsplit(src).hostname=='www.southparkshop.com':
            linked=src.removeprefix('https:') in unescape(html.decode())
        if urlsplit(src).hostname=='cmsapi-frontend.naruto-official.com':
            from urllib.parse import unquote
            linked=src in unquote(unescape(html.decode()))
        if urlsplit(src).hostname=='piapro.net':
            linked=('src="'+path.removeprefix('/intl/')+'"').encode() in html or path.encode() in html
        if urlsplit(src).hostname in ('cdn.shopify.com','swebtoon-phinf.pstatic.net'):
            linked=src in unescape(html.decode())
        if not linked and urlsplit(src).hostname=='www.marvelrivals.com':
            # 角色卡使用相对目录，版本路径必须由该页引用的同一角色资源佐证。
            directory,name=path.rsplit('/',1)
            relative='../img/heroes/'+directory.rsplit('/',1)[1]+'/'+name
            linked=(directory+'/').encode() in html and ('src="'+relative+'"').encode() in html
        if mime!='text/html' or not linked:
            raise ValueError('unlinked artwork')
    raw,mime=fetch(src,4_000_000)
    if sha256(raw).hexdigest()!=card['sha256'] or mime not in ('image/png','image/jpeg','image/webp'):
        raise ValueError('image changed')
    with Image.open(BytesIO(raw)) as im:
        if im.width*im.height>18000000 or min(im.size)<120:
            raise ValueError('dimensions')
        size=im.size
        im.verify()
    return size


def validate_frames(card,packet):
    """检查不同时间点的独立证据，只接受原榜的同一视频，禁止用文件名或单张封面代替。"""
    url=card.get('video','')
    frames=card.get('frames',[])
    if (packet['kind']!='video' or not VIDEO.fullmatch(url)
            or any(e['video']!=url or e['disclosed'] for e in packet['events'])
            or not isinstance(frames,list) or not 2<=len(frames)<=5):
        raise ValueError('video evidence')
    stamps=set()
    hashes=set()
    for item in frames:
        if not isinstance(item,dict) or type(item.get('time')) not in (int,float) or not 0<=item['time']<=3600:
            raise ValueError('timestamp')
        if not re.fullmatch('[a-f0-9]{64}',item.get('sha256','')):
            raise ValueError('frame hash')
        stamps.add(item['time'])
        hashes.add(item['sha256'])
    if len(stamps)!=len(frames) or len(hashes)!=len(frames):
        raise ValueError('duplicate frame')
    return url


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
    photo=[]
    def inspected(url,limit):
        """复用刚核对的原图生成站内找图索引，不增加对外请求。"""
        raw,mime=fetch(url,limit)
        if url==card['image']:
            photo.append(raw)
        return raw,mime
    w,h=verify_card(card,packet,inspected)
    ev=packet['events'][0] if packet['kind']=='visual-post' else max(packet['events'],key=lambda x:((1+x['total']-x['rank'])/x['total'],x['date']))
    hero=dict(src=card['image'],url=card['page'],credit=card['credit'],alt=card['names'],
              origin='publisher' if urlsplit(card['image']).hostname in PUBLISHERS else 'template',
              framing='wide' if w>h else 'tall',width=w,height=h,reviewed_media_sha256=card['sha256'])
    if hero['origin']=='publisher':
        hero['original_url']=card['image']
    if ev['board']=='meta':
        if (packet['kind']!='visual-post' or hero['origin']!='publisher' or card['origin']!=ev['url']
                or card['slug']!=ev['slug'] or card.get('screened') is not True or card.get('product') is not False
                or card.get('visual_identity_confirmed') is not True or card.get('paid_label') is not False):
            raise ValueError('unverified post')
        label=ev['platform']
    elif ev['board'].startswith('zh/'):
        from .social import BOARDS as boards, norm
        label=boards[ev['board'][3:]]
        if (packet['kind']!='zh-topic' or hero['origin']!='publisher' or card['origin']!=card['page']
                or card.get('screened') is not True or card.get('product') is not False
                or card.get('visual_identity_confirmed') is not True or card.get('paid_label') is not False
                or len(norm(card['names']['zh']))<2 or norm(card['names']['zh']) not in norm(ev['title'])
                or CN_PAID.search(ev['title']) or AD.search(ev['title'])):
            raise ValueError('unverified Chinese observation')
    else:
        label='MemeStand' if ev['board']=='weekly' else BOARDS[ev['board']]
    details=dict(intake_id=packet['id'],intake_origin=card['origin'],scout_id='intake:'+packet['id'],
                 catalog_hero=hero,depicts_real_people=False,allow_ai=False,allow_remix=False,allow_story=False,
                 discovery={**ev,'title':label+' · '+(card['names']['en'] if ev['board'] in ('weekly','meta') else ev['title'])})
    if packet['kind']=='video':
        url=validate_frames(card,packet)
        if (card.get('paid_label') is not False or card.get('product') is not False or
                card.get('blind_match') is not True or card.get('screened') is not True):
            raise ValueError('video review')
        details['visual_match']=dict(video=url,sha256=card['frames'][0]['sha256'])
    elif ev['board'] not in ('weekly','meta') and not ev['board'].startswith('zh/') and not identify(ev['title'],index_names([Entry(slug=card['slug'],names=card['names'])])):
        raise ValueError('title mismatch')
    sources=[dict(url=card['origin'],title=card['version']),dict(url=card['evidence'],title=urlsplit(card['evidence']).hostname),
             dict(url=ev['url'],title=ev['title'])]
    if ev['board']=='meta':
        sources[-1]=dict(url=card['page'],title=card['credit'])
    db.session.add(Entry(slug=card['slug'],kind=card['kind'],status='basic',names=card['names'],
                         summaries=card['summaries'],details=details,sources=sources))
    db.session.flush()
    from .similarity import enroll_verified
    enroll_verified(card['slug'],card['image'],card['sha256'],photo[0])
    return 'new'


def review(folder,cards=(),end=None):
    """本地独占回执，逐项事务处理，失败不覆盖已有档案或阻断下一项。"""
    path=Path(folder)/'intake.json'
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        state=json.loads(path.read_text()) if path.exists() else {}
        skipped={c['video'] for c in state.values() if c['decision']=='excluded' and c.get('video')
                 and (c.get('packet') or {}).get('kind')=='video'}
        queue={p['id']:p for p in scan(folder,end)
               if p['kind']!='video' or p['events'][0]['video'] not in skipped}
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
                    if queue[ident]['kind']=='video' and c['decision']=='excluded':
                        url=validate_frames(c,queue[ident])
                        if c.get('paid_label') is True:
                            from .social import mark_paid_videos
                            mark_paid_videos(folder,[url])
                    status=c['decision']
                else:
                    raise ValueError('decision')
                db.session.commit()
                state[ident]=dict({k:v for k,v in c.items() if k!='verified_img_tag'},packet=queue[ident],checked=datetime.now(timezone.utc).isoformat())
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
@click.option('--end',type=click.DateTime(formats=['%Y-%m-%d']))
@with_appcontext
def intake_command(apply,end):
    """输出发现队列或消费来自本地核验端的批量回执。"""
    if end:
        end=end.date()
        if not 1<=(datetime.now(timezone.utc).date()-end).days<=35:
            raise click.ClickException('outside stored days')
    cards=json.loads(sys.stdin.read(400000)) if apply else []
    if not isinstance(cards,list) or len(cards)>200 or sum(x['decision']=='verified' for x in cards)>12:
        raise click.ClickException('batch')
    click.echo(json.dumps(review(current_app.config['DATA_DIR'],cards,end),ensure_ascii=False))
