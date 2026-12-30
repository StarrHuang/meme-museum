"""英文社交榜使用公开存档日期。不同平台的原生计数只供查证。"""
import calendar
import fcntl
import hashlib
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from html import unescape
from pathlib import Path
from .x_archive import LIVE_REGIONS, calendar_url
from .organic import AD, matches, recent
import requests

ROOT='https://okdata.online/tools/hot-search/'
BOARDS={'x/gb':'X · UK','x/ca':'X · CA','x/au':'X · AU','x/us':'X · US','threads':'Threads','tiktok/searches':'TikTok · Search',
        'tiktok/hashtags':'TikTok · US tags','tiktok/videos-us':'TikTok · US videos'}
METRICS={'threads':'Posts','tiktok/hashtags':'Views, 7 days','tiktok/videos-us':'Views'}


def parse(body, board, day):
    """同时验证日期、规范地址、名次连续性和数量，拒绝错误页面。"""
    stamp=f'{calendar.month_name[day.month]} {day.day}, {day.year}'
    m=re.search(re.escape(' on '+stamp)+r' \(all (\d+)\)$',body.split('\n')[0])
    if not m or f'Canonical page: {ROOT}{board}/{day}/' not in body:
        raise ValueError('date')
    metric=METRICS.get(board,'Change')
    # 首日还没有可比较的前一日，来源只列在榜天数。该列不能当作播放量。
    first_day = (metric == 'Change' and 'This is the first day kept for this board,' in body
                 and '| Rank | Entry | Days on |' in body)
    if not first_day and f'| Rank | Entry | {metric} |' not in body:
        raise ValueError('metric')
    rows=[]
    for n,title,value in re.findall(r'^\| (\d+) \| \[(.*?)\]\(https://[^\s]+\) \| ([^|]*) \|',body,re.M):
        if first_day and value != "1/1":
            raise ValueError('metric')
        heat=int(value) if board in METRICS and re.fullmatch('[0-9]{1,16}',value) else None
        rows.append([int(n),unescape(title)[:250],heat])
    if not rows or [v[0] for v in rows]!=list(range(1,int(m[1])+1)):
        raise ValueError('rows')
    return rows


def video_ids(body):
    """仅收录来源日榜中的公开 TikTok 视频定位符，不保存带鉴权参数的地址。"""
    return dict(re.findall(r'^\| (\d+) \| \[.*?\]\((https://www\.tiktok\.com/embed/v2/[0-9]{15,24})\) \|',body,re.M))


def restore_video_ids(folder, day, body):
    """核对原始日榜后，仅原子补回完整且逐名次匹配的视频定位符。"""
    from datetime import date
    parsed_day = date.fromisoformat(day)
    board = 'tiktok/videos-us'
    rows = parse(body, board, parsed_day)
    # 分组捕获便于同时核对题名、名次和官方地址。
    triples = re.findall(r'^\| (\d+) \| \[(.*?)\]\((https://www\.tiktok\.com/embed/v2/[0-9]{15,24})\) \| ([^|]*) \|', body, re.M)
    if len(triples) != len(rows) or [int(n) for n, _, _, _ in triples] != list(range(1, len(rows) + 1)):
        raise ValueError('videos')
    mapping = {}
    for (rank, title, heat), (n, raw_title, url, raw_heat) in zip(rows, triples):
        if int(n) != rank or unescape(raw_title)[:250] != title or (int(raw_heat) if re.fullmatch('[0-9]{1,16}', raw_heat) else None) != heat:
            raise ValueError('videos')
        mapping[str(rank)] = url
    path = Path(folder) / 'english-days.json'
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = json.loads(path.read_text()) if path.exists() else {}
        key = f'{board}/{day}'
        page = data.get(key)
        if not page or page.get('board') != board or page.get('day') != day or page.get('rows') != rows:
            raise ValueError('stored rows')
        old = page.get('videos')
        if old:
            if old != mapping:
                raise ValueError('existing videos')
            return mapping
        page['videos'] = mapping
        temp = path.with_suffix('.tmp')
        temp.write_text(json.dumps(data, ensure_ascii=False))
        os.replace(temp, path)
    return mapping


