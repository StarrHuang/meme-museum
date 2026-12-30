"""审核工作站的公开原帖抽样。仅在无登录态的 Chrome 中截取已显示的画面，不下载视频或音频。"""
import argparse
import asyncio
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import time
from urllib.parse import parse_qs, urlsplit

if __package__:
    from .post_media import (PLAYER, VERSION, X_POST, audit, own_photo, packet_jobs, post_jobs,
                             qualified, reusable, stem, store_frame, targets)
else:
    from post_media import (PLAYER, VERSION, X_POST, audit, own_photo, packet_jobs, post_jobs,
                            qualified, reusable, stem, store_frame, targets)

TT_VIDEO = 'article#one-column-item-0[data-scroll-index="0"] video'
OWN_VIDEO = 'article video:not(article article video)'
WIDGET = 'https://platform.twitter.com/embed/Tweet.html'
DISCLOSED = re.compile(r'\b(paid partnership|sponsored|promoted|advertisement|paid promotion)\b|^\s*(广告|推广)\s*$',
                       re.I | re.M)
TERMINAL = frozenset(('region_restricted', 'verification_required', 'login_required', 'private_post',
                      'wrong_post', 'wrong_player', 'wrong_widget', 'widget_unavailable', 'not_public'))


def sources(data):
    """兼容旧版待核包和视频去重接口。"""
    return {j['video']: j['ids'] for j in packet_jobs(data)}


def reason(exc):
    """不把异常内的请求参数、网页正文、浏览器环境写入日志。"""
    if isinstance(exc, ValueError) and re.fullmatch('[a-z_]{2,42}', str(exc)):
        return str(exc)
    return 'timeout' if type(exc).__name__ == 'TimeoutError' else 'browser_error'


async def visible_likes(page, row):
    """兼容帖内按钮、独立浮层和官方嵌入；核对当前画面、作者、赞数与无障碍文本。"""
    route, post = row['route'], row['post']
    if route not in ('tt_post', 'tt_player') or row.get('error') in TERMINAL:
        return None
    await check_binding(page, row)
    if route == 'tt_player':
        button = page.locator('a[aria-label="Like this post on TikTok"]:visible')
        if await button.count() != 1:
            return None
        raw = (await button.inner_text(timeout=1500)).strip()
    else:
        raw = await page.evaluate(r"""([post,sel])=>{
            const visible=e=>{
                const r=e.getBoundingClientRect();
                return !!(r.width && r.height && r.bottom>0 && r.top<innerHeight &&
                    r.right>0 && r.left<innerWidth && getComputedStyle(e).visibility==='visible');
            };
            const clip=document.querySelector(sel);
            if (!clip || !visible(clip)) return null;
            const b=clip.getBoundingClientRect();
            if (b.top+b.height/2<=0 || b.top+b.height/2>=innerHeight) return null;
            const home=clip.closest('article');
            const owner=new URL(post).pathname.split('/')[1];
            const column=clip.closest('[data-e2e="anchoring-player-column"]');
            const host=column?.querySelector('[data-e2e="anchoring-chrome-host"]');
            const same=host && [...host.querySelectorAll('a[href]')].some(a=>
                a.origin===location.origin && a.pathname==='/'+owner && visible(a));
            const take=(e)=>e?.innerText?.trim();
            const counts=[...home.querySelectorAll('strong[data-e2e="like-count"]')].filter(visible).map(take);
            if (same) {
                const buttons=[...host.querySelectorAll('[data-e2e="like-icon"]')].filter(visible);
                if (buttons.length!==1) return null;
                const button=buttons[0];
                const label=(button.getAttribute('aria-label')||'').match(/^Like video\s+([\d,.]+[KMB]?)\s+likes?$/i);
                const shown=take(button.querySelector('strong[data-e2e="like-count"]'));
                if (!label || label[1]!==shown) return null;
                counts.push(shown);
            }
            return counts.length && new Set(counts).size===1 ? counts[0] : null;
        }""", [post, TT_VIDEO])
    await check_binding(page, row)
    return raw if isinstance(raw, str) and re.fullmatch(r'[0-9][0-9,.]*[KMB]?', raw, re.I) else None


