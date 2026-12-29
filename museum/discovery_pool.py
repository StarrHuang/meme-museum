"""保留与馆藏独立的同期原帖观测，按同平台可见点赞计算样本名次。"""
from bisect import bisect_right
from datetime import date, datetime, timedelta, timezone
import fcntl
import json
from pathlib import Path
import sys

import click
from flask import current_app
from flask.cli import with_appcontext

from .meta_visuals import _observation_permalink
from .observations import recovered_media
from .open_discovery import count_value, gateways, same_week, stamp
from .organic import read, save

LABELS={'instagram':'Instagram','threads':'Threads','tiktok':'TikTok','x':'X'}
REASONS={'verified','previously_verified','promotion','person','product','missing_likes',
         'no_media','unavailable','below_threshold','review_limit','unidentified','unconfirmed',
         'duplicate_frame','insufficient_frames','unrelated','unsafe','unverified_source','pending_review'}


def normalize_row(row,end):
    """从已冻结的非定向清单验证公开链接、原帖时间、互动数和单条处理原因。"""
    if not isinstance(row,dict) or row.get('preselected') is not False:
        raise ValueError('unverified selection')
    link=_observation_permalink(row.get('url'))
    if not link:
        raise ValueError('invalid permalink')
    platform,code,url=link
    gate=row.get('gateway')
    if not isinstance(gate,str) or gate not in gateways(end) or gate.split('-')[0]!=platform:
        raise ValueError('invalid route')
    ts=datetime.fromisoformat(row['date'].replace('Z','+00:00'))
    if not same_week(ts,end):
        raise ValueError('outside window')
    if platform in ('x','tiktok') and abs((ts-stamp(platform,code)).total_seconds())>120:
        raise ValueError('time mismatch')
    why=row.get('reason')
    likes=row.get('likes')
    if why not in REASONS or 'likes' not in row:
        raise ValueError('missing outcome')
    if likes is not None:
        count_value(likes)
        likes=str(likes)
    if (likes is None)!=(why=='missing_likes'):
        raise ValueError('missing metric must be explicit')
    if why in ('verified','previously_verified') and count_value(likes)<1000:
        raise ValueError('below admission threshold')
    return dict(platform=platform,code=code,url=url,date=ts.astimezone(timezone.utc).isoformat(),
                gateway=gate,likes=likes,reason=why)


def import_pool(folder,end,rows,apply=False):
    """同一批按平台和编号去重。冲突中止，不吞掉失败行，不接收外部名次。"""
    if not isinstance(rows,list) or not 1<=len(rows)<=5000:
        raise ValueError('batch')
    pool={}
    for i,row in enumerate(rows,1):
        try:
            item=normalize_row(row,end)
            key=item['platform']+'/'+item['code']
            if pool.setdefault(key,item)!=item:
                raise ValueError('conflicting post')
        except (TypeError,AttributeError,KeyError,ValueError,OverflowError,OSError) as exc:
            raise ValueError(f'row {i}: {exc}') from exc
    path=Path(folder)/'discovery-pools.json'
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        state=read(path)
        if str(end) in state and state[str(end)]!=pool:
            raise ValueError('snapshot already frozen')
        if apply and str(end) not in state:
            state[str(end)]=pool
            save(path,state)
    return dict(unique=len(pool),duplicates=len(rows)-len(pool),applied=apply,coverage=compute(pool)[1])


def compute(pool):
    """先排全部观测，再关联档案。缺失不填零，同值并列，其他帖子只贡献数字。"""
    ranks={}
    coverage={}
    for platform,label in LABELS.items():
        rows=[(key,r) for key,r in pool.items() if r['platform']==platform]
        counts={key:count_value(r['likes'])for key,r in rows if r['likes'] is not None}
        ordered=sorted(counts.values())
        if rows:
            coverage[label]=dict(observed=len(rows),measured=len(counts))
        for key,r in rows:
            if key not in counts or r['reason'] not in ('verified','previously_verified'):
                continue
            ranks[key]=dict(position=1+len(ordered)-bisect_right(ordered,counts[key]),
                            sample_size=len(ordered),likes=r['likes'])
    return ranks,coverage


def followup_pool(folder, pool, end):
    """仅为原池中的待审项匹配已核回执，临时启用原样本名次且不改快照。"""
    eligible={'review_limit','pending_review','unconfirmed','unidentified'}
    recoverable={'no_media','insufficient_frames'}
    posts=read(Path(folder)/'visual-posts.json')
    result={key:dict(row) for key,row in pool.items()}
    for key,row in result.items():
        if row.get('reason') not in eligible | recoverable or row.get('likes') is None:
            continue
        try:
            post=posts.get(key)
            if not isinstance(post,dict):
                continue
            if row['reason'] in recoverable and not recovered_media(post):
                continue
            if row['reason']=='insufficient_frames' and post.get('kind')!='VIDEO':
                continue
            link=_observation_permalink(post.get('url'))
            posted=datetime.fromisoformat(str(post['timestamp']).replace('Z','+00:00'))
            if (not link or not post.get('slug') or not post.get('model')
                    or not post.get('frames') or not post.get('query_sha256')
                    or post.get('platform') != row['platform'] or post.get('shortcode') != row['code']
                    or posted != datetime.fromisoformat(row['date']) or count_value(row['likes']) < 1000
                    or link[0] != row['platform'] or link[1] != row['code']
                    or link[2] != row['url'] or post.get('gateway') != row['gateway']
                    or not same_week(posted,end) or count_value(post.get('likes')) < 1000):
                continue
        except (TypeError, AttributeError, KeyError, ValueError, OverflowError, OSError):
            continue
        row['reason']='verified'
    return result


def latest_pool(folder,end):
    """在下一次更新之前显示有明确起止日期的完整快照。过期或缺榜不缩回馆内排名。"""
    state=read(Path(folder)/'discovery-pools.json')
    dates=[key for key in state if str(end-timedelta(days=6))<=key<=str(end)]
    if not dates:
        return {},{}
    last=max(dates)
    snapshot_end=date.fromisoformat(last)
    ranks,coverage=compute(followup_pool(folder,state[last],snapshot_end))
    return ranks,dict(start=str(date.fromisoformat(last)-timedelta(days=6)),end=last,coverage=coverage)


@click.command('discovery-pool')
@click.option('--apply',is_flag=True)
@click.option('--end',type=click.DateTime(formats=['%Y-%m-%d']),required=True)
@with_appcontext
def discovery_pool_command(apply,end):
    """校验非定向样本，显式提交后才保存。"""
    try:
        result=import_pool(current_app.config['DATA_DIR'],end.date(),json.loads(sys.stdin.read(5_000_000)),apply)
    except (TypeError,ValueError,KeyError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps(result))