def capture(folder, now=None):
    """只请求缺日，按主机退避并在每次请求后原子保存；限制历史保留长度。"""
    now=now or datetime.now(timezone.utc)
    path=Path(folder)/'english-days.json'
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        raw=json.loads(path.read_text()) if path.exists() else {}
        data={k:v for k,v in raw.items() if v['day']>=str(now.date()-timedelta(days=35))}
        end=now.date()-timedelta(days=1)
        queue=[(b,end-timedelta(days=i)) for i in range(7) for b in BOARDS]
        # 实时地区快照由独立采集任务维护，不占用主站重试次数。
        with requests.Session() as client:
            for board,day in queue:
                key=f'{board}/{day}'
                prev=data.get(key,{})
                if prev.get('rows') and not prev.get('sample'):
                    continue
                if prev.get('retry',0)>now.timestamp() or prev.get('attempt',0)>=5:
                    continue
                if any(not v.get('live_block') and v.get('blocked',0)>now.timestamp() for v in data.values()):
                    break
                item=dict(prev,board=board,day=str(day),checked=now.isoformat(),attempt=prev.get('attempt',0)+1)
                try:
                    time.sleep(.5)
                    res=client.get(ROOT+key+'.md',allow_redirects=False,timeout=(4,9))
                    if res.status_code!=200:
                        raise ValueError(str(res.status_code))
                    body=res.content.decode()
                    rows=parse(body,board,day)
                    if board=='tiktok/videos-us':
                        item['videos']=video_ids(body)
                    item.update(rows=rows,sha=hashlib.sha256(res.content).hexdigest())
                    for field in ('error','fallback_error','retry','fallback_retry','provider','sample'):
                        item.pop(field,None)
                except (ValueError,requests.RequestException) as exc:
                    code=str(exc)[:30] if isinstance(exc,ValueError) else type(exc).__name__
                    item['error']=code
                    item['retry']=now.timestamp()+3600*2**item['attempt']
                    if code in ('403','429','503'):
                        item.update(live_block=False,blocked=now.timestamp()+21600)
                data[key]=item
                temp=path.with_suffix('.tmp')
                temp.write_text(json.dumps(data,ensure_ascii=False))
                os.replace(temp,path)
    return data

IG='https://www.socialcrawl.dev/data/best-hashtags-for-instagram-reels'


def instagram(body, today):
    """独立校验 Reels 公开样本日期、样本量及十个名次，不将标签榜视为全站排名。"""
    clean=re.sub(r'\s+',' ',re.sub('<[^>]+>',' ',re.sub(r'<(script|style)\b.*?</\1>','',body,flags=re.S)))
    stamp=re.search(r'Last updated (\w+ \d+, \d{4})',clean)
    size=re.search(r'(\d+) Videos sampled',clean)
    if not stamp or not size or not int(size[1]):
        raise ValueError('sample')
    day=datetime.strptime(stamp[1],'%B %d, %Y').date()
    if not 0<=(today-day).days<=2:
        raise ValueError('date')
    rows=[]
    for tr in re.findall(r'<tr\b[^>]*>(.*?)</tr>',body,re.S):
        cells=re.findall(r'<td\b[^>]*>([^<]*)</td>',tr)
        if len(cells)==4 and cells[1].startswith('#'):
            n,tag,share,views=cells
            if not share.endswith('%') or not 0<=float(share[:-1])<=100 or int(n)!=len(rows)+1:
                raise ValueError('share')
            rows.append([int(n),tag,share,int(views.replace(',',''))])
    if len(rows)!=10:
        raise ValueError('rows')
    return dict(day=str(day),size=int(size[1]),rows=rows)


def snapshot_ig(folder, now=None):
    """每六小时最多检查一次，当天已有有效样本则复用，失败保留旧数据及错误。"""
    now=now or datetime.now(timezone.utc)
    path=Path(folder)/'reels.json'
    data=json.loads(path.read_text()) if path.exists() else {}
    if data.get('day')==str(now.date()) or data.get('retry',0)>now.timestamp():
        return data
    try:
        response=requests.get(IG,timeout=(4,10),allow_redirects=False)
        if response.status_code!=200:
            raise ValueError(str(response.status_code))
        data=instagram(response.content.decode(),now.date())
        data['sha']=hashlib.sha256(response.content).hexdigest()
    except (requests.RequestException,ValueError) as exc:
        data['error']=str(exc)[:32] if isinstance(exc,ValueError) else type(exc).__name__
    data.update(retry=now.timestamp()+21600,checked=now.isoformat())
    tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data))
    os.replace(tmp,path)
    return data


def index_names(entries):
    """只用公开英文全称及唯一别名，短名和常见歧义词需要语境。"""
    names={}
    for entry in entries:
        # 作者角色中常见短名很多，只有同一标题还出现作品名时才允许进入文本榜。
        if (getattr(entry, 'details', None) or {}).get('creator_evidence'):
            from .creator_intake import catalogue
            rec = catalogue().get(entry.slug)
            if rec and entry.details['creator_evidence'] == rec['identity']:
                parts = [re.findall('[a-z0-9]+', rec['card'][field].lower()) for field in ('name', 'work')]
                name, work = (r'[\W_]*'.join(words) for words in parts)
                if name == work and len(parts[0]) >= 2:
                    # 角色与作品同名时，一次完整的多词专名已经包含作品语境。
                    names.setdefault(name, set()).add(entry.slug)
                elif name and work and name != work:
                    for left, right in ((name, work), (work, name)):
                        key = r'(?P<cast_context>'+left+r'(?!\w).{0,100}?(?<!\w)'+right+')'
                        names.setdefault(key, set()).add(entry.slug)
            continue
        for alias in re.split(r'[/()]',entry.names.get('en') or ''):
            words=re.findall('[a-z0-9]+',alias.lower())
            if not words or len(''.join(words))<4 or 'mascot' in words:
                continue
            name=r'[\W_]*'.join(words)
            names.setdefault(name,set()).add(entry.slug)
    return [(re.compile(r'(?<!\w)'+key+r'(?!\w)',re.I),next(iter(names[key])))
            for key in sorted(names,key=lambda k:(-len(k),k)) if len(names[key])==1]


