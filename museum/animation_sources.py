"""从公开动画社区按固定题材获取作品候选。发现清单、追溯作品和角色核验分开保存。"""
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
import json
from hashlib import sha256
import re
from urllib.parse import urlencode, urlsplit

import requests

YT = 'https://www.youtube.com'
YID = re.compile(r'[A-Za-z0-9_-]{11}')
CID = re.compile(r'UC[A-Za-z0-9_-]{22}')
REDDIT = ('IndieAnimation', 'animation', 'OriginalCharacter', 'AnimatedShorts', 'webcomics')
TOPICS = {
    'pilot': '#indieanimation pilot',
    'indie': '#indieanimation',
    'animatic': '#animatic #oc',
    'oc': '#ocanimation',
    'animation-meme': 'original animation meme',
    'short': 'original animated short film',
    'series': 'independent cartoon series episode',
    'jp': '自主制作アニメ',
    'cn': '原创动画 原创角色',
    'es': 'animación independiente cortometraje',
    'pt': 'animação independente personagem original',
    'fr': 'animation indépendante court métrage',
    'kr': '자작 애니메이션 오리지널 캐릭터',
}
ARCHIVE = ('indieanimation', 'originalanimation', 'ocanimation', 'indiecartoon',
           'animationmeme', 'animatedshortfilm', '自主制作アニメ', '原创动画')
MAX_DOCUMENT = 5_000_000
DISCLOSURE = re.compile(r'\b(?:sponsored|affiliate|paid partnership|commissions? open|discount code|'
                        r'use code|buy now|shop now|merch available|paid promotion)\b|购买|广告|業配', re.I)


def routes(end: date):
    """入口只取日期，限定类别。常青目录不冒充当周新作。"""
    span = f' after:{end-timedelta(days=7)} before:{end+timedelta(days=1)}'
    result = {'week-'+key: YT+'/results?'+urlencode({'search_query': topic+span, 'hl': 'en'})
              for key, topic in TOPICS.items()}
    for i, topic in enumerate(ARCHIVE):
        for mode in ('videos', 'shorts'):
            suffix = '/shorts' if mode == 'shorts' else ''
            result[f'catalog-{mode}-{i}'] = f'{YT}/hashtag/{topic}{suffix}?hl=en'
    for topic in REDDIT:
        result['reddit-'+topic.lower()] = 'https://redlisten.com/r/'+topic.lower()
    return result


def watch(code):
    """只生成标准作品页，外部输入不能改变主机或附加参数。"""
    if not isinstance(code, str) or not YID.fullmatch(code):
        raise ValueError('video_id')
    return f'{YT}/watch?v={code}'


def still(code):
    """仅将公开封面作为带来源的参考画面，另行核查视频内容。"""
    watch(code)
    return f'https://i.ytimg.com/vi/{code}/hqdefault.jpg'


def document(url):
    """访问固定的公开 HTML，在大小限制内读取。不跟随登录或跨站重定向。"""
    if urlsplit(url).netloc not in ('www.youtube.com', 'redlisten.com') or not url.startswith('https://'):
        raise ValueError('host')
    with requests.get(url, stream=True, allow_redirects=False, timeout=(6, 15)) as page:
        if page.status_code != 200:
            raise ValueError('http_'+str(page.status_code))
        if not page.headers.get('content-type', '').startswith('text/html'):
            raise ValueError('content_type')
        raw = bytearray()
        for part in page.iter_content(65536):
            raw.extend(part)
            if len(raw) > MAX_DOCUMENT:
                raise ValueError('html_size')
    return raw.decode('utf-8', 'replace')


def _public_data(html, field):
    """仅在内存中解析公开作品卡和页面元数据，不保存整页或跟踪字段。"""
    m = re.search(r'(?:var |window\["|^)' + re.escape(field) + r'(?:"\])?\s*=\s*(\{)', html)
    if not m:
        raise ValueError('missing_metadata')
    return json.JSONDecoder().raw_decode(html, m.start(1))[0]


