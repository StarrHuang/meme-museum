"""从冻结的安全原帖追加同作者上下文。只交付待核原帖，不向榜单或图库写入。"""
import argparse
from collections import defaultdict
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

import requests

from museum import animation_feeds as sky, animation_sources as yt
from tools.animation_community import load_locked, write_once
from tools.visual_clusters import _post_key, author_key, read_manifest, visual_allowed


class AuthorLinks(HTMLParser):
    """仅提取同一个署名下的作品号，第三方页面的署名、赞数和媒体不作为证据。"""

    def __init__(self, platform, handle):
        """从原帖绑定的平台与署名构造允许的路径。"""
        super().__init__()
        self.links = {}
        if platform == 'x':
            self.hosts = {'', 'x.com', 'twitter.com', 'www.teapaw.org'}
            self.base = 'https://x.com/'+handle+'/status/'
        elif platform == 'tiktok':
            self.hosts = {'', 'www.tiktok.com', 'tiktok.com'}
            self.base = 'https://www.tiktok.com/@'+handle+'/video/'
        else:
            raise ValueError('platform')
        self.route = re.compile(re.escape(urlsplit(self.base).path)+r'([0-9]{15,22})/?', re.ASCII | re.I)

    def handle_starttag(self, tag, attrs):
        """丢弃外站、重定向路径、参数和片段。"""
        if tag != 'a':
            return
        try:
            link = urlsplit(dict(attrs).get('href') or '')
        except ValueError:
            return
        if link.netloc in self.hosts and link.scheme in ('', 'https') and (m := self.route.fullmatch(link.path)):
            self.links[self.base+m[1]] = True


def author_page(platform, handle):
    """一次只读一页公开索引。未登录不可见、限流或过大立即结束，不重试其他域名。"""
    if platform == 'x' and re.fullmatch(r'[A-Za-z0-9_]{1,15}', handle):
        url = 'https://www.teapaw.org/'+handle
    elif platform == 'tiktok' and re.fullmatch(r'[A-Za-z0-9_.]{1,32}', handle):
        url = 'https://www.tiktok.com/@'+handle
    else:
        raise ValueError('platform')
    reader = AuthorLinks(platform, handle)
    with requests.get(url, stream=True, allow_redirects=False, timeout=(5, 12)) as res:
        if res.status_code != 200:
            raise ValueError('http_'+str(res.status_code))
        if not res.headers.get('content-type','').startswith('text/html'):
            raise ValueError('content_type')
        size = 0
        for block in res.iter_content(32768):
            size += len(block)
            if size > 3000000:
                raise ValueError('size')
            reader.feed(block.decode('utf-8','replace'))
    reader.close()
    return list(reader.links)


def author_sky(did, request=sky._request):
    """只取不可变作者 ID 匹配的原创媒体帖，排除转发、回复、外链图和敏感标注。"""
    result = request('feed.getAuthorFeed', {'actor': did, 'limit': 50, 'filter': 'posts_no_replies'})
    start, stop = datetime(2010,1,1,tzinfo=timezone.utc), datetime.now(timezone.utc)
    urls = []
    for item in result['feed'][:50]:
        try:
            row, status = sky._post(item, start, stop)
            if (row and author_key(row)==('bluesky', did) and
                    (status=='visual_review' or (status=='under_1000' and
                     sky._preview(_first_image(item), did)))):
                urls.append(row['url'])
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
    return urls


def _first_image(item):
    """低赞旧画面也能提供身份佐证，只接受直接附于原帖的图片。"""
    embed = item['post'].get('embed', {})
    if embed.get('$type') == 'app.bsky.embed.images#view' and embed.get('images'):
        return embed['images'][0].get('thumb')
    return None


def propose(rows, seeds, extra=(), *, live=False, limit=12, delay=2):
    """先用同一轮已采的作者链接，再补未见作品。无任何新发现或排名权重。"""
    by_id = {row['id']:row for row in rows}
    if (not isinstance(seeds,list) or not 1 <= len(seeds) <= 25 or not 1 <= limit <= 20
            or not all(isinstance(i,str) and i in by_id for i in seeds)
            or len(set(seeds)) != len(seeds) or len(extra) > 5000):
        raise ValueError('seed_list')
    blocked = {_post_key(r['url']) for r in rows if not visual_allowed(r)}
    existing = {_post_key(by_id[key]['url']) for key in seeds}
    local, cache, paused, result = defaultdict(dict), {}, set(), []
    for r in extra:
        if not isinstance(r,dict) or not isinstance(r.get('url'),str):
            raise ValueError('extra')
        url = r['url']
        owner = author_key(r)
        # 补充清单也只接受原站正链，不发起任何来自输入 URL 的任意请求。
        if (not owner or _post_key(url) in blocked or r.get('error') or r.get('disclosure')
                or r.get('access', 'visual') != 'visual' or r.get('bound', True) is not True):
            continue
        kind, handle = owner
        if kind == 'youtube':
            if (not yt.YID.fullmatch(r.get('code') or '') or url != yt.watch(r['code'])
                    or r.get('disclosure') is not False or not r.get('still_on_page')):
                continue
        elif kind == 'bluesky':
            if not re.fullmatch(r'https://bsky\.app/profile/did:plc:[a-z2-7]{24}/post/[a-z2-7]{13}',url):
                continue
        else:
            reader = AuthorLinks(kind,handle)
            if not url.startswith(('https://x.com/','https://www.tiktok.com/')) or not reader.route.fullmatch(urlsplit(url).path):
                continue
            url = urlsplit(url)._replace(query='',fragment='').geturl()
        local[owner].setdefault(url,'frozen')
    for key in seeds:
        row = by_id[key]
        owner = author_key(row)
        report = dict(seed=key, status='screened_out', links=[])
        result.append(report)
        if _post_key(row['url']) in blocked or not row['frames']:
            continue
        if not owner:
            report['status']='unbound'
            continue
        kind, handle = owner
        if owner not in cache:
            found, state = local[owner].copy(), 'offline'
            if live and kind != 'youtube' and len(found) < limit:
                if kind in paused:
                    state='deferred'
                else:
                    try:
                        links = author_sky(handle) if kind=='bluesky' else author_page(kind,handle)
                        state = 'public' if links else 'no_public_links'
                        for url in links:
                            found.setdefault(url,'public')
                    except (ValueError, TypeError, KeyError, AttributeError, requests.RequestException) as exc:
                        state=sky._error(exc)
                        if state in ('http_302','http_303','http_403','http_429','http_503'):
                            paused.add(kind)
                    time.sleep(delay)
            cache[owner] = found, state
        found, report['status'] = cache[owner]
        seen = blocked | existing
        for link, mode in found.items():
            post = _post_key(link)
            if post in seen:
                continue
            seen.add(post)
            report['links'].append(dict(url=link, origin=mode, status='needs_post_check'))
            if len(report['links']) == limit:
                break
    return result


def main():
    """接收匿名原帖编号，拒绝作者搜索和改榜参数。"""
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--seeds', required=True, type=Path)
    parser.add_argument('--extra', type=Path, help='同批观测或已经收集的原帖链接数组')
    parser.add_argument('--public', action='store_true', help='只为证据不足的作者追加一页公开链接')
    parser.add_argument('--limit', type=int, default=12, choices=range(1,21))
    parser.add_argument('--output', type=Path, required=True)
    args=parser.parse_args()
    links=propose(read_manifest(args.manifest), load_locked(args.seeds),
                  load_locked(args.extra) if args.extra else (),live=args.public,limit=args.limit)
    write_once(args.output, links)


if __name__ == '__main__':
    main()