# 常用动词、同名演员和普通人名需要能指明作品的语境。
WORK_HINTS={
    'howl':re.compile(r"\b(?:moving castle|ghibli|miyazaki|calcifer|pendragon|sophie hatter)\b",re.I),
    'klaus':re.compile(r"\b(?:jesper|toymaker|sergio pablos|spa studios|animated film|christmas movie)\b",re.I),
    'monika':re.compile(r"\b(?:doki doki|ddlc|literature club|just monika|sayori)\b",re.I),
}


def identify(title,names):
    """按完整词匹配，避免演员姓名、普通词和嵌套名称误命中。"""
    context=re.search(r'\b(marvel|dc|comic|x-men|mutant|superhero|dune|villain|cartoon|character|disney)\b',title,re.I)
    text=re.sub(r'@\w+',' ',title)
    original=text
    hits=set()
    for pattern,slug in names:
        # 多个角色可以共享一次作品名。匹配时保留完整上下文，不吞掉同帖的其他名字。
        shared='cast_context' in pattern.groupindex
        match=pattern.search(original if shared else text)
        if not match:
            continue
        hint=WORK_HINTS.get(match[0].lower())
        if hint and not hint.search(text):
            continue
        if not context and match[0].lower() in {'logan','static','nomad','mystique','nightcrawler','chani','casimir','magneto'}:
            continue
        hits.add(slug)
        if not shared:
            text=pattern.sub('|',text)
    return sorted(hits)


def source(key,page):
    """返回日档或小时快照的公开出处。"""
    if page.get('provider')=='Trend Calendar':
        return calendar_url(page['board'],datetime.fromisoformat(page['day']).date())
    return LIVE_REGIONS[page['board']] if page.get('sample') else ROOT+key+'/'


def current(entries,folder=None,end=None):
    """汇总英文命中、逐来源覆盖情况、推广敏感性和未收录线索。"""
    from .social import ranking
    if folder is None:
        from flask import current_app
        folder=current_app.config['DATA_DIR']
    path=Path(folder)/'english-days.json'
    data=json.loads(path.read_text()) if path.exists() else {}
    end=end or datetime.now(timezone.utc).date()-timedelta(days=1)
    entries=list(entries)
    result=ranking(entries,data,end,BOARDS,index_names,identify,source)
    pages={k:v for k,v in data.items() if v.get('rows') and v['board'] in BOARDS and result['start']<=v['day']<=result['end']}
    clean={k:dict(p,rows=[[i,t,h] for i,t,h in p['rows'] if not AD.search(t)]) for k,p in pages.items()}
    # 去除披露推广时保持原始榜长、位置和其他非商业观察。
    for k,p in clean.items():
        allowed={n for n,_,_ in p['rows']}
        p['masked']={i for i,_,_ in pages[k]['rows'] if i not in allowed}
        p['rows']=[[i,t if i in allowed else '',h] for i,t,h in pages[k]['rows']]
    unmarked=ranking(entries,clean,end,BOARDS,index_names,identify,source)
    all_ranks={r['slug']:r['rank'] for r in result['rows']}
    result['rows']=unmarked['rows']
    result['leads']=unmarked['leads']
    result['duplicates']=unmarked['duplicates']
    result['excluded']=len(set(all_ranks)-{r['slug'] for r in result['rows']})
    for row in result['rows']:
        row['unmarked']=row['rank']
        row['including_disclosures']=all_ranks[row['slug']]
    week=recent(folder,end)
    result['formats']=matches(week,entries)
    result['period']={k:week[k] for k in ('start','end') if k in week}
    result['samples']=sum(bool(p.get('sample')) for p in pages.values())
    result['calendar']=sum(p.get('provider')=='Trend Calendar' for p in pages.values())
    for row in result['rows']:
        row['platforms']=len({h['board'].split(' · ')[0] for h in row['events']})
        row['days']=len({h['day'] for h in row['events']})
    result['coverage']=[]
    result['count']=sum(len(p['rows']) for p in pages.values())
    for board,label in BOARDS.items():
        links=[dict(url=source(k,v),day=v['day'],sample=v.get('sample'),size=len(v['rows']),provider=v.get('provider') or ('Trends24' if v.get('sample') else 'okdata')) for k,v in sorted(pages.items(),reverse=True) if v['board']==board]
        result['coverage'].append(dict(label=label,links=links))
    ip=Path(folder)/'reels.json'
    ig=json.loads(ip.read_text()) if ip.exists() else {}
    result['ig']=ig if ig.get('day','')>=str(end-timedelta(days=1)) else {}
    from .observations import public_posts
    from .discovery_pool import latest_pool
    ranks,result['sample']=latest_pool(folder,end)
    result['posts']=public_posts(folder,end,entries,ranks)
    result['ig_url']=IG
    result['english']=True
    return result