def _cards(obj):
    """按公开页面顺序提取作品卡片，跳过广告、列表和推荐频道。"""
    if isinstance(obj, list):
        for item in obj:
            yield from _cards(item)
    elif isinstance(obj, dict):
        for key, value in obj.items():
            if key in ('adSlotRenderer', 'promotedSparklesWebRenderer', 'displayAdRenderer',
                       'playlistRenderer', 'channelRenderer', 'searchPyvRenderer'):
                continue
            if key in ('videoRenderer', 'shortsLockupViewModel', 'reelItemRenderer', 'lockupViewModel'):
                if not isinstance(value, dict):
                    continue
                if key == 'shortsLockupViewModel':
                    code = value.get('entityId', '').removeprefix('shorts-shelf-item-')
                else:
                    code = value.get('videoId') or value.get('contentId')
                if isinstance(code, str) and YID.fullmatch(code):
                    yield code
            else:
                yield from _cards(value)


def listing(html):
    """发现阶段只返回去重后的公开作品编号，杜绝按角色名或作者筛选。"""
    data = _public_data(html, 'ytInitialData')
    return list(dict.fromkeys(_cards(data.get('contents', {}))))


class _CommunityLinks(HTMLParser):
    """只接收当前社区的原始讨论帖链接，拒绝跳转链接和跟踪参数。"""
    def __init__(self, community):
        """绑定入口的社区名。"""
        super().__init__()
        self.community = community
        self.links = {}

    def handle_starttag(self, tag, attrs):
        """提取有稳定编号的公开讨论链接。"""
        if tag != 'a':
            return
        url = dict(attrs).get('href') or ''
        m = re.fullmatch(r'https://www\.reddit\.com/r/([A-Za-z0-9_]+)/comments/([a-z0-9]{4,12})/(?:[A-Za-z0-9_-]*/)?', url)
        if m and m[1].lower() == self.community.lower():
            self.links.setdefault(m[2], url)


def community_links(html, community):
    """社区周榜只提供追查线索，标题、点赞和作者均需回原帖核对。"""
    reader = _CommunityLinks(community)
    reader.feed(html)
    reader.close()
    return list(reader.links.values())


def _number(value):
    """只接受非负整数，页面没给数时不能补零。"""
    if value is not None and re.fullmatch('[0-9]{1,15}', str(value)):
        return int(value)
    return None


def metadata(html, code):
    """绑定作品、频道、发布时间和互动量，拒绝错页、私密、占位及直播。"""
    url = watch(code)
    data = _public_data(html, 'ytInitialPlayerResponse')
    video = data.get('videoDetails', {})
    fields = data.get('microformat', {}).get('playerMicroformatRenderer', {})
    if data.get('playabilityStatus', {}).get('status') != 'OK':
        raise ValueError('not_public')
    if (video.get('videoId') != code or fields.get('externalVideoId') != code
            or fields.get('canonicalUrl') not in (url, YT+'/shorts/'+code)
            or video.get('isPrivate') is not False
            or video.get('isLiveContent') or video.get('isUpcoming')):
        raise ValueError('different_video')
    channel = video.get('channelId')
    if not CID.fullmatch(channel or '') or fields.get('externalChannelId') != channel:
        raise ValueError('different_channel')
    published = datetime.fromisoformat(fields.get('publishDate', '').replace('Z', '+00:00'))
    if not published.tzinfo:
        raise ValueError('missing_timezone')
    disclosure = bool(data.get('paidContentOverlay') or DISCLOSURE.search(
        video.get('title', '')+' '+video.get('shortDescription', '')))
    return dict(code=code, url=url, canonical=fields['canonicalUrl'], channel_id=channel, author=video.get('author', '')[:100],
                title=video.get('title', '')[:220], published=published.astimezone(timezone.utc).isoformat(),
                likes=_number(fields.get('likeCount')), views=_number(video.get('viewCount')),
                seconds=_number(video.get('lengthSeconds')), still_on_page=still(code) in html, disclosure=disclosure)


