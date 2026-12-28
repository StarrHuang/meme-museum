"""在审核工作站用无登录态的 Chrome 抽取官方公开播放器的稀疏帧，不下载视频或音频。"""
import argparse
import asyncio
import hashlib
import json
import os
import re
from pathlib import Path

PLAYER = re.compile(r'https://www\.tiktok\.com/embed/v2/([0-9]{15,24})')
FRACTIONS = (.07,.27,.50,.73,.93)


def sources(data):
    """消费 social-intake 的待核包，按视频去重，排除任意外部地址。"""
    urls = {}
    for packet in data['pending']:
        for event in packet['events']:
            url = event.get('video') or ''
            if PLAYER.fullmatch(url):
                urls.setdefault(url, set()).add(packet['id'])
    return {k:sorted(v) for k,v in urls.items()}


async def visible_likes(page):
    """只读 TikTok 点赞按钮，评论数、分享数和不可见值不回填。"""
    button=page.locator('a[aria-label="Like this post on TikTok"]')
    if await button.count()==1 and await button.is_visible():
        raw=(await button.inner_text(timeout=1500)).strip()
        if re.fullmatch(r'[0-9][0-9,.]*(?:[KMB])?',raw,re.I):
            return raw
    return None


async def sample(browser, url, folder):
    """只读公开视频画面。每次 seek 完成并确认实际时间后截帧。"""
    ident = PLAYER.fullmatch(url)[1]
    page = await browser.new_page(viewport={'width':360,'height':640})
    page.set_default_timeout(14000)
    frames=[]
    data={'video':url,'frames':frames,'status':'unavailable'}
    try:
        res = await page.goto('https://www.tiktok.com/player/v1/'+ident+'?autoplay=1&muted=1&controls=0&description=0&music_info=0&rel=0', wait_until='domcontentloaded')
        if not res or res.status!=200 or not page.url.startswith('https://www.tiktok.com/player/v1/'+ident+'?'):
            return data
        await page.wait_for_function('document.querySelector("video")?.readyState>=2')
        video=page.locator('video').first
        duration=await video.evaluate('(v)=>v.duration')
        if not isinstance(duration,(int,float)) or not 0<duration<=3600:
            return data
        data['duration']=round(duration,3)
        data['paid_label']='paid partnership' in (await page.locator('body').inner_text()).lower()
        for i,fraction in enumerate(FRACTIONS):
            target=duration*fraction
            await asyncio.wait_for(video.evaluate('(v,t)=>{v.muted=true;v.playbackRate=0.5;v.currentTime=t;return v.play()}',target),10)
            await page.wait_for_function('t=>{let v=document.querySelector("video");return v && !v.seeking && v.readyState>=2 && !v.paused && v.currentTime>=t-0.1}',arg=target,timeout=9000)
            await page.evaluate('()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve())))')
            if await page.get_by_text('More videos on TikTok',exact=True).count() and await page.get_by_text('More videos on TikTok',exact=True).first.is_visible():
                raise ValueError('overlay')
            raw=await video.screenshot(type='png')
            stamp=await video.evaluate('v=>v.currentTime')
            if abs(stamp-target)>1.5:
                break
            data['paid_label'] |= 'paid partnership' in (await page.locator('body').inner_text()).lower()
            data['status']='partial'
            h=hashlib.sha256(raw).hexdigest()
            if h in {x['sha256'] for x in frames}:
                continue
            name=f'{ident}-{i}.png'
            (folder/name).write_bytes(raw)
            frames.append(dict(time=round(stamp,3),file=name,sha256=h))
        data['status']='sampled' if len(frames)>=3 else 'insufficient'
    except Exception as exc:
        data['error']=type(exc).__name__
    finally:
        # 视频解码失败时仍可能读到公开互动数。
        try:
            data['likes']=await visible_likes(page)
        except Exception:
            data['likes']=None
        await page.close()
    return data


async def capture(packets, folder,limit):
    """控制并发，单条不可访问时不影响其余视频；已完成的原帧不重复抓取。"""
    from playwright.async_api import async_playwright
    sem=asyncio.Semaphore(2)
    async with async_playwright() as pw:
        browser=await pw.chromium.launch(channel='chrome',headless=True)
        async def worker(url,ids):
            """只在私有目录保存抽样证据供本地筛查。"""
            dest=folder/(PLAYER.fullmatch(url)[1]+'.json')
            if dest.exists():
                prev=json.loads(dest.read_text())
                if prev['status']=='sampled' and all((folder/f['file']).is_file() and hashlib.sha256((folder/f['file']).read_bytes()).hexdigest()==f['sha256'] for f in prev['frames']):
                    return
            async with sem:
                data=await sample(browser,url,folder)
                data['ids']=ids
                dest.write_text(json.dumps(data))
                print(dest.stem,data['status'],len(data['frames']),flush=True)
        await asyncio.gather(*(worker(u,ids) for u,ids in list(sources(packets).items())[:limit]))
        await browser.close()


if __name__=='__main__':
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('queue',type=Path)
    parser.add_argument('folder',type=Path)
    parser.add_argument('--limit',type=int,default=30)
    args=parser.parse_args()
    args.folder.mkdir(parents=True,exist_ok=True,mode=0o700)
    asyncio.run(capture(json.loads(args.queue.read_text()),args.folder,max(0,args.limit)))