async def x_likes(frame):
    """仅从主帖自身的点赞控件取公开值。保留缩写，避免读到引用帖或评论量。"""
    labels = await frame.locator('article [aria-label^="Like. This post has "]:visible').evaluate_all(
        """els=>els.filter(e=>!e.closest('article')?.parentElement?.closest('article')).map(e=>e.ariaLabel)""")
    if len(labels) == 1:
        match = re.fullmatch(r'Like\. This post has ([0-9][0-9,.]*[KMB]?) likes?', labels[0], re.I)
        if match:
            return match[1]
    return None


async def wait_tiktok(page, direct):
    """识别 HTTP 200 下的地区限制、登录和验证界面，停止该条而不尝试其他入口。"""
    handle = await page.wait_for_function(r"""([selector,direct])=>{
        const body=document.body?.innerText||'';
        const notices=[...document.querySelectorAll('[role="dialog"],[aria-modal=true]')]
          .filter(d=>d.getClientRects().length).map(d=>d.innerText).join(' ');
        if(/drag the slider|verify to continue|captcha|security check|puzzle|verification/i.test(notices))
            return 'verification_required';
        if(/log in to (continue|watch|view)|sign in to continue/i.test(notices)) return 'login_required';
        const video=document.querySelector(selector);
        if(!video && body.length<1000){
            if(/isn.t available in your country or region|not available in your (country|region)/i.test(body))
                return 'region_restricted';
            if(/this (video|account) is private|only approved followers/i.test(body)) return 'private_post';
            if(/has been removed|post was deleted|couldn.t find this video/i.test(body)) return 'not_public';
        }
        if(video?.readyState>=2&&(!direct||document.querySelector('link[rel=canonical]')?.href))
            return 'ready';
        return false;
    }""", arg=[TT_VIDEO if direct else 'video', direct], timeout=20000 if direct else 14000)
    state = await handle.json_value()
    await handle.dispose()
    if state != 'ready':
        raise ValueError(state)


async def check_binding(frame, row, video=False):
    """在采样前后复核目标。排除跳转、推荐、引用和播放器切换。"""
    url = frame.url.split('?')[0]
    route = row['route']
    if route == 'x_widget':
        query = parse_qs(urlsplit(frame.url).query)
        if url != WIDGET or query.get('id') != [X_POST.fullmatch(row['post'])[1]]:
            raise ValueError('wrong_widget')
        links = await frame.evaluate("""() => [...new Set(Array.from(
            document.querySelectorAll('article a:not(article article a)'), a => a.origin+a.pathname)
            .filter(s=>s.includes('/status/')))]""")
        if not any(X_POST.fullmatch(u) and X_POST.fullmatch(u)[1] == query['id'][0] for u in links):
            raise ValueError('wrong_post')
        if video and not await frame.evaluate(r"""([id,sel])=>{
            const v=document.querySelector(sel), article=v?.closest('article');
            return !!article && !article.parentElement?.closest('article') &&
              [...article.querySelectorAll('a')].some(a=>a.closest('article')===article &&
                 a.origin==='https://x.com' && /^\/[A-Za-z0-9_]{1,15}\/status\/\d+$/.test(a.pathname)
                 && a.pathname.endsWith('/status/'+id));
        }""", [query['id'][0], OWN_VIDEO]):
            raise ValueError('ambiguous_video')
    elif route == 'tt_player':
        if url != 'https://www.tiktok.com/player/v1/'+PLAYER.fullmatch(row['video'])[1]:
            raise ValueError('wrong_player')
    elif route == 'tt_post':
        if url != row['post'] or not await frame.evaluate("""([post,sel]) => {
            const canonical=document.querySelector('link[rel=canonical]')?.href?.split('?')[0];
            const videos=document.querySelectorAll(sel);
            return canonical===post && videos.length===1 &&
                videos[0].getBoundingClientRect().height>90;
        }""", [row['post'], TT_VIDEO]):
            raise ValueError('wrong_post')
    else:
        raise ValueError('unbound')


