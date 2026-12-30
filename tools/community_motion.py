"""从 Meta 的公开原帖核验动态画面。只保留可见视频切片，不记录音频、会话或临时媒体地址。"""
import asyncio
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
import re
from urllib.parse import urlsplit

from museum.meta_visuals import _observation_permalink
from tools.post_media import different, fingerprint, qualified
from tools.video_frames import reason


def motion_target(card):
    """审核前要求原始地址、公开分享卡及作者一致，单凭视频封面不能通过审核。"""
    original = _observation_permalink(card.get('url'))
    current = _observation_permalink(card.get('canonical'))
    if (not original or not current or current[:2] != original[:2] or current[0] not in ('threads','instagram')
            or not card.get('preview') or card['canonical'] != current[2]
            or urlsplit(card['url']).query or (len(urlsplit(original[2]).path.strip('/').split('/')) == 3
            and original[2].split('/')[3].casefold() != current[2].split('/')[3].casefold())
            or len(urlsplit(current[2]).path.strip('/').split('/')) != 3):
        raise ValueError('unbound_card')
    return current


async def _dismiss(page):
    """只用公开页面提供的关闭操作处理注册邀请。遇到访问限制、强制登录或验证时停止该条。"""
    dialog = page.locator('[role=dialog]:visible')
    if not await dialog.count():
        return
    if await dialog.count() > 1:
        raise ValueError('overlay')
    body = await dialog.inner_text(timeout=2000)
    if re.search('verify|security check|captcha|puzzle', body, re.I):
        raise ValueError('verification_required')
    if not re.search('Never miss a post|Say more with Threads|Sign up for Instagram', body, re.I):
        raise ValueError('login_required')
    close = dialog.locator('[aria-label=Close]:visible')
    if await close.count():
        await close.first.click(timeout=2200)
    else:
        await page.keyboard.press('Escape')
    try:
        await dialog.wait_for(state='hidden', timeout=1800)
    except Exception as exc:
        raise ValueError('overlay') from exc


async def _timestamp(video, target):
    """逐帧复核原帖号、署名以及画面无遮挡。Threads 回复区或二次引用的播放器均排除。"""
    value = await video.evaluate(r"""(v,[platform,code,url])=>{
        const clean=s=>s?.split(/[?#]/)[0].replace(/\/$/,'');
        if([location.href,document.querySelector('link[rel=canonical]')?.href,
            document.querySelector('meta[property="og:url"]')?.content].some(s=>clean(s)!==clean(url)))
            return 'wrong_post';
        const owner='/'+new URL(url).pathname.split('/')[1];
        let inside=v.parentElement;
        while (inside && !inside.querySelector('a[href]')) inside=inside.parentElement;
        if(platform==='threads'){
            while(inside && inside.querySelectorAll('video').length===1){
                const ids=[...inside.querySelectorAll('a[href]')].map(a=>clean(a.href));
                if(ids.some(s=>/\/post\/[A-Za-z0-9_-]+$/.test(s))) break;
                if(ids.some(s=>/\/@[^/]+$/.test(s)&&s!==location.origin+owner)) return 'wrong_player';
                inside=inside.parentElement;
            }
        }
        const links=[...inside?.querySelectorAll('a[href]')||[]].map(a=>clean(a.href));
        const posts=links.filter(s=>/\/post\/[A-Za-z0-9_-]+$/.test(s));
        if(!inside || inside.querySelectorAll('video').length!==1 ||
           !links.includes(location.origin+owner) ||
           (platform==='threads' && (!posts.includes(clean(url))||new Set(posts).size!==1)) ||
           (platform==='instagram' && (!v.closest('main') || document.querySelectorAll('main video').length!==1)))
            return 'wrong_player';
        const b=v.getBoundingClientRect();
        if(b.width<220||b.height<130||b.left<0||b.top<0||b.bottom>innerHeight+1||b.right>innerWidth+1||
          document.querySelector('[role=dialog][aria-modal=true]')?.offsetHeight) return 'overlay';
        for(const x of [.22,.5,.78])for(const y of [.22,.5,.78]){
          const e=document.elementFromPoint(b.x+x*b.width,b.y+y*b.height);
          if(!inside.contains(e) || e.closest('[role=dialog]')) return 'overlay';
        }
        return (v.readyState>=2 && v.videoWidth>=120 && v.duration>0 && v.duration<=3600)
            ? [v.currentTime,v.duration]:'no_video';
    }""", list(target), timeout=2500)
    if isinstance(value, str):
        raise ValueError(value)
    if not all(type(n) in (float, int) and math.isfinite(n) for n in value):
        raise ValueError('invalid_time')
    return value


