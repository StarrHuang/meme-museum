"""只从 Threads 原帖正文提取已呈现的静图，排除头像、播放器封面和回复附图。"""
import asyncio
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from urllib.parse import urlsplit

from museum.meta_visuals import _observation_permalink
from tools.community_motion import _dismiss
from tools.post_media import fingerprint
from tools.video_frames import reason


def target(row):
    """只有明确指向单一主帖且确实有媒体的记录能进入补采。"""
    addr = row['url']
    post = _observation_permalink(addr)
    if (not post or post[0] != 'threads' or urlsplit(addr).query or row.get('promo')
            or row.get('kind') == 'text' or row.get('media') is False
            or row.get('source') == 'threads-weekvideo'):
        raise ValueError('no_photo_target')
    return post[2]


PHOTO_BINDING = r"""(image,post)=>{
    const norm=s=>s?.split(/[?#]/)[0].replace(/\/$/,'');
    const page=norm(post);
    if (norm(location.href)!==page || norm(document.querySelector('link[rel=canonical]')?.href)!==page)
        return false;
    const meta=document.querySelector('meta[property="og:url"]')?.content;
    if(meta && norm(meta)!==page) return false;
    if(!image.complete || image.naturalWidth<144 || image.naturalHeight<144 ||
        image.closest('picture')?.parentElement?.closest('button[aria-label*="profile" i]')) return false;
    const box=image.getBoundingClientRect();
    if(box.width<144 || box.height<144 || box.left<0 || box.top<0 ||
       box.right>innerWidth+1 || box.bottom>innerHeight+1) return false;
    const owner=new URL(post).pathname.split('/')[1];
    const clickable=image.closest('a[href]');
    if(clickable && ![page,page+'/media'].includes(norm(clickable.href))) return false;
    for(let e=image.parentElement;e&&e!==document.body;e=e.parentElement){
        const anchors=[...e.querySelectorAll('a[href]')].map(a=>norm(a.href));
        const ids=anchors.filter(s=>/\/post\/[\w-]+$/.test(s));
        if(!ids.length)continue;
        if(ids.some(s=>s!==page)||!anchors.includes(location.origin+'/'+owner))return false;
        // 原帖的图集有时另带一条隐藏的配乐音轨，只有可见视频才可能是封面。
        if([...e.querySelectorAll('video')].some(v=>v.clientWidth>=100&&v.clientHeight>=100))
            return false;
        for(const link of anchors.filter(s=>/\/post\/[\w-]+\/media$/.test(s)))
            if(link!==page+'/media')return false;
        for(const x of [.18,.5,.82]) for(const y of [.18,.5,.82]){
            const hit=document.elementFromPoint(box.x+box.width*x,box.y+box.height*y);
            if(!hit||!e.contains(hit)||hit.closest('[role=dialog]'))return false;
        }
        return true;
    }
    return false;
}"""


async def capture(browser, row, folder):
    """只截取首张已绑定的静图，截图前后复核归属。"""
    post = target(row)
    page = await browser.new_page(viewport={'width':1040,'height':1180}, locale='en-US')
    result = dict(post=post, observed=datetime.now(timezone.utc).isoformat(), version=1, bound=False)
    try:
        response = await page.goto(post, wait_until='domcontentloaded', timeout=20000)
        if not response or response.status != 200:
            raise ValueError('not_public')
        await page.wait_for_timeout(3000)
        await _dismiss(page)
        images = await page.locator('img:visible').all()
        for image in images[:12]:
            if not await image.evaluate(PHOTO_BINDING, post, timeout=1600):
                continue
            raw = await image.screenshot(timeout=2800)
            if not await image.evaluate(PHOTO_BINDING, post, timeout=1700):
                raise ValueError('changed_post')
            fingerprint(raw)
            digest = sha256(raw).hexdigest()
            dest = folder/(digest+'.png')
            if dest.is_symlink():
                raise ValueError('path')
            if not dest.is_file():
                with dest.open('xb') as file:
                    file.write(raw)
            if sha256(dest.read_bytes()).hexdigest() != digest:
                raise ValueError('file_changed')
            return dict(result, bound=True, sha256=digest, kind='IMG')
        raise ValueError('no_bound_photo')
    finally:
        await page.close()


def valid_photo(row, receipt, folder):
    """重新打开已留存的截图，检查摘要、归属和内容变化。"""
    try:
        digest = receipt['sha256']
        if (not re.fullmatch('[a-f0-9]{64}', digest) or receipt.get('version') != 1
                or receipt.get('kind') != 'IMG' or receipt.get('bound') is not True
                or target(row) != receipt['post']):
            return False
        file = folder/(digest+'.png')
        if file.is_symlink() or file.stat().st_size > 5_000_000:
            return False
        raw = file.read_bytes()
        fingerprint(raw)
        return sha256(raw).hexdigest() == digest
    except (OSError, KeyError, TypeError, ValueError):
        return False


async def batch(items, folder):
    """逐条回写，避免并发开页。受限帖子不进入自动重试。"""
    from playwright.async_api import async_playwright
    folder.mkdir(parents=True, mode=0o700, exist_ok=True)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel='chrome', headless=True, args=['--mute-audio'])
        try:
            for row in items:
                tag = row['tag']
                if not re.fullmatch('[A-Za-z0-9_-]{1,64}', tag):
                    raise ValueError('bad_tag')
                dest = folder/(tag+'.json')
                if dest.exists():
                    continue
                try:
                    receipt = await asyncio.wait_for(capture(browser, row, folder), timeout=34)
                except Exception as exc:
                    receipt = dict(error=reason(exc))
                with dest.open('x') as file:
                    json.dump(receipt, file)
                print(tag, receipt.get('error','sampled'), flush=True)
        finally:
            await browser.close()
