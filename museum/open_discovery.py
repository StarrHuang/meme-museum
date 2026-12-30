"""从公开类别榜和浏览器可见的热门结果发现原帖。发现时不读角色库和作者名单。"""
import argparse
from datetime import date, datetime, timedelta, timezone
from html import unescape
import json
import re
from urllib.parse import urlencode

from .organic import AD, page_bytes
from .meta_visuals import _observation_permalink

ROOT = 'https://virlo.ai'
INDEX = ROOT + '/trending/memes'
POST_LINK = re.compile(r'href="(/trends/[a-z0-9-]{2,130})"')
SCHEMA = re.compile(r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', re.S)
PROMO = re.compile(r'\b(?:affiliate|sponsored|commissions? open|ad|discount|sponsorship|pre.order|merch|shop now|buy now|partnered)\b|带货|广告|業配|商业合作|付费合作|プロモーション',re.I)


def community_gateways(end):
    """以创作社区常用的题材和创作形式发现无名角色，不接受人物或作者参数。"""
    span=f'since:{end-timedelta(days=6)} until:{end+timedelta(days=1)}'
    return {
        **{'instagram-'+topic:'https://www.instagram.com/explore/search/keyword/?q=%23'+topic
           for topic in ('originalcharacter','originalcharacters','ocart','ocanimation','indieanimation',
                         'animationloop','characterdesign','webcomic','stickerart')},
        **{'threads-'+code:'https://www.threads.com/search?'+urlencode(dict(q=topic,serp_type='default'))
           for code,topic in (('oc','original character'),('ocs','OC art'),('original','原創角色'),
                              ('originalcn','原创动画'),('ocjp','創作キャラ'),('indie','indie animation'),
                              ('stickersart','原創貼圖'),('shorts','自主制作アニメ'))},
        **{'x-'+code:'https://x.com/search?'+urlencode(dict(
            q=topic+' filter:media min_faves:1000 '+span,src='typed_query',f='top'))
           for code,topic in (('oc','(#originalcharacter OR #ocart OR #ocanimation)'),
                              ('indie','(#indieanimation OR #animationloop OR #webcomic)'),
                              ('ocjp','(#創作キャラ OR #自主制作アニメ OR #オリジナルイラスト)'))},
        **{'tiktok-'+topic:'https://www.tiktok.com/search?'+urlencode(dict(q='#'+topic))
           for topic in ('ocanimation','indieanimation','originalcharacter','animationloop')},
    }


def social_extensions():
    """已对照的通用社区。顺序决定重复帖的首次来源，不追随特定人物或创作者。"""
    return {
        **{'threads-'+code: 'https://www.threads.com/search?'+urlencode(dict(q=topic, serp_type='default'))
           for code, topic in (('anime', '動漫'), ('comicsearch', '漫畫'),
                               ('stickers', '表情包'), ('derivative', '二創'))},
        **{'instagram-'+topic: 'https://www.instagram.com/explore/search/keyword/?q=%23'+topic
           for topic in ('digitalart', 'fanart', 'memesdaily')},
    }


def social_gateways(end):
    """固定四站通用内容词、媒体分区和日期。先取完整结果，再以原帖时间裁到同一七天窗口。"""
    start = end - timedelta(days=6)
    span = f' since:{start} until:{end+timedelta(days=1)} -filter:replies'
    earliest = int(datetime.combine(start, datetime.min.time(), timezone.utc).timestamp())
    original = ('(#ocart OR #originalcharacter OR #ocanimation OR #indieanimation OR #animationmeme '
                'OR #自主制作アニメ OR #創作漫画 OR #原创动画 OR #animationloop OR #webcomic) '
                'filter:media min_faves:1000' + span)
    popular = ('(#meme OR #memes OR #fanart OR #comics OR #イラスト OR #二次創作 OR #表情包) '
               'filter:images min_faves:10000' + span)
    return {
        'x-top': 'https://x.com/search?' + urlencode(dict(q=original, src='typed_query', f='top')),
        'x-popular': 'https://x.com/search?' + urlencode(dict(q=popular, src='typed_query')),
        'x-latest': 'https://x.com/search?' + urlencode(dict(q=popular, src='typed_query', f='live')),
        **{'tiktok-'+key: 'https://www.tiktok.com/search'+path+'?'+urlencode(dict(q=topic))
           for key, topic, path in (('top', 'animation meme', ''), ('videos', 'animation meme', '/video'),
                                    ('oc', 'original character animation', '/video'),
                                    ('oc-top', 'original character animation', ''))},
        **{'instagram-'+key: 'https://www.instagram.com/explore/search/keyword/?q=%23'+key
           for key in ('animationmeme', 'originalcharacter', 'originalcharacterart',
                       'originalcharacterdesign', 'webcomic')},
        **{'threads-'+key: 'https://www.threads.com/search?'+urlencode(dict(
            q=topic, serp_type='default', **(dict(lookback_min_unixtime=earliest, media_type=media)
                                             if media else {})))
           for key, topic, media in (('original', 'original character', ''), ('tw', '梗圖', ''),
                                     ('jpcomic', '創作漫画', ''), ('animation', 'animation meme', ''),
                                     ('weekvideo', 'animation meme', 'video'), ('jpimage', 'イラスト', 'image'),
                                     ('fanimage', 'fanart', 'image'), ('memeimage', 'meme', 'image'))},
        # 已发布的日期永远只重放当期入口，后续来源不能重写历史名次。
        **(social_extensions() if end >= date(2026, 12, 30) else {}),
    }


def gateways(end):
    """按日期生成固定类别入口。外部传参只接受日期，不注入对象名或账号。"""
    span=f'since:{end-timedelta(days=6)} until:{end+timedelta(days=1)}'
    extensions = social_extensions()
    return {
        **{key.replace('-', '-sample-', 1): value for key, value in social_gateways(end).items()
           if key not in extensions},
        **community_gateways(end),
        'instagram-animation':'https://www.instagram.com/explore/search/keyword/?q=%23animationmeme',
        'threads-fanart':'https://www.threads.com/search?q=fanart&serp_type=default',
        'threads-animation':'https://www.threads.com/search?q=animation%20meme&serp_type=default',
        'threads-comics':'https://www.threads.com/search/?q=%E6%BC%AB%E7%95%AB&serp_type=tags',
        'x-art':'https://x.com/search?'+urlencode(dict(q='(#fanart OR #イラスト) min_faves:5000 filter:images '+span,src='typed_query',f='top')),
        'x-animation':'https://x.com/search?'+urlencode(dict(q='filter:media min_faves:2000 (animation OR cartoon OR fanart) '+span,src='typed_query',f='top')),
        'tiktok-animation':'https://www.tiktok.com/search?q=animation%20meme',
        'tiktok-clips':'https://ttanon.com/discover/animation-meme-animation-trends',
        'tiktok-memes':'https://ttanon.com/discover/memeanimation',
        'tiktok-index':INDEX,
        'tiktok-month':ROOT+'/trends/'+end.strftime('%Y-%m'),
        'tiktok-artist':'https://ttanon.com/discover/artist-animation',
        'x-comics':'https://x.com/search?'+urlencode(dict(q='(meme OR comics) filter:images min_faves:5000 '+span,src='typed_query',f='top')),
        **{'instagram-'+topic:'https://www.instagram.com/explore/search/keyword/?q=%23'+topic
           for topic in ('animememes','animeart','cartoonmemes','memesdaily','fanart','digitalart','kawaiidrawing')},
        'instagram-animationvideo':'https://www.instagram.com/explore/search/keyword/?q=%23animation',
        **{'threads-'+code:'https://www.threads.com/search?'+urlencode(dict(q=topic,serp_type='default'))
           for code,topic in (('comicsearch','漫畫'),('anime','動漫'),('jp','イラスト'),('illustration','插畫'),
                              ('stickers','表情包'),('tw','梗圖'),('animate','動畫'),('animeart','anime art'),
                              ('cartoon','cartoon'),('meme','meme'),('artist','絵描きさんと繋がりたい'),('derivative','二創'))},
    }


def stamp(platform,shortcode):
    """读取原帖编号编码的创建时刻，仅供窗口复核，日期冲突留待单查。"""
    number=int(shortcode)
    if platform=='x':
        return datetime.fromtimestamp(((number>>22)+1288834974657)/1000,timezone.utc)
    if platform=='tiktok':
        return datetime.fromtimestamp(number>>32,timezone.utc)
    raise ValueError('unsupported identifier')


def same_week(dt,end):
    """按 UTC 核准起止日。"""
    return dt.tzinfo is not None and end-timedelta(days=6)<=dt.astimezone(timezone.utc).date()<=end


def read_examples(body, source, end):
    """只解析公开页面中署明时间及原帖 URL 的视频，不访问缩略图或任意二级链接。"""
    for block in SCHEMA.findall(body):
        try:
            graph=json.loads(block)
        except ValueError:
            continue
        if not isinstance(graph,dict) or not isinstance(graph.get('@graph'),list):
            continue
        for item in graph.get('@graph',[]):
            if not isinstance(item,dict) or item.get('@type')!='ItemList' or not isinstance(item.get('itemListElement'),list):
                continue
            for slot in item.get('itemListElement',[]):
                if not isinstance(slot,dict):
                    continue
                obj=slot.get('item',{})
                if not isinstance(obj,dict) or obj.get('@type')!='VideoObject':
                    continue
                link=_observation_permalink(obj.get('url'))
                if not link or link[0]!='tiktok':
                    continue
                platform,code,url=link
                try:
                    dt=datetime.fromisoformat(str(obj.get('uploadDate')).replace('Z','+00:00'))
                    if not same_week(dt,end) or abs((dt-stamp(platform,code)).total_seconds())>120:
                        continue
                except (ValueError,OverflowError,OSError):
                    continue
                title=unescape(str(obj.get('name','')))
                if PROMO.search(title) or AD.search(title):
                    continue
                metric=obj.get('interactionStatistic')
                views=None
                if isinstance(metric,dict) and metric.get('interactionType')=={'@type':'WatchAction'}:
                    raw=metric.get('userInteractionCount')
                    if type(raw) is int and raw>=0:
                        views=raw
                yield dict(id=code,platform=platform,permalink=url,date=dt.isoformat(),source=source,
                           views=views,status='unreviewed',events=[dict(video='https://www.tiktok.com/embed/v2/'+code)])


def discover(end,fetch=page_bytes,limit=12,monthly=False):
    """自动合并按月归档和本周热门目录，按原帖编号去重并保留异常。"""
    rows={}
    errors=[]
    scanned=[]
    def read(url):
        """隔离每个入口失败，不把失败当作热度为零。"""
        try:
            b=fetch(url)
            return b.decode('utf-8')
        except Exception as exc:
            errors.append({'url':url,'error':type(exc).__name__})
            return ''
    indexes=[INDEX]
    if monthly:
        for day in (end,end-timedelta(days=6)):
            index=ROOT+'/trends/'+day.strftime('%Y-%m')
            if index not in indexes:
                indexes.append(index)
    paths={}
    for index in indexes:
        found=POST_LINK.findall(read(index))
        if not found and not any(e['url']==index for e in errors):
            errors.append(dict(url=index,error='no category links'))
        for path in found:
            paths.setdefault(path,index)
    for path,index in list(paths.items())[:min(160 if monthly else 12,max(0,limit))]:
        url=ROOT+path
        scanned.append(url)
        for entry in read_examples(read(url),url,end):
            rows.setdefault(entry['id'],dict(entry,index=index))
    return dict(end=str(end),gateways=gateways(end),scanned=scanned,errors=errors,
                pending=sorted(rows.values(),key=lambda r:(r['views'] is None,-(r['views'] or 0),r['id'])),ranking=None)



def count_value(value):
    """公开互动数只在同平台内比较，保留显示精度和缺失。"""
    if value is None:
        return None
    text=str(value).strip().upper()
    m=re.fullmatch(r'((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]{1,3})?)\s*([KMB]?)',text)
    if not m or len(text)>22:
        raise ValueError('metric')
    from decimal import Decimal
    return int(Decimal(m[1].replace(',',''))*{'':1,'K':1000,'M':1000000,'B':1000000000}[m[2]])


def check_source(row,item,end):
    """只接纳通用入口、有独立视觉回执及可见互动量的非定向发现。"""
    gateway=row.get('gateway')
    if (not isinstance(gateway,str) or gateway not in gateways(end) or gateway.split('-')[0]!=item['platform']
            or row.get('preselected') is not False or row.get('blind_match') is not True
            or row.get('disclosure_checked') is not True
            or not isinstance(row.get('query_sha256'),str) or not re.fullmatch('[0-9a-f]{64}',row['query_sha256'])
            or PROMO.search(str(row.get('caption',''))) or AD.search(str(row.get('caption','')))):
        raise ValueError('unverified discovery route')
    likes=count_value(item['metrics'].get('likes'))
    if likes is None or likes<1000:
        raise ValueError('insufficient public engagement')
    return dict(gateway=gateway,query_sha256=row['query_sha256'])


def shortlist(rows,end,limit=12):
    """从人工可见搜索结果按平台、原帖编号去重。先排推广及真人，后按点赞取样。"""
    pools={k:{} for k in ('instagram','threads','tiktok','x')}
    allowed=gateways(end)
    blocked=set()
    for row in rows:
        if not isinstance(row,dict):
            continue
        gateway=row.get('gateway')
        link=_observation_permalink(row.get('permalink'))
        if not link or not isinstance(gateway,str) or gateway not in allowed or gateway.split('-')[0]!=link[0]:
            continue
        platform,code,url=link
        key=(platform,code)
        caption=str(row.get('caption',''))
        if any(row.get(f) is not False for f in ('disclosed','real_person','promotion','product','preselected')) or AD.search(caption) or PROMO.search(caption):
            blocked.add(key)
            continue
        try:
            dt=datetime.fromisoformat(str(row.get('date')).replace('Z','+00:00'))
            if not same_week(dt,end):
                continue
            if platform in ('tiktok','x') and abs((dt-stamp(platform,code)).total_seconds())>120:
                continue
            metric='Like' if platform=='threads' else 'likes'
            value=count_value(row.get(metric))
        except (ValueError,OverflowError,OSError):
            continue
        if value is None:
            continue
        pools[platform].setdefault(code,dict(gateway=gateway,permalink=url,platform=platform,code=code,
            date=dt.astimezone(timezone.utc).isoformat(),likes=str(row[metric]),status='pending_visual_review'))
    selected=[]
    for platform,pool in pools.items():
        valid=[v for k,v in pool.items() if (platform,k) not in blocked]
        selected.extend(sorted(valid,key=lambda r:(-count_value(r['likes']),r['code']))[:min(50,max(0,limit))])
    return dict(pending=selected,ranking=None)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--end',type=date.fromisoformat,required=True)
    parser.add_argument('--limit',type=int,default=12)
    parser.add_argument('--monthly',action='store_true',help='合并窗口内各月份的通用趋势目录，搭配 --limit 160')
    parser.add_argument('--communities',action='store_true',help='仅打印非定向社区入口，无网络调用')
    parser.add_argument('--visible',help='从浏览器可见原帖观察 JSON 中筛选，禁止使用预设账号或角色词')
    args=parser.parse_args()
    if args.communities:
        result=community_gateways(args.end)
    elif args.visible:
        with open(args.visible,encoding='utf-8') as source:
            result=shortlist(json.load(source),args.end,args.limit)
    else:
        result=discover(args.end,limit=args.limit,monthly=args.monthly)
    print(json.dumps(result,ensure_ascii=False))