async def collect_motion(browser, card, folder):
    """只截取自然播放的画面；同一页面最多四次探测，静止、循环跨界和不同播放器不拼接。"""
    target = motion_target(card)
    platform, code, url = target
    out = dict(post=url, platform=platform, frames=[], observed=datetime.now(timezone.utc).isoformat(),
               status='unavailable', version=1, kind='VIDEO', bound=False)
    if card.get('promo'):
        return dict(out, error='promotion')
    page = await browser.new_page(viewport={'width': 1040, 'height': 1180}, locale='en-US')
    page.set_default_timeout(9000)
    try:
        response = await page.goto(url, wait_until='domcontentloaded', timeout=18000)
        if not response or response.status != 200:
            raise ValueError('not_public')
        await page.locator('video').first.wait_for(state='visible', timeout=8500)
        await page.wait_for_timeout(1300)
        await _dismiss(page)
        video = page.locator('video').first
        await video.scroll_into_view_if_needed(timeout=2300)
        await page.wait_for_timeout(620)
        thumbs = []
        for attempt in range(5):
            if attempt:
                await page.wait_for_timeout(1380 if attempt < 3 else 2460)
            before, length = await _timestamp(video, target)
            # 流媒体分段解码时总长会从容器估算值修正到音视频轨道末端。
            if abs(length - out.setdefault('duration', length)) > .25:
                raise ValueError('clock_reset')
            out['duration'] = max(length, out['duration'])
            if out['frames'] and before < out['frames'][-1]['time'] + 1:
                continue
            raw = await video.screenshot(timeout=2500)
            after, duration = await _timestamp(video, target)
            if not 0 <= after-before < 0.9 or abs(duration-length) > .25:
                continue
            out['duration'] = max(duration, out['duration'])
            thumb = fingerprint(raw)
            if any(not different(thumb, prior) for prior in thumbs):
                continue
            digest = sha256(raw).hexdigest()
            name = f'{platform}-{code}-{digest[:20]}.png'
            dest = folder/name
            if dest.is_symlink():
                raise ValueError('path')
            if not dest.exists():
                with dest.open('xb') as file:
                    file.write(raw)
            if sha256(dest.read_bytes()).hexdigest() != digest:
                raise ValueError('file_changed')
            out['frames'].append(dict(time=round(before, 3), end=round(after, 3), sha256=digest, file=name))
            thumbs.append(thumb)
            if qualified('VIDEO', out['frames']) and before-out['frames'][0]['end'] >= 1:
                return dict(out, status='sampled', bound=True)
        raise ValueError('no_distinct_motion')
    except Exception as exc:
        return dict(out, error=reason(exc))
    finally:
        await page.close()


def valid_motion(record, card, folder):
    """离线重验绑定、时刻、摘要和帧间差异，拦截被替换的附件。"""
    try:
        platform, code, url = motion_target(card)
        if (card.get('promo') or record.get('status') != 'sampled' or record.get('bound') is not True
                or record.get('version') != 1 or record.get('kind') != 'VIDEO'
                or record.get('post') != url or record.get('platform') != platform
                or not qualified('VIDEO', record['frames']) or
                record['frames'][-1]['time'] - record['frames'][0]['end'] < 1):
            return False
        thumbs = []
        for frame in record['frames']:
            expected = f"{platform}-{code}-{frame['sha256'][:20]}.png"
            source = folder/expected
            if (frame['file'] != expected or source.is_symlink() or source.stat().st_size > 6_000_000
                    or (thumbs and frame['time'] < record['frames'][len(thumbs)-1]['end'])
                    or not 0 <= frame['time'] <= frame['end'] <= record['duration'] <= 3600):
                return False
            raw = source.read_bytes()
            thumb = fingerprint(raw)
            if sha256(raw).hexdigest() != frame['sha256'] or any(not different(thumb, old) for old in thumbs):
                return False
            thumbs.append(thumb)
        return True
    except (OSError, ValueError, TypeError, KeyError):
        return False


async def batch(items, folder):
    """只打开一个无登录浏览器，每个原帖关闭页面后再转到下一个。失败原因随原帖存档。"""
    from playwright.async_api import async_playwright
    folder.mkdir(exist_ok=True, parents=True, mode=0o700)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel='chrome', headless=True, args=['--mute-audio'])
        try:
            for tag, card in items:
                if not re.fullmatch('[A-Za-z0-9_-]{1,64}', tag):
                    raise ValueError('bad_tag')
                dest = folder/(tag+'.json')
                if dest.exists():
                    continue
                try:
                    receipt = await asyncio.wait_for(collect_motion(browser, card, folder), timeout=46)
                except Exception as exc:
                    receipt = dict(status='unavailable', error=reason(exc))
                with dest.open('x') as fp:
                    json.dump(receipt, fp)
                print(tag, receipt['status'], receipt.get('error', ''), flush=True)
        finally:
            await browser.close()
