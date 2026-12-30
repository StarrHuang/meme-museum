"""从已冻结的公开入口复算四平台样本。显式 --collect 才联网，追踪结果与自然排名分开。"""
import argparse
import asyncio
from datetime import date
from hashlib import sha256
import json
import os
from pathlib import Path
import time

from museum.social_edition import EDITIONS, edition
from tools import community_cards, community_motion, thread_photos, video_frames
from tools.post_media import post_jobs, stem
from tools.social_scan import freeze
from tools.social_receipts import META_RETRY, TRANSIENT, audit, receipt, statistics, stopped


def _write(path, data):
    """只新增结果。旧观测或人工记录不能被第二次运行覆盖。"""
    with path.open('x', encoding='utf-8') as dest:
        json.dump(data, dest, ensure_ascii=False)


def _pack(jobs, action, folder, *args):
    """按十帖重建无登录浏览器。始终只打开一个任务页，关闭后再处理下一批。"""
    for start in range(0, len(jobs), 10):
        asyncio.run(action(jobs[start:start+10], folder, *args))


def _retry_video(row, record):
    """允许一次临时失败或缺失公开赞数的补采，排除验证、登录、地区限制和广告。"""
    if (not record or row.get('promo') or record.get('paid_label')
            or record.get('error') in video_frames.TERMINAL
            or any(t['result'] in video_frames.TERMINAL for t in record['attempts'])):
        return False
    return (video_frames.retryable(record)
            or (row['platform'] == 'tiktok' and record.get('likes') is None)
            or (row['platform'] == 'x' and record.get('error') == 'insufficient_motion'
                and record.get('duration', 0) > 1.5))


def _videos(rows, root):
    """首采和补采分目录留证，已有访问限制的回执跨次生效。"""
    targets = []
    for row in rows:
        if row['platform'] == 'x' or (row['platform'] == 'tiktok' and row.get('kind') != 'photo'):
            targets.append((row, stem(post_jobs([row])[0])))
    for name in ('frames', 'retry'):
        jobs = []
        for row, key in targets:
            if receipt(root/name, key):
                continue
            if name == 'frames' or _retry_video(row, receipt(root/'frames', key)):
                jobs.append(row)
        _pack(jobs, video_frames.capture, root/name, 10, 1, 0)


def _cards(rows, root):
    """只为公开图卡补一次网络瞬时错误。限流、重定向和访问限制一律不重试。"""
    for name in ('cards', 'cards2'):
        for row in rows:
            tag = row['tag']
            if receipt(root/name, tag):
                continue
            if name == 'cards2' and receipt(root/'cards', tag).get('error') not in TRANSIENT:
                continue
            result = community_cards.check(row, root/name)
            _write(root/name/(tag+'.json'), result)
            if result.get('error') == 'http_429':
                raise RuntimeError('rate_limit')
            time.sleep(2.2)


def _metas(rows, root):
    """同一原帖最多两次独立动态校验，Threads 正文图只用于可见并能绑定的单独主帖。"""
    rows = [r for r in rows if r['platform'] in ('instagram', 'threads')]
    _cards(rows, root)
    motion, photos = [], []
    for row in rows:
        tag = row['tag']
        card = receipt(root/'cards', tag)
        if card.get('error') in TRANSIENT:
            card = receipt(root/'cards2', tag) or card
        if card.get('url') != row['url']:
            raise ValueError('different_card:'+tag)
        if stopped(card) or card.get('promo') or row.get('promo') or row['kind'] == 'text':
            continue
        if card.get('preview'):
            motion.append((tag, card))
        if row['platform'] == 'threads' and (row['kind'] == 'video' or not card.get('sha256')):
            try:
                thread_photos.target(row)
            except ValueError:
                continue
            photos.append(row)
    _pack([(t, c) for t, c in motion if not receipt(root/'motion', t)], community_motion.batch, root/'motion')
    again = [(t, c) for t, c in motion if receipt(root/'motion', t).get('error') in META_RETRY
             and not receipt(root/'motion2', t)]
    _pack(again, community_motion.batch, root/'motion2')
    stills = []
    for row in photos:
        tag = row['tag']
        latest = receipt(root/'motion2', tag) or receipt(root/'motion', tag)
        if latest and latest.get('error') != 'timeout':
            continue
        if not receipt(root/'native', tag):
            stills.append(row)
    _pack(stills, thread_photos.batch, root/'native')


