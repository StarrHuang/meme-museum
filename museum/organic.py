"""补足 X 公开来源，并把独立周榜的原帖送入私有视觉审核队列。"""
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from html import unescape
from pathlib import Path
import fcntl
import json
import os
import re

import requests

from .x_archive import LIVE_REGIONS, CALENDAR_REGIONS, calendar_url, parse_calendar, parse_live

AD=re.compile(r'#(?:ad|sponsored|\w*partner|paidpartnership|affiliate)\b|\b(?:paid partnership|sponsored by|promo code|discount code|shop now)\b',re.I)
WEEK_URL='https://memestand.com/trending-memes-this-week/'
POST=re.compile(r'https://(?:x\.com/[a-zA-Z0-9_]+/status/[0-9]{15,22}|www\.tiktok\.com/@[\w.]+/video/[0-9]{15,22}|www\.instagram\.com/(?:p|reel)/[\w-]+/)')
WEEK_PAGE=re.compile(r'https://memestand\.com/meme/[a-z0-9-]+/')
WEEK_IMAGE=re.compile(r'https://memestand\.com/images/[a-z0-9-]+\.jpg')


def read(path):
    """缺档时返回空集合，解析失败不得覆盖旧数据。"""
    return json.loads(path.read_text()) if path.is_file() else {}


def save(path,data):
    """在独占锁内原子替换榜单。"""
    tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data,ensure_ascii=False))
    tmp.chmod(0o600)
    os.replace(tmp,path)


def page_bytes(url):
    """仅由固定地址构建器调用，不跟随重定向或接受大响应。"""
    with requests.get(url,timeout=(4,10),allow_redirects=False,stream=True) as r:
        if r.status_code!=200:
            raise ValueError(str(r.status_code))
        data=bytearray()
        for part in r.iter_content(65536):
            data.extend(part)
            if len(data)>2500000:
                raise ValueError('size')
        return bytes(data)


def weekly(body):
    """从独立跨站周榜恢复原始名次及媒体出处，不把编辑排名写成单一平台热度。"""
    stamp=re.search(r'<time id="upd-time" datetime="([^"]+)"',body)
    if not stamp:
        raise ValueError('week date')
    end=datetime.fromisoformat(stamp[1]).date()
    start=end-timedelta(days=6)
    period=f"{start:%b} {start.day} - {end:%b} {end.day}, {end.year}".upper()
    if f'TRENDING MEMES THIS WEEK -- TOP 10 ({period})' not in body:
        raise ValueError('week window')
    rows=[]
    for block in re.findall(r'<li [^>]*>(.*?)</li>',body,re.S):
        if 'zone-lead' not in block:
            continue
        m=re.search(r'Rank (\d+)\. </span><a href="\.\./meme/([a-z0-9-]+)/">([^<]+)</a>',block)
        if not m or int(m[1])!=len(rows)+1:
            raise ValueError('week ranks')
        image=re.search(r'<img class="thumb" src="\.\./images/([a-z0-9-]+\.jpg)"',block)
        posts=[s for s in re.findall(r'href="([^"]+)"',block) if POST.fullmatch(s)]
        post=posts[0] if len(posts)==1 else ''
        video='https://www.tiktok.com/embed/v2/'+post.rsplit('/',1)[1] if post.startswith('https://www.tiktok.com/') else ''
        rows.append(dict(rank=int(m[1]),title=unescape(m[3]),page='https://memestand.com/meme/'+m[2]+'/',
                         post=post,video=video,image='https://memestand.com/images/'+image[1] if image else ''))
    if len(rows)!=10 or len({r['page'] for r in rows})!=10:
        raise ValueError('incomplete week')
    return dict(start=str(start),end=str(end),rows=rows)


