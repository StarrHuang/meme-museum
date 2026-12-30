"""按动画社区取公开原帖。仅保存可审查的归属、时间、计数和静态预览地址。"""
from collections import Counter
from datetime import datetime, timedelta, timezone
import re
import time
from urllib.parse import quote, unquote, urlsplit

import requests

QUERIES = ('animation', 'indie animation', 'original character')
FEED = re.compile(r'at://did:plc:[a-z2-7]{24}/app\.bsky\.feed\.generator/[A-Za-z0-9_.:-]{1,128}')
POST = re.compile(r'at://(did:plc:[a-z2-7]{24})/app\.bsky\.feed\.post/([a-z2-7]{13})')
COMMUNITY = re.compile(r'(?:indie ?anim(?:ation(?: \d+)?| network)|#indieanimationday posts|'
                       r'animation|art & animation|animated films|original character(?:s| art)?(?: 🌀)?)', re.I)
SKIP = re.compile(r'(?:sponsored|paid partnership|affiliate|discount code|merch drop|buy now|'
                  r'commission(?:s)?(?: are)? open|#ad\b|nsfw|18\+|gore|blood warning|'
                  r'\b(?:on sale|this sale|sale ends|porn)\b|patreon\.com|kickstarter|fundrais(?:e|ing)|限时折扣|广告|接稿)', re.I)


def _request(method, query):
    """固定公共 API、限响应字节数，不跟跳转，不保存游标及整页响应。"""
    if method not in ('feed.getFeed', 'feed.getPosts', 'feed.getAuthorFeed', 'unspecced.getPopularFeedGenerators'):
        raise ValueError('method')
    with requests.get('https://public.api.bsky.app/xrpc/app.bsky.'+method, params=query,
                      allow_redirects=False, stream=True, timeout=(5, 12)) as res:
        if res.status_code != 200:
            raise ValueError('http_'+str(res.status_code))
        if not res.headers.get('content-type', '').startswith('application/json'):
            raise ValueError('content_type')
        import json
        body = bytearray()
        for part in res.iter_content(65536):
            body.extend(part)
            if len(body) > 2_500_000:
                raise ValueError('size')
        return json.loads(body)


def _error(exc):
    """未知网络错误不记录可能带请求参数的错误文本。"""
    return str(exc) if type(exc) is ValueError and re.fullmatch('[a-z_0-9]{2,32}', str(exc)) else 'failed'


def find_feeds(request=_request):
    """发现入口只读三个通用题材。剔除角色名、个人号、成人及游戏专属社区。"""
    feeds, errors = {}, {}
    for term in QUERIES:
        try:
            result = request('unspecced.getPopularFeedGenerators', {'query': term, 'limit': 15})
            for row in result['feeds'][:15]:
                name = row.get('displayName', '').strip()
                uri = row.get('uri', '')
                if COMMUNITY.fullmatch(name) and FEED.fullmatch(uri) and not row.get('labels'):
                    feeds.setdefault(uri, name)
        except (ValueError, TypeError, KeyError, requests.RequestException) as exc:
            errors[term] = _error(exc)
    return {'feeds': feeds, 'errors': errors}


def _preview(value, did):
    """只接受明确属于该帖署名的公开静态缩略图，拒绝外链与引用卡片。"""
    if not isinstance(value, str) or len(value) > 400:
        return False
    author = '(?:'+did+'|'+quote(did, safe='')+')'
    return bool(re.fullmatch(r'https://(?:cdn\.bsky\.app/img/feed_thumbnail/plain/'+author+
                             r'/[a-z2-7]{30,90}(?:@(?:jpeg|png|webp))?|video\.bsky\.app/watch/'+author+
                             r'/[a-z2-7]{30,90}/thumbnail\.jpg)', value))


def _post(item, start, stop):
    """按原帖 URI 去重。赞为采集时累计数，日期按发帖时间换算成 UTC。"""
    post = item['post']
    uri = post['uri']
    key = POST.fullmatch(uri)
    if not key or key[1] != post['author']['did']:
        return None, 'unbound'
    data = post['record']
    if item.get('reason') or data.get('reply') or data.get('$type') != 'app.bsky.feed.post':
        return None, 'repost_or_reply'
    when = datetime.fromisoformat(data['createdAt'].replace('Z', '+00:00'))
    if when.tzinfo is None:
        return None, 'undated'
    if not start <= when < stop:
        return None, 'outside'
    if post.get('labels') or post['author'].get('labels') or data.get('labels'):
        return None, 'label'
    likes = post.get('likeCount')
    url = 'https://bsky.app/profile/'+key[1]+'/post/'+key[2]
    media = post.get('embed', {})
    if media.get('$type') == 'app.bsky.embed.recordWithMedia#view':
        media = media.get('media', {})
    preview = None
    if media.get('$type') == 'app.bsky.embed.images#view' and media.get('images'):
        preview = media['images'][0].get('thumb')
    elif media.get('$type') == 'app.bsky.embed.gallery#view' and media.get('items'):
        preview = media['items'][0].get('thumbnail')
    elif media.get('$type') == 'app.bsky.embed.video#view':
        preview = media.get('thumbnail')
    if type(likes) is not int or likes < 0:
        likes, status = None, 'missing_likes'
    elif SKIP.search(data.get('text', '')):
        status = 'ad_or_sensitive'
    elif likes < 1000:
        status = 'under_1000'
    elif not _preview(preview, key[1]):
        status = 'no_bound_preview'
    else:
        status = 'visual_review'
    row = dict(url=url, likes=likes, published=when.astimezone(timezone.utc).isoformat(), status=status)
    if status == 'visual_review':
        row['preview'] = preview
    return row, status