def collect(source, root):
    """恢复采集前核对全部入口及顺序，禁止把另一个日期的回执沿用到当前样本。"""
    digest = sha256(json.dumps(source, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    lock = root/'source-lock.json'
    if lock.exists():
        if receipt(root, 'source-lock') != {'sha256': digest}:
            raise ValueError('changed_snapshot')
    else:
        if any((root/k).exists() for k in ('frames', 'retry', 'cards', 'cards2', 'motion', 'motion2', 'native')):
            raise ValueError('unbound_legacy_folder')
        _write(lock, {'sha256': digest})
    for name in ('frames', 'retry', 'cards', 'cards2', 'motion', 'motion2', 'native'):
        folder = root/name
        if folder.is_symlink():
            raise ValueError('bad_path')
        folder.mkdir(exist_ok=True, mode=0o700)
    _videos(source['posts'], root)
    _metas(source['posts'], root)


def followups(rows, end):
    """冻结自然样本并完成排名后才读追踪表。作者与同帧都只提供复核线索，不自动命名。"""
    watch = {}
    for period in sorted(d for d in EDITIONS if d <= str(end)):
        data = edition(period)
        for event in data['events'].values():
            key = event.get('watch')
            if not key:
                continue
            bundle = watch.setdefault(key, dict(anchors=[], matches=[], review='open'))
            seen = {link['url'] for link in bundle['anchors']}
            if event['post'] not in seen:
                bundle['anchors'].append(dict(url=event['post'], account=event['account'], period=period,
                                              platform=event['platform'], hashes=event['frames']))
            for link in data['previous'].get(key, []):
                if link not in {ref['url'] for ref in bundle['anchors']}:
                    bundle['anchors'].append(dict(url=link))
    for item in rows:
        if item['promo'] or not item['hashes']:
            continue
        addr = item['canonical']
        account = '@'+addr.split('/')[3].lstrip('@')
        hashes = set(item['hashes'])
        for bundle in watch.values():
            clues = set()
            for ref in bundle['anchors']:
                if addr == ref['url']:
                    clues.add('same_post')
                elif ref.get('platform') == item['platform'] and ref.get('account','').lower() == account.lower():
                    clues.add('author_only')
                if hashes.intersection(ref.get('hashes', [])):
                    clues.add('same_frame')
            if clues:
                bundle['matches'].append(dict(tag=item['tag'], url=addr, clues=sorted(clues)))
    return watch


def route_reach(routes, rows):
    """按首次进入的原帖统计各入口实绩。只遍历摘要，不加载图像，不改赞数和排名。"""
    counts = {r['key']: dict(sample=0, ranked=0, visual=0, popular=0, popular_visual=0,
                             popular_unflagged=0, days={}) for r in routes}
    for row in rows:
        item = counts[row['source']]
        day = row['date'][:10]
        visible = bool(row['hashes'])
        popular = row['value'] is not None and row['value'] >= 1000
        item['days'][day] = item['days'].get(day, 0) + 1
        item['sample'] += 1
        item['ranked'] += row['value'] is not None
        item['visual'] += visible
        item['popular'] += popular
        item['popular_visual'] += popular and visible
        item['popular_unflagged'] += popular and visible and not row['promo']
    for route in routes:
        if route.get('included', 0) != counts[route['key']]['sample']:
            raise ValueError('route_count:'+route['key'])
    return counts


def run(root, end, *, online=False):
    """所有名次仅来自固定配置。独立作者溯源无权改变分子、分母或人物身份。"""
    source = freeze(root, end)
    if online:
        collect(source, root)
    rows = audit(source, root)
    return dict(source, posts=rows, statistics=statistics(rows), followups=followups(rows, end),
                route_reach=route_reach(source['routes'], rows))


def main():
    """回放不启动浏览器，无论是否采集都不提交档案。"""
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--end', type=date.fromisoformat, required=True)
    parser.add_argument('--collect', action='store_true')
    args = parser.parse_args()
    if args.output.exists() or args.output.is_symlink():
        parser.error('请指定未使用的结果路径')
    report = run(args.directory, args.end, online=args.collect)
    _write(args.output, report)
    print(json.dumps(report['statistics'], ensure_ascii=False))


if __name__ == '__main__':
    main()
