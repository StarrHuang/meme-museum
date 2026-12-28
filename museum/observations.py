"""只接受可信审查端提交的公开原帖，不向计分器传递任何互动量。"""
from bisect import bisect_right
from datetime import timedelta
from pathlib import Path
import fcntl
import json
import re
import sys

import click
from flask import current_app
from flask.cli import with_appcontext

from .meta_visuals import normalize_observations
from .organic import read, save


def checked(row, end):
    """校验单帖身份、商业与真人排除、模型复核和采样证据，只持久化必要字段。"""
    raw = normalize_observations([row], end)
    if raw['errors']:
        raise ValueError(raw['errors'][0]['error'])
    item = raw['records'][0]
    if (item['status'] != 'pending_manual_review' or item['kind'] not in ('IMG', 'VIDEO')
            or any(row.get(k) is not True for k in ('reviewed', 'safe', 'identity_verified', 'screened'))
            or any(row.get(k) is not False for k in ('product', 'real_person', 'promotion'))
            or not re.fullmatch(r'gemini-[a-z0-9.-]{1,55}', row.get('model', ''))
            or not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', row.get('slug', ''))
            or len(row['slug']) > 110 or row.get('matched_slug') != row['slug']):
        raise ValueError('incomplete review')
    frames = row.get('frames')
    video = item['kind'] == 'VIDEO'
    if not isinstance(frames, list) or not ((2 <= len(frames) <= 5) if video else len(frames) == 1):
        raise ValueError('frame count')
    clean = []
    for f in frames:
        if not isinstance(f, dict) or not re.fullmatch('[a-f0-9]{64}', f.get('sha256', '')):
            raise ValueError('frame hash')
        time = f.get('time')
        if type(time) not in (float, int) or not 0 <= time <= 3600:
            raise ValueError('timestamp')
        clean.append(dict(time=time, sha256=f['sha256']))
    times = {f['time'] for f in clean}
    if (len(times) != len(clean) or len({f['sha256'] for f in clean}) != len(clean)
            or (video and max(times) - min(times) < 1)):
        raise ValueError('insufficient frames')
    verified={}
    if row.get('gateway') is not None or item['platform'] in ('tiktok','x'):
        from .open_discovery import check_source
        verified=check_source(row,item,end)
    return dict(**verified, slug=row['slug'], platform=item['platform'], shortcode=item['shortcode'],
                url=item['permalink'], timestamp=item['posted_at_utc'], kind=item['kind'],
                likes=item['metrics'].get('likes'), model=row['model'], frames=clean)


def publish(folder, rows, end, apply=False):
    """按平台和短码锁定唯一身份，整批校验后原子保存，防止重复导入改写归属。"""
    if not isinstance(rows, list) or not 1 <= len(rows) <= 200:
        raise ValueError('batch')
    path = Path(folder) / 'visual-posts.json'
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        prior = read(path)
        count = len(prior)
        for row in rows:
            item = checked(row, end)
            key = item['platform'] + '/' + item['shortcode']
            if key in prior:
                if prior[key] != item:
                    raise ValueError('conflicting post')
                continue
            prior[key] = item
        if apply and len(prior) > count:
            save(path, prior)
        return dict(added=len(prior)-count, total=len(prior), applied=apply)


def recent_posts(folder, end):
    """仅返回七天内完成核验的原帖，公开层不读取私有回执或图片。"""
    start = str(end - timedelta(days=6))
    rows = read(Path(folder) / 'visual-posts.json').values()
    return sorted((r for r in rows if start <= r['timestamp'][:10] <= str(end)),
                  key=lambda x: x['timestamp'], reverse=True)


def public_posts(folder, end, entries):
    """以最近发帖日期分组展示，互动数保持原单位，不合计，不作为热度排名。"""
    visible = {e.slug for e in entries}
    from .open_discovery import count_value
    groups = {}
    scores = {}
    for r in recent_posts(folder, end):
        if r['slug'] in visible:
            post=dict(url=r['url'],date=r['timestamp'][:10],
                      platform={'tiktok':'TikTok','x':'X'}.get(r['platform'],r['platform'].title()),likes=r['likes'])
            groups.setdefault(r['slug'],[]).append(post)
            if r.get('gateway'):
                scores.setdefault(r['platform'],[]).append(post)
    # 仅在同平台已核准的非定向原帖内比较，显示相同计数并列，不按发布时间破平。
    for posts in scores.values():
        values=[count_value(p['likes']) for p in posts]
        ordered=sorted(values)
        for p,n in zip(posts,values):
            p.update(position=1+len(posts)-bisect_right(ordered,n),sample_size=len(posts))
    return groups


@click.command('visual-posts')
@click.option('--apply', is_flag=True)
@click.option('--end', type=click.DateTime(formats=['%Y-%m-%d']), required=True)
@with_appcontext
def visual_posts_command(apply, end):
    """从标准输入读原帖审查回执，默认只检查。"""
    try:
        result = publish(current_app.config['DATA_DIR'], json.loads(sys.stdin.read(500000)), end.date(), apply)
    except (TypeError, ValueError, KeyError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps(result))