def preview_bytes(row, get=requests.get):
    """只读原帖绑定的静态预览，官方跳转必须保留署名、内容标识和文件名。"""
    rel = re.fullmatch(r'https://bsky\.app/profile/(did:plc:[a-z2-7]{24})/post/[a-z2-7]{13}', row['url'])
    url = row.get('preview')
    if not rel or row.get('status') != 'visual_review' or not _preview(url, rel[1]):
        raise ValueError('binding')
    for _ in range(2):
        with get(url, stream=True, allow_redirects=False, timeout=(5, 12)) as page:
            if page.status_code in (301, 302, 307, 308) and url.startswith('https://video.bsky.app/watch/'):
                allowed = 'https://video.cdn.bsky.app/hls/'+unquote(urlsplit(url).path[7:])
                if page.headers.get('Location') != allowed:
                    raise ValueError('redirect')
                url = allowed
                continue
            if page.status_code != 200 or page.headers.get('content-type', '').split(';')[0] not in (
                    'image/jpeg', 'image/png', 'image/webp'):
                raise ValueError('not_image')
            data = bytearray()
            for part in page.iter_content(65536):
                data.extend(part)
                if len(data) > 2_000_000:
                    raise ValueError('size')
            return bytes(data)
    raise ValueError('redirect')


def collect(end, feeds, *, pages=5, request=_request, delay=1.25):
    """按冻结目录逐页采集，每页最多 80 项。记录各社区覆盖和交集，保留首次观测。"""
    if not 1 <= pages <= 10 or len(feeds) > 45:
        raise ValueError('limit')
    stop = datetime.combine(end+timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
    start = stop-timedelta(days=7)
    rows, counts = {}, []
    for i, (uri, title) in enumerate(feeds.items()):
        if not FEED.fullmatch(uri) or not COMMUNITY.fullmatch(title):
            raise ValueError('feed')
        query, tally = {'feed': uri, 'limit': 80}, Counter()
        error, read, seen = '', 0, set()
        for _ in range(pages):
            try:
                time.sleep(delay)
                page = request('feed.getFeed', query)
                read += 1
                for item in page['feed'][:80]:
                    try:
                        row, label = _post(item, start, stop)
                    except (KeyError, TypeError, ValueError, AttributeError):
                        row, label = None, 'malformed'
                    tally[label] += 1
                    if row:
                        if row['url'] not in rows:
                            rows[row['url']] = dict(row, seen=datetime.now(timezone.utc).isoformat(), origins=[])
                        origins = rows[row['url']]['origins']
                        if i not in origins:
                            origins.append(i)
                next_page = page.get('cursor')
                if not next_page or next_page in seen:
                    break
                seen.add(next_page)
                query['cursor'] = next_page
            except (ValueError, KeyError, TypeError, requests.RequestException) as exc:
                error = _error(exc)
                break
        counts.append(dict(uri=uri, name=title, pages=read, reasons=dict(tally), error=error))
        if error == 'http_429':
            break
    return dict(end=end.isoformat(), gateways=counts, rows=list(rows.values()))


def recheck(snapshot, request=_request):
    """从官方原帖补核千赞缩略图，保持原帖分母、顺序、时间和首次点赞数不变。"""
    stop = datetime.fromisoformat(snapshot['end']).replace(tzinfo=timezone.utc)+timedelta(days=1)
    start = stop-timedelta(days=7)
    rows = [dict(r) for r in snapshot['rows']]
    todo = {}
    for row in rows:
        if row['status'] != 'no_bound_preview':
            continue
        if type(row.get('likes')) is not int or row['likes'] < 1000:
            row['status'] = 'missing_likes' if row.get('likes') is None else 'under_1000'
            continue
        key = re.fullmatch(r'https://bsky\.app/profile/(did:plc:[a-z2-7]{24})/post/([a-z2-7]{13})', row['url'])
        if not key:
            raise ValueError('post_id')
        todo[f'at://{key[1]}/app.bsky.feed.post/{key[2]}'] = row
    for offset in range(0, len(todo), 20):
        batch = list(todo)[offset:offset+20]
        posts = request('feed.getPosts', {'uris': batch})['posts']
        for post in posts:
            if post.get('uri') not in batch:
                continue
            frozen = todo[post['uri']]
            new, status = _post({'post': dict(post, likeCount=frozen['likes'])}, start, stop)
            if not new or new['published'] != frozen['published'] or new['url'] != frozen['url']:
                frozen['status'] = 'post_changed'
            else:
                frozen.update(new)
    return dict(snapshot, rows=rows)
