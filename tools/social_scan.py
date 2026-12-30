"""按可信入口重放公开结果。先计全样本和可见赞数，再独立决定哪些作品能公开。"""
import argparse
from collections import Counter
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import parse_qsl, urlsplit

from museum.meta_visuals import _observation_permalink
from museum.open_discovery import count_value, same_week, social_gateways, stamp
from tools.community_cards import meta_time

CODE = {'x': 'X', 'tiktok': 'T', 'instagram': 'I', 'threads': 'H'}
PHOTO = re.compile(r'https://www\.tiktok\.com/@[A-Za-z0-9_.]{1,36}/photo/([1-9][0-9]{17,19})')


def route_matches(source, expected):
    """允许平台把空格或括号改写。只接受同日或前一天开始的宽窗口，排除附加搜索词和账号。"""
    if not isinstance(source, str) or len(source) > 2400:
        return False
    a, b = urlsplit(source), urlsplit(expected)
    if (a.scheme, a.netloc, a.fragment) != (b.scheme, b.netloc, ''):
        return False
    pairs = parse_qsl(a.query, keep_blank_values=True)
    current, target = dict(pairs), dict(parse_qsl(b.query))
    if len(pairs) != len(current):
        return False
    if a.path != b.path:
        # 仅有这两个同名主题在平台上直接进入标签页。拒绝额外的账号、标签号和重复参数。
        topic = target.get('q')
        return (b.netloc == 'www.threads.com' and b.path == '/search' and a.path == '/search/'
                and topic in ('動漫', '漫畫') and target == {'q': topic, 'serp_type': 'default'}
                and current == {'q': topic, 'serp_type': 'tags'})
    key = 'lookback_min_unixtime'
    if key in target:
        value = current.pop(key, '')
        if not re.fullmatch('[0-9]{10}', value) or not 0 <= int(target.pop(key))-int(value) <= 86400:
            return False
    return current == target


def post_code(platform, address):
    """按平台和原帖号去重。TikTok 图帖进入分母，绝不把图帖拼成视频链接。"""
    if not isinstance(address, str) or urlsplit(address).query:
        raise ValueError('post_url')
    if platform == 'tiktok' and (photo := PHOTO.fullmatch(address)):
        return photo[1]
    parts = _observation_permalink(address)
    if not parts or parts[0] != platform:
        raise ValueError('wrong_platform')
    return parts[1]


def _date(platform, code, row):
    """时间使用 UTC。Threads 优先页面明示时刻，Instagram 只有短码时注明为估算。"""
    if platform in ('tiktok', 'x'):
        return stamp(platform, code)
    if platform == 'threads' and row.get('date'):
        value = datetime.fromisoformat(row['date'].replace('Z', '+00:00'))
        if not value.tzinfo:
            raise ValueError('missing_timezone')
        if abs((value-meta_time(code)).total_seconds()) > 86400:
            raise ValueError('time_conflict')
        return value.astimezone(timezone.utc)
    return meta_time(code)


def _read(path):
    """限定单批文件大小，不读认证信息或持久化浏览器环境。"""
    if path.is_symlink() or path.stat().st_size > 8_000_000:
        raise ValueError('source_size')
    raw = path.read_bytes()
    return json.loads(raw), sha256(raw).hexdigest()


def freeze(folder, end, *, complete=True):
    """按公开配置顺序逐个读入口，同帖第一次观测生效，所有披露的广告标记取并集。"""
    counts, totals, seen, selected = Counter(), Counter(), set(), {}
    routes = []
    for key, expected in social_gateways(end).items():
        path = folder/(key+'.json')
        if not path.is_file() and not complete:
            continue
        body, digest = _read(path)
        if body.get('key') != key or not route_matches(body.get('source'), expected):
            raise ValueError('unexpected_route:'+key)
        captured = datetime.fromisoformat(body['at'].replace('Z','+00:00'))
        if not captured.tzinfo or captured.astimezone(timezone.utc).date() <= end:
            raise ValueError('unclosed_week')
        platform = key.split('-')[0]
        arrivals = body['list']
        stats = Counter()
        for order, item in enumerate(arrivals, 1):
            if any(item.get(field) for field in ('targeted','followup','preselected')):
                raise ValueError('targeted_source')
            if platform == 'x' and not item.get('dateText'):
                stats['nested'] += 1
                continue
            code = post_code(platform, item['url'])
            unique = (platform, code)
            if unique in seen:
                stats['repeat'] += 1
                if unique in selected and item.get('promo'):
                    selected[unique]['promo'] = True
                continue
            seen.add(unique)
            totals[platform] += 1
            observed = _date(platform, code, item)
            if not same_week(observed, end):
                stats['outside'] += 1
                continue
            counts[platform] += 1
            stats['included'] += 1
            tag = CODE[platform]+str(counts[platform]).zfill(3)
            selected[unique] = dict(tag=tag, url=item['url'], date=observed.isoformat(), platform=platform,
                                    source=key, order=order, kind=item.get('kind'),
                                    likes=item.get('likes') if platform in ('x', 'threads') else None,
                                    promo=bool(item.get('promo')))
        routes.append(dict(source=body['source'], captured=body['at'], key=key, sha256=digest,
                           raw=len(arrivals), **stats))
    return dict(end=str(end), routes=routes, unique=dict(totals), posts=list(selected.values()))


def positions(posts):
    """以全部可读赞数为分母，精确并列跳位，不混用浏览量、缺失值、定向回查或跨平台数据。"""
    ranks, result, seen = {}, {}, set()
    for item in posts:
        platform = item['platform']
        key = (platform, post_code(platform, item['url']))
        if key in seen or item['tag'] in result or item.get('followup'):
            raise ValueError('duplicate_or_targeted')
        seen.add(key)
        likes = count_value(item.get('likes'))
        result[item['tag']] = dict(platform=platform, likes=likes)
        if likes is not None:
            ranks.setdefault(platform, Counter())[likes] += 1
    indexes = {}
    for platform, values in ranks.items():
        rank = 1
        for likes in sorted(values, reverse=True):
            indexes[(platform, likes)] = rank
            rank += values[likes]
    totals = {platform: sum(values.values()) for platform, values in ranks.items()}
    for row in result.values():
        row['position'] = indexes.get((row['platform'], row['likes']))
        row['size'] = totals.get(row['platform'], 0)
    return result


def main():
    """输出入口清单或冻结文件，既有历史保持只读。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--end', type=date.fromisoformat, required=True)
    parser.add_argument('--source', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if not args.source:
        print(json.dumps(social_gateways(args.end), ensure_ascii=False, indent=2))
        return
    if not args.output:
        parser.error('--source 需要指定新的 --output')
    snapshot = freeze(args.source, args.end)
    with args.output.open('x', encoding='utf-8') as file:
        json.dump(snapshot, file, ensure_ascii=False, indent=1)
    print(len(snapshot['posts']), len(snapshot['routes']), snapshot['unique'])


if __name__ == '__main__':
    main()