async def guard_overlay(frame, selector, dismiss=True):
    """只关闭明确的字幕提示或滚动教学。验证、登录和未知遮挡均不操作。"""
    state = await frame.evaluate(r"""s=>{
        const v=document.querySelector(s);
        if(!v) return 'no_video';
        const b=v.getBoundingClientRect(), top=document.elementFromPoint(b.left+b.width/2,b.top+b.height/2);
        const panels=[...document.querySelectorAll('[role="dialog"],[aria-modal="true"]')].filter(d=>{
            const r=d.getBoundingClientRect();
            return !d.contains(v) && r.width>0 && r.height>0 && r.left<b.right && r.right>b.left &&
                r.top<b.bottom && r.bottom>b.top;
        });
        const text=panels.map(d=>d.innerText).join(' ');
        if(/drag the slider|verify to continue|captcha|security check|puzzle|verification/i.test(text))
            return 'verification_required';
        if(/log in to (continue|watch|view)|sign in to continue/i.test(text)) return 'login_required';
        if(panels.length && panels.every(d=>/^Captions\b/i.test(d.innerText))) return 'captions_notice';
        if(!top || panels.length || /More videos on TikTok/i.test(document.body.innerText)) return 'overlay';
        if(/Scroll, use the[\s\S]{0,200}browse your feed/i.test(document.body.innerText))
            return 'feed_tutorial';
        return 'clear';
    }""", selector)
    if state == 'feed_tutorial' and dismiss and selector == TT_VIDEO:
        # 该提示盖在播放器上，但没有 dialog 角色。只允许其自身的唯一确认键。
        button = frame.get_by_role('button', name='Got it', exact=True)
        if await button.count() == 1 and await button.evaluate(r"""el=>{
            for(let i=0;i<6 && el && el.tagName!=='MAIN';i++,el=el.parentElement){
                const t=el.innerText.trim();
                if(/^Scroll, use the[\s\S]{0,200}browse your feed\.?\s*Got it$/i.test(t))return true;
            }
            return false;
        }"""):
            await button.click(timeout=2500)
            await button.wait_for(state='hidden', timeout=3000)
            await getattr(frame, 'page', frame).mouse.move(1, 1)
            return await guard_overlay(frame, selector, False)
    if state == 'captions_notice' and dismiss:
        # 只退出普通字幕提示，不更改字幕偏好。登录、验证或其他弹窗一律不触碰。
        for panel in await frame.locator('[role="dialog"]:visible,[aria-modal="true"]:visible').all():
            # 字幕标题后面可能紧跟另一个文本节点，不能用合并后的 textContent 判断。
            text = (await panel.inner_text(timeout=1500)).strip()
            if not re.match(r'^Captions\b', text, re.I):
                continue
            close = panel.locator('[aria-label="Close_button"]')
            if await close.count() == 1 and await close.is_visible():
                await close.click(timeout=1800)
                await panel.wait_for(state='hidden', timeout=2200)
                await getattr(frame, 'page', frame).mouse.move(1, 1)
                return await guard_overlay(frame, selector, False)
    if state != 'clear':
        raise ValueError(state)