def inspect_post(record, end, fetch=document):
    """只对清单原帖取初始页，只有同编号、同频道、可见赞和时间齐全才计入实测。"""
    url = record['url']
    code = url.split('=')[-1]
    if watch(code) != url:
        raise ValueError('source')
    meta = metadata(fetch(url+'&hl=en'), code)
    post_date = date.fromisoformat(meta['published'][:10])
    week = end-timedelta(days=6) <= post_date <= end
    if meta['likes'] is None:
        status = 'missing_likes'
    elif meta['disclosure']:
        status = 'disclosure_or_selling'
    elif week:
        status = 'review_week' if meta['likes'] >= 1000 else 'under_1000'
    elif (post_date < end and meta['likes'] >= 1000
          and any(o['gateway'].startswith('catalog-') for o in record['origins'])):
        status = 'review_archive_separate'
    else:
        status = 'out_of_window'
    return dict(meta, seen=datetime.now(timezone.utc).isoformat(), week=week, status=status,
                gateway=record['origins'][0]['gateway'], error='')


def ranks(rows):
    """分母是同入口范围一周内有实际读数的全部原帖，筛角色前按赞降序并列排名。"""
    likes, out = {}, {}
    for row in rows:
        if not row.get('week') or type(row.get('likes')) is not int or row['likes'] < 0:
            continue
        if row['url'] in likes:
            raise ValueError('repeated_post')
        likes[row['url']] = row['likes']
    last, rank = None, None
    for i, (url, count) in enumerate(sorted(likes.items(), key=lambda item: -item[1]), 1):
        if count != last:
            rank, last = i, count
        out[url] = dict(rank=rank, total=len(likes), likes=count)
    return out


def frozen_sample(rows, collected):
    """排除未读和窗外项，公开榜单分母只存投稿地址摘要与原始点赞数，不传播被筛掉的内容。"""
    return dict(collected=date.fromisoformat(collected).isoformat(),
                posts={sha256(url.encode()).hexdigest(): ev['likes'] for url, ev in ranks(rows).items()})


def native_board(board):
    """从完整的 Newgrounds 周选原序列取得位置；不要将其换算成点赞数。"""
    if (board['board'] != 'Best of the Week' or board['gateway'] != 'https://www.newgrounds.com/portal'
            or board['period'] != 'platform' or len(board['rows']) != 15):
        raise ValueError('board_incomplete')
    positions = []
    for i, row in enumerate(board['rows'], 1):
        if (not re.fullmatch(r'https://www\.newgrounds\.com/portal/view/[0-9]{5,9}', row['url'])
                or type(row['position']) is not int or row['position'] != i):
            raise ValueError('board_order')
        positions.append(sha256(row['url'].encode()).hexdigest())
    if len(set(positions)) != len(positions):
        raise ValueError('board_duplicates')
    return dict(board=board['board'], url=board['gateway'], seen=date.fromisoformat(board['seen']).isoformat(),
                positions=positions)


def snapshot(end, *, per_feed=12, fetch=document):
    """先冻结各入口前 N 项与全部重叠来源，再单独核查。采集失败保留入口和失败原因。"""
    if type(per_feed) is not int or not 1 <= per_feed <= 40:
        raise ValueError('limit')
    rows, counts = {}, []
    for gate, url in routes(end).items():
        error = ''
        items = []
        try:
            html = fetch(url)
            if gate.startswith('reddit-'):
                items = community_links(html, gate[7:])
            else:
                items = [watch(code) for code in listing(html)]
            if not items:
                error = 'no_visible_cards'
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError) as exc:
            error = str(exc) if type(exc) is ValueError and re.fullmatch('[a-z0-9_]{2,40}', str(exc)) else 'fetch_failed'
        selected = items[:per_feed]
        for pos, link in enumerate(selected, 1):
            entry = rows.setdefault(link, dict(url=link, origins=[]))
            entry['origins'].append(dict(gateway=gate, position=pos))
        counts.append(dict(gateway=gate, source=url, visible=len(items), taken=len(selected), error=error))
    return dict(end=end.isoformat(), per_feed=per_feed, gateways=counts, rows=list(rows.values()))
