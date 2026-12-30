"""按北京时间采集公开日榜。只保存公开题名、位置、热度与出处，榜单不接收人工分。"""
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path
import fcntl
import hashlib
import json
import os
import re
import time
import unicodedata
import requests

CST = timezone(timedelta(hours=8))
BOARDS = {'douyin/topics':'抖音话题','douyin':'抖音热搜','weibo':'微博','bilibili':'B站',
          'xiaohongshu':'小红书','kuaishou':'快手','zhihu':'知乎'}
ROOT = 'https://dataxapi.com/zh/tools/hot-search/'
VIDEO_URL = re.compile(r'https://www\.tiktok\.com/embed/v2/[0-9]{15,24}\Z')


def mark_paid_videos(folder, urls):
    """将已存英文 TikTok 官方视频地址标为推广，并按页原子保存。"""
    requested = set(urls)
    if not requested or any(not isinstance(url, str) or not VIDEO_URL.fullmatch(url) for url in requested):
        raise ValueError('urls')
    path = Path(folder) / 'english-days.json'
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = json.loads(path.read_text()) if path.exists() else {}
        locations = {}
        for key, page in data.items():
            if page.get('board') != 'tiktok/videos-us':
                continue
            for url in (page.get('videos') or {}).values():
                if url in requested:
                    locations.setdefault(url, []).append((key, page))
        if requested - locations.keys():
            raise ValueError('unknown video')
        changed = False
        for url in requested:
            for _, page in locations[url]:
                paid = page.setdefault('paid_videos', [])
                if url not in paid:
                    paid.append(url)
                    changed = True
        if changed:
            temp = path.with_suffix('.tmp')
            temp.write_text(json.dumps(data, ensure_ascii=False))
            os.replace(temp, path)
    return sorted(requested)


def parse(body, day):
    """只收日期匹配、行数和名次可还原的公开表格，平台无热度数字时留空。"""
    stamp = f'{day.year}年{day.month}月{day.day}日'
    count = re.search(r'读取的\s*(\d+)\s*条', body[:400])
    if stamp not in body.split('\n')[0] or not count:
        raise ValueError('date')
    rows = []
    for line in body.splitlines():
        match = re.fullmatch(r'\|\s*(\d+)\s*\|\s*\[(.+)\]\(https://[^ ]+\)\s*\|\s*(.*?)\s*\|', line)
        if match:
            rank, title, heat = match.groups()
            rows.append([int(rank), title[:200], int(heat.replace(',', '')) if re.fullmatch('[0-9,]+',heat) else None])
    if not rows or len(rows)!=int(count[1]) or [r[0] for r in rows]!=list(range(1,len(rows)+1)):
        raise ValueError('rows '+str(len(rows))+'/'+count[1])
    return rows


def capture(folder, now=None):
    """每日仅补缺页，失败小时级退避，保留旧快照并原子写入。"""
    now = now or datetime.now(CST)
    path = Path(folder)/'social-days.json'
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX|fcntl.LOCK_NB)
        data = json.loads(path.read_text()) if path.exists() else {}
        for offset in range(1,8):
            day = now.date()-timedelta(days=offset)
            for board in BOARDS:
                key = f'{board}/{day}'
                prev = data.get(key,{})
                if prev.get('rows') or now.timestamp()<prev.get('retry',0) or prev.get('attempt',0)>=5:
                    continue
                url = ROOT+key+'.md'
                n = prev.get('attempt',0)+1
                item = dict(board=board,day=str(day),attempt=n,checked=now.isoformat())
                try:
                    time.sleep(.5)
                    r=requests.get(url,timeout=(4,10),allow_redirects=False)
                    if r.status_code!=200:
                        raise ValueError(str(r.status_code))
                    item.update(rows=parse(r.content.decode(),day),sha=hashlib.sha256(r.content).hexdigest())
                except (requests.RequestException,ValueError) as exc:
                    item.update(error=str(exc)[:64] if isinstance(exc,ValueError) else type(exc).__name__,
                                retry=now.timestamp()+3600*2**n)
                data[key]=item
                temp=path.with_suffix('.tmp')
                temp.write_text(json.dumps(data,ensure_ascii=False))
                os.replace(temp,path)
                if item.get('error') in ('429','503','403'):
                    return data
    return data


def norm(text):
    """统一全半角、大小写和间隔号。"""
    return re.sub(r'[\s·・]+','',unicodedata.normalize('NFKC',text).lower())


def aliases(entries):
    """按全馆公开名称生成同一套候选，排除多人同名和宽泛短词。"""
    result={}
    for entry in entries:
        for part in re.split(r'[/／]',entry.names.get('zh') or ''):
            name=norm(re.split('[（(]',part)[0])
            if re.search('[一-龥]',name) and len(name)>=2:
                result.setdefault(name,set()).add(entry.slug)
    return {k:next(iter(v)) for k,v in result.items() if len(v)==1}