async def read_video(page, frame, selector, folder, row):
    """实测解码时间后截取播放器内画面，丢弃拖动、遮挡、重复及抖动帧。"""
    if await frame.locator(selector).count() != 1:
        raise ValueError('ambiguous_video')
    video = frame.locator(selector)
    await check_binding(frame, row, True)
    if row['route'] == 'x_widget':
        play = frame.get_by_role('button', name=re.compile(r'^Play Video', re.I))
        if await play.count() == 1 and await play.is_visible():
            await play.click(timeout=5000)
    await page.mouse.move(1, 1)
    await frame.wait_for_function("""s=>{const v=document.querySelector(s);
        return v && v.readyState>=2 && v.videoWidth>=120 && v.videoHeight>=96 &&
        v.getBoundingClientRect().height>=96 && Number.isFinite(v.duration)}""",
                                  arg=selector, timeout=22000)
    duration = await video.evaluate('v=>v.duration')
    if not 0 < duration <= 3600:
        raise ValueError('bad_duration')
    row.update(kind='VIDEO', duration=round(duration, 3))
    thumbs = []
    # 约一秒的片段把首末目标靠近两端，使用真实时间，不拼接重复播放。
    for target in targets(duration, row['route'] == 'x_widget'):
        try:
            presented = await asyncio.wait_for(video.evaluate("""async (v,t)=>{
                const short=v.duration<1.5;
                v.muted=true; v.playbackRate=short ? 0.25 : 0.5;
                const stamp=short && v.requestVideoFrameCallback ? new Promise(resolve=>{
                    const onFrame=(_,m)=>{
                        if(v.seeking || m.mediaTime<t-.08 || m.mediaTime>t+.15) {
                            v.requestVideoFrameCallback(onFrame);
                        } else resolve(m.mediaTime);
                    };
                    v.requestVideoFrameCallback(onFrame);
                }) : null;
                v.currentTime=t; await v.play();
                return stamp;
            }""", target), 10)
            await frame.wait_for_function("""([s,t])=>{
                let v=document.querySelector(s);
                return v && !v.seeking && v.readyState>=2 && !v.paused &&
                       v.currentTime>=t-0.10 && v.currentTime<t+1.3
            }""", arg=[selector, target], timeout=10500)
            await frame.evaluate('()=>new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(()=>ok())))')
            await check_binding(frame, row, True)
            await guard_overlay(frame, selector)
            await page.mouse.move(1, 1)
            start = await video.evaluate('v=>v.currentTime')
            raw = await video.screenshot(type='png', timeout=5000)
            stamp, length, active = await video.evaluate('v=>[v.currentTime,v.duration,!v.seeking && v.readyState>=2]')
            await guard_overlay(frame, selector, False)
            if (not active or not math.isfinite(stamp) or abs(length-duration) > .05
                    or not 0 <= stamp-start <= .65 or abs(stamp-target) > 1.5):
                raise ValueError('seek_mismatch')
            if presented is not None and abs(presented-stamp) > .15:
                raise ValueError('seek_mismatch')
            store_frame(folder, row, raw, presented if presented is not None else (start+stamp)/2, thumbs)
        except Exception as exc:
            error = reason(exc)
            if error in {'wrong_post', 'ambiguous_video', 'wrong_player', 'wrong_widget', 'verification_required', 'login_required'}:
                raise
            row.setdefault('dropped', []).append(error)
            if error == 'captions_notice' and row['dropped'].count(error) >= 2:
                break
            if row['dropped'].count('timeout') >= 2:
                break
    await check_binding(frame, row, True)
    row['bound'] = True
    if not qualified('VIDEO', row['frames']):
        raise ValueError('insufficient_motion' if row['frames'] else 'no_valid_frames')