def repair(folder,now=None,fetch=page_bytes):
    """单独调度备源，按地区分开退避。四国滚动榜先留当天快照，跨日后才能使用。"""
    now=now or datetime.now(timezone.utc)
    today=now.date()
    root=Path(folder)
    path=root/'english-days.json'
    cache=root/'organic.json'
    end=today-timedelta(days=1)
    with cache.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        state=read(cache)
        days=read(path)
        pending={}
        jobs=state.setdefault('jobs',{})
        cutoff=str(today-timedelta(days=35))
        jobs={k:j for k,j in jobs.items() if j.get('checked','')>=cutoff}
        state['jobs']=jobs
        for key in ('weeks','snapshots'):
            state[key]={k:v for k,v in state.get(key,{}).items() if k[-10:]>=cutoff}

        def attempt(name,url,hours,decode):
            """缓存采样时间和失败类型，错误请求不覆盖有效结果。"""
            if jobs.get(name,{}).get('after',0)>now.timestamp():
                return
            record=jobs[name]=dict(checked=now.isoformat(),after=now.timestamp()+hours*3600)
            try:
                raw=fetch(url)
                result=decode(raw.decode())
                record['sha']=sha256(raw).hexdigest()
                return result,record['sha']
            except (ValueError,requests.RequestException) as e:
                record['error']=str(e)[:45] if isinstance(e,ValueError) else type(e).__name__
                if record['error'] in ('403','429','503'):
                    record['after']=max(record['after'],now.timestamp()+21600)

        for board,url in LIVE_REGIONS.items():
            def snapshots(body):
                """只收当前和上一 UTC 日各自最晚的完整样本。"""
                result={}
                for day in (end,today):
                    try:
                        sample,rows=parse_live(body,board,day)
                        if datetime.fromisoformat(sample)<=now:
                            result[str(day)]=(sample,rows)
                    except ValueError:
                        continue
                if not result:
                    raise ValueError('no dated sample')
                return result
            result=attempt('live/'+board,url,3,snapshots)
            if result:
                for day,(sample,rows) in result[0].items():
                    name=board+'/'+day
                    if sample>state['snapshots'].get(name,{}).get('sample',''):
                        state['snapshots'][name]=dict(day=day,board=board,rows=rows,sample=sample,sha=result[1],provider='Trends24')
        for i in range(7):
            day=end-timedelta(days=i)
            for board in LIVE_REGIONS:
                key=board+'/'+str(day)
                old=days.get(key,{})
                if old.get('rows') and not old.get('sample'):
                    continue
                if board in CALENDAR_REGIONS:
                    result=attempt('calendar/'+key,calendar_url(board,day),24,lambda body:parse_calendar(body,board,day))
                    if result:
                        pending[key]=dict(day=str(day),board=board,rows=result[0],sha=result[1],provider='Trend Calendar')
                        continue
                if key in state['snapshots'] and not old.get('rows'):
                    pending[key]=state['snapshots'][key]
        found=attempt('week',WEEK_URL,12,weekly)
        if found and 0<=(today-date.fromisoformat(found[0]['end'])).days<=7:
            state['weeks'][found[0]['end']]=dict(found[0],sha=found[1])
        save(cache,state)
        with path.with_suffix('.lock').open('a') as daylock:
            fcntl.flock(daylock,fcntl.LOCK_EX)
            latest=read(path)
            updated=[]
            for key,p in pending.items():
                old=latest.get(key,{})
                if old.get('rows') and (not old.get('sample') or p.get('sample')):
                    continue
                latest[key]=dict(p,checked=now.isoformat())
                if p.get('sample'):
                    for field in ('attempt','retry'):
                        if field in old:
                            latest[key][field]=old[field]
                updated.append(key)
            if updated:
                save(path,latest)
        return updated


def recent(folder,end):
    """取窗口内最新一次完整外部周榜，拒绝将未来周榜用于旧线索重放。"""
    weeks=read(Path(folder)/'organic.json').get('weeks',{})
    return max((w for k,w in weeks.items() if str(end-timedelta(days=6))<=k<=str(end)),key=lambda w:w['end'],default={})


def matches(week,entries):
    """周榜仅展示原帖已被核实且精确匹配的馆藏。"""
    lookup={(getattr(e,'details',None) or {}).get('intake_origin'):e.slug for e in entries if getattr(e,'kind',None)=='template'}
    result=[]
    for row in week.get('rows',[]):
        slug=lookup.get(row['post']) if row['post'] else None
        if slug and not AD.search(row['title']):
            result.append(dict(row,slug=slug))
    return result