# 短名可能恰好是地名、人名的一部分。只在同一标题出现作品线索时接受歧义名称。
AMBIGUOUS_NAMES={
    '鸡哥': ('', '星有野|lostreakchicken|xingyouye'),
    '哈尔': ('哈尔滨|哈尔濱|齐齐哈尔|齊齊哈爾|哈尔姆斯塔德', '移动城堡|移動城堡|苏菲|蘇菲|吉卜力|宫崎骏|宮崎駿|卡西法'),
    '莫妮卡': ('', '心跳文学|心跳文學|doki|ddlc|文学社'),
    '克劳斯': ('', '圣诞节的秘密|圣诞|玩具匠|杰斯珀|动画电影'),
}


def matches(text, names):
    """长名优先，已匹配片段不再重复计短名。"""
    title=norm(text)
    found=set()
    for name in sorted(names,key=lambda x:(-len(x),x)):
        if name in AMBIGUOUS_NAMES:
            exclude,context=AMBIGUOUS_NAMES[name]
            candidate=re.sub(exclude,'|',norm(text)) if exclude else norm(text)
            if name not in candidate or not re.search(context,candidate):
                continue
        if name in title:
            found.add(names[name])
            title=title.replace(name,'|')
    return sorted(found)


def ranking(entries, data, end, boards=BOARDS, build=aliases, find=matches, source=None):
    """每平台每天仅计最优一次，按榜长折算，相同话题多人平分，等分并列。"""
    entries=list(entries)
    names=build(entries)
    visual={}
    if source:
        for entry in entries:
            link=((getattr(entry,'details',None) or {}).get('visual_match') or {}).get('video')
            if link:
                visual.setdefault(link,set()).add(entry.slug)
    days={str(end-timedelta(days=i)) for i in range(7)}
    best={}
    paid={u for page in data.values() for u in page.get('paid_videos',[])}
    unique={}
    duplicate={}
    leads=[]
    seen=0
    for key,page in sorted(data.items()):
        if page['day'] not in days or not page.get('rows') or page['board'] not in boards:
            continue
        seen+=1
        rows=page['rows']
        board=page['board']
        signature=(board,str(rows))
        if signature in unique:
            duplicate[key]=unique[signature]
        else:
            unique[signature]=key
        for pos,title,heat in rows:
            hits=find(title,names)
            video=page.get('videos',{}).get(str(pos))
            if video in paid:
                continue
            if video in visual and pos not in page.get('masked',()):
                hits=sorted(set(hits)|visual[video])
            url=source(key,page) if source else ROOT+key+'/'
            promo=bool(source and re.search(r'#(?:ad|sponsored|\w*partner)\b|paid partnership',title,re.I))
            if source and not hits and not promo and re.search(r'\b(?:memes?|cosplay|fan art|cartoon|mascot)\b',title,re.I):
                leads.append(dict(title=title,url=url,rank=pos,board=board,day=page['day']))
            if not source and not hits and re.search('表情包|梗图|玩梗|吉祥物|表情梗|二创|萌宠IP|卡通形象',title):
                leads.append(dict(title=title,url=ROOT+key+'/'))
            for slug in hits:
                slot=(slug,board.split('/')[0],page['day'])
                score=Fraction(len(rows)+1-pos,len(rows)*len(hits))
                if slot not in best or score>best[slot]['score']:
                    best[slot]=dict(score=score,board=boards[board],promo=promo,sample=page.get("sample"),title=title,heat=heat,day=page['day'],
                                    rank=pos,total=len(rows),url=url,shared=len(hits),repeated=key in duplicate)
    results=[]
    for slug in sorted({k[0] for k in best}):
        evidence=[v for k,v in best.items() if k[0]==slug]
        results.append(dict(slug=slug,points=sum(v['score'] for v in evidence),events=evidence))
    results.sort(key=lambda r:-r['points'])
    for i,row in enumerate(results):
        row['rank']=results[i-1]['rank'] if i and results[i-1]['points']==row['points'] else i+1
        row['value']=round(float(row['points'])*100,2)
    alt={r["slug"]:sum(ev["score"] for ev in r["events"] if not ev["repeated"]) for r in results}
    for row in results:
        value=alt[row["slug"]]
        row["distinct_rank"]=1+sum(other>value for other in alt.values()) if value else None
    return dict(duplicates=len(duplicate),rows=results,start=min(days),end=max(days),seen=seen,total=7*len(boards),leads=leads)


def current(entries):
    """页面只读最近七个完整自然日，无观测时不填零。"""
    from flask import current_app
    path=Path(current_app.config["DATA_DIR"])/"social-days.json"
    data=json.loads(path.read_text()) if path.exists() else {}
    return ranking(entries,data,datetime.now(CST).date()-timedelta(days=1))


def report():
    """给每周核图任务列出未匹配的公开线索，禁止自动发布未核题名。"""
    from .public import public_entries
    result=current(public_entries().all())
    from .english import current as english_current
    english=english_current(public_entries().all())
    return {"english_leads":english["leads"],**{k:v for k,v in result.items() if k!="rows"},
            "ranked":[[r["slug"],r["rank"],r["value"],r["distinct_rank"]] for r in result["rows"]]}