async def read_x(page, job, folder, row):
    """仅使用 X 官方嵌入和目标原帖绑定的图像，视频封面从不计为图片。"""
    post = job['post']
    if not X_POST.fullmatch(post):
        raise ValueError('wrong_post')
    await page.set_content(
        '<!doctype html><meta charset="utf-8"><blockquote class="twitter-tweet" '
        f'data-conversation="none" data-dnt="true"><a href="{post}">X</a></blockquote>'
        '<script async src="https://platform.twitter.com/widgets.js"></script>',
        wait_until='domcontentloaded')
    number = X_POST.fullmatch(post)[1]
    photos = f'article a[href*="/status/{number}/photo/"] img:not(article article img)'
    widget = page.frame_locator('iframe[id^="twitter-widget-"]')
    await widget.locator('body').wait_for(state='attached', timeout=80000)
    await widget.locator('article, video').or_(
        widget.get_by_text(re.compile(r'^(Not found|This post is unavailable\.?)$', re.I))
    ).first.wait_for(state='attached', timeout=78000)
    frames = [f for f in page.frames if f.url.split('?')[0] == WIDGET]
    if len(frames) != 1:
        raise ValueError('wrong_widget')
    frame = frames[0]
    body = await frame.locator('body').inner_text()
    if re.search(r'^(Not found|This post is unavailable\.?)$', body.strip(), re.I):
        raise ValueError('widget_unavailable')
    await check_binding(frame, row)
    row['paid_label'] = bool(DISCLOSED.search(body))
    row['likes'] = await x_likes(frame)
    # 引用帖的缩略图有时比主帖播放器更早就绪。只等待绑定在当前顶层文章的媒体。
    try:
        await frame.wait_for_function("""s=>!!document.querySelector(s)""",
                                      arg=OWN_VIDEO+', '+photos, timeout=42000)
    except Exception as exc:
        if reason(exc) == 'timeout':
            raise ValueError('no_own_media') from exc
        raise
    if await frame.locator(photos).count() == 0:
        if await frame.locator(OWN_VIDEO).count() == 0:
            raise ValueError('no_own_media')
        return await read_video(page, frame, OWN_VIDEO, folder, row)
    row['kind'] = 'IMG'
    await frame.wait_for_function("""s=>[...document.querySelectorAll(s)].some(i=>
        i.complete && i.naturalWidth>=120 && i.naturalHeight>=96 && i.clientWidth>=96)""",
                                  arg=photos, timeout=25000)
    # 首个加载完成的是漫画中哪一格并不固定。等可见的同帖图集，逐图留存原链接。
    thumbs = []
    if await frame.locator(photos).count() > 1:
        try:
            await frame.wait_for_function("""s=>[...document.querySelectorAll(s)].slice(0,8)
                .every(i=>i.complete || i.clientWidth<96)""", arg=photos, timeout=6000)
        except Exception as exc:
            if reason(exc) != 'timeout':
                raise
    for img in (await frame.locator(photos).all())[:8]:
        info = await img.evaluate("""i=>[i.closest('a')?.href.split('?')[0], i.complete,
             i.naturalWidth,i.naturalHeight,i.clientWidth,i.clientHeight,i.currentSrc]""")
        link, loaded, w, h, cw, ch, url = info
        if (not loaded or min(w, h, cw, ch) < 96
                or not own_photo(post, link)
                or not re.fullmatch(r'https://pbs\.twimg\.com/media/[\w.-]+', url.split('?')[0])):
            continue
        try:
            # 原图元素常常伸出卡片的裁切区域。按展示图片的链接区域截屏，排除下方互动栏。
            anchor = img.locator('xpath=ancestor::a[1]')
            box = await anchor.bounding_box(timeout=3500)
            if not box or min(box['width'], box['height']) < 96:
                continue
            raw = await anchor.screenshot(type='png', timeout=5000)
            if await img.evaluate("i=>[i.currentSrc,i.closest('a')?.href.split('?')[0]]") != [url, link]:
                continue
            await check_binding(frame, row)
            store_frame(folder, row, raw, 0, thumbs, photo=link)
        except Exception as exc:
            if reason(exc) not in ('bad_size', 'blank', 'duplicate_content', 'timeout'):
                raise
            row.setdefault('dropped', []).append(reason(exc))
    if row['frames']:
        await check_binding(frame, row)
        row.update(bound=True, image_source=row['frames'][0]['photo'], display_checked=True)
        return
    raise ValueError('no_decoded_photo')


async def read_tiktok(page, job, folder, row):
    """先查可用的原帖或播放器，等待明确视频和原帖规范链接后再取样。"""
    direct = row['route'] == 'tt_post'
    ident = PLAYER.fullmatch(job['video'])[1]
    address = ('https://www.tiktok.com/player/v1/'+ident+
               '?autoplay=1&muted=1&controls=0&description=0&music_info=0&rel=0')
    if direct:
        address = job['post']
    response = await page.goto(address, wait_until='domcontentloaded', timeout=24000)
    if not response or response.status != 200:
        raise ValueError('not_public')
    try:
        await wait_tiktok(page, direct)
    except Exception as exc:
        if (not direct and reason(exc) == 'timeout'
                and await page.get_by_text('Watch this video on TikTok', exact=True).count()):
            raise ValueError('player_redirect') from exc
        raise
    root = page.locator('article#one-column-item-0' if direct else 'body')
    row['paid_label'] = bool(DISCLOSED.search(await root.inner_text()))
    if direct:
        await page.wait_for_function('''()=> {
            const first=document.querySelector('article#one-column-item-0');
            return first?.querySelector('[data-e2e="like-count"], button[aria-label="Pause"]')
                || first?.closest('[data-e2e="anchoring-player-column"]')?.querySelector(
                    '[data-e2e="anchoring-chrome-host"] [data-e2e="like-count"]')
                || first?.querySelector('video')?.currentTime>=1 || document.querySelector('[role="dialog"]');
        }''', timeout=4500)
        host = page.locator('[data-e2e="anchoring-chrome-host"]:visible')
        if await host.count() == 1:
            row['paid_label'] |= bool(DISCLOSED.search(await host.inner_text(timeout=1500)))
    await read_video(page, page, TT_VIDEO if direct else 'video', folder, row)
    if direct:
        row['guide_checked'] = True
    row['paid_label'] |= bool(DISCLOSED.search(await root.inner_text()))


async def collect(browser, job, folder, widget_context=None):
    """不同来源的画面和时间不得混拼。未确认完成时记录各次原因供重试。"""
    attempts = []
    routes = ['x_widget'] if job['platform'] == 'x' else (
        ['tt_post', 'tt_player'] if job['post'] else ['tt_player'])
    for route in routes:
        row = dict(job, frames=[], status='unavailable', route=route, bound=False,
                   version=VERSION, attempts=attempts, observed_at=datetime.now(timezone.utc).isoformat())
        started = time.monotonic()
        viewport = {'width': 360, 'height': 640} if route == 'tt_player' else {'width': 840, 'height': 1150}
        if route == 'x_widget' and widget_context is not None:
            page = await widget_context.new_page()
        else:
            page = await browser.new_page(viewport=viewport, locale='en-US')
        page.set_default_timeout(16000)
        try:
            getter = read_x if route == 'x_widget' else read_tiktok
            await asyncio.wait_for(getter(page, job, folder, row), 215 if route == 'x_widget' else 95)
            if not row['bound'] or not qualified(row.get('kind'), row['frames']):
                raise ValueError('unbound')
            row['status'] = 'sampled'
        except Exception as exc:
            row['error'] = reason(exc)
            if row['frames']:
                row['status'] = 'insufficient'
        finally:
            if job['platform'] == 'tiktok':
                try:
                    row['likes'] = await visible_likes(page, row)
                except Exception:
                    row['likes'] = None
            await page.close()
            attempts.append(dict(route=route, result=row.get('error', 'sampled'),
                                 seconds=round(time.monotonic()-started, 2), dropped=row.get('dropped', []),
                                 count=len(row['frames'])))
        if row['status'] == 'sampled' or row.get('paid_label') or row.get('error') in TERMINAL:
            break
        # 原帖已打开时，保留可核验的部分帧和失败原因，避免重定向页覆盖记录。
        if row.get('duration') or row.get('dropped'):
            break
    return row


async def sample(browser, url, folder):
    """兼容外部调用者传入的单个 TikTok 播放器。"""
    if not PLAYER.fullmatch(url):
        raise ValueError('invalid_player')
    return await collect(browser, dict(platform='tiktok', video=url, post='', ids=[]), folder)


def retryable(row):
    """网络抖动和非敏感遮挡可稍后复测。已验证、过短或访问受限时不追加尝试。"""
    if (row['status'] == 'sampled' or row.get('paid_label') or row.get('duration', 2) < 1
            or any(t['result'] in TERMINAL for t in row['attempts'])):
        return False
    return any(t['result'] in ('timeout', 'browser_error', 'no_own_media')
               or set(t.get('dropped', [])) & {'timeout', 'overlay', 'captions_notice', 'feed_tutorial', 'seek_mismatch'}
               for t in row['attempts'])


def restricted(dest, job):
    """断点续跑保留原帖的隐私、登录、地区和验证停止状态，同一批次不反复访问。"""
    if not dest.is_file() or dest.is_symlink() or dest.stat().st_size > 262144:
        return False
    try:
        row = json.loads(dest.read_text())
        return (row['video'] == job['video'] and row['post'] == job['post']
                and row['platform'] == job['platform'] and row['status'] in ('unavailable', 'insufficient')
                and row['error'] in ('private_post', 'verification_required', 'login_required',
                                     'widget_unavailable', 'region_restricted', 'not_public'))
    except (ValueError, TypeError, KeyError, OSError):
        return False


async def capture(packets, folder, limit, workers=1, retries=1):
    """一个浏览器、最多两个一次性页面。按条回写，完整且可验证的条目跳过。"""
    from playwright.async_api import async_playwright
    jobs = (post_jobs(packets) if isinstance(packets, list) else packet_jobs(packets))[:limit]
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel='chrome', headless=True, args=['--mute-audio'])
        # 同批 X 帖共用临时缓存，关闭浏览器后不保留任何登录信息。TikTok 仍然逐帖隔离。
        widget = (await browser.new_context(viewport={'width': 840, 'height': 1150}, locale='en-US')
                  if any(j['platform'] == 'x' for j in jobs) else None)

        async def worker(queue, later):
            """受控并发，不为整批创建页面或缓存原帧。"""
            for job, history in queue:
                dest = folder/(stem(job)+'.json')
                if dest.is_symlink():
                    raise ValueError('path')
                if reusable(dest, job):
                    print(job['ids'][0], 'reused', flush=True)
                    continue
                if restricted(dest, job):
                    print(job['ids'][0], 'restricted', flush=True)
                    continue
                row = await collect(browser, job, folder, widget)
                row['attempts'] = history + row['attempts']
                if retryable(row):
                    later.append((job, row['attempts']))
                temp = dest.with_suffix('.'+os.urandom(5).hex()+'.part')
                with temp.open('x') as f:
                    json.dump(row, f)
                temp.replace(dest)
                print(job['ids'][0], row['route'], row['status'], len(row['frames']),
                      row.get('error', ''), flush=True)
        try:
            todo = [(j, []) for j in jobs]
            for _ in range(1 + min(1, max(0, retries))):
                if not todo:
                    break
                queue, todo = iter(todo), []
                await asyncio.gather(*(worker(queue, todo) for _ in range(min(2, max(1, workers)))))
        finally:
            await browser.close()


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('queue', type=Path, help='待核包或按平台、原帖链接和匿名编号组成的 JSON 数组')
    parser.add_argument('folder', type=Path)
    parser.add_argument('--limit', type=int, default=30)
    parser.add_argument('--workers', type=int, default=1, choices=(1, 2))
    parser.add_argument('--retries', type=int, default=1, choices=(0, 1), help='瞬时错误在首轮结束后重试一次')
    parser.add_argument('--audit-only', action='store_true', help='不联网，核对输入中的全部帖子和已保存帧')
    args = parser.parse_args()
    data = json.loads(args.queue.read_text())
    if args.audit_only:
        jobs = post_jobs(data) if isinstance(data, list) else packet_jobs(data)
        print(json.dumps(audit(jobs, args.folder), ensure_ascii=False))
    else:
        args.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        asyncio.run(capture(data, args.folder, max(0, args.limit), args.workers, args.retries))
