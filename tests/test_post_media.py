"""本地回归公开原帖与画面的绑定、短视频边界、失败重试和审核出口。"""
import asyncio
from io import BytesIO
import json

import pytest
from PIL import Image, ImageDraw

from tools.post_media import (VERSION, audit, bound_media, fingerprint, own_photo, packet_jobs, post_jobs,
                              qualified, reusable, stem, store_frame, targets)
from tools.video_frames import DISCLOSED, TT_VIDEO, guard_overlay, restricted, retryable, sources
from tools.video_review import public_frames

ID = '7123456789123456789'
TT = 'https://www.tiktok.com/@example/video/'+ID
EMBED = 'https://www.tiktok.com/embed/v2/'+ID
X = 'https://x.com/art/status/'+ID


def frame(x):
    """方块横移，获得可复算的明显差异。"""
    im = Image.new('RGB', (300, 200), 'white')
    ImageDraw.Draw(im).rectangle((x,60,x+64,140),fill='navy')
    raw = BytesIO()
    im.save(raw,format='PNG')
    return raw.getvalue()


def test_linked_queues_and_separate_ids():
    """周榜、公开目录及人工初筛输出可直接使用，同编号不同平台不会合并。"""
    q = dict(pending=[
        dict(id='ab',permalink=TT,events=[dict(video=EMBED)]),
        dict(id='cd',events=[dict(video=EMBED,post=TT)]),
        dict(platform='x',permalink=X,code=ID),
        dict(platform='tiktok',permalink=TT,code=ID),
        dict(platform='instagram',permalink='https://www.instagram.com/p/other/'),
    ])
    a,b=packet_jobs(q)
    assert a['post']==TT and b['post']==X
    assert stem(a)==ID and stem(b)=='x-'+ID
    assert sources(q)=={EMBED:sorted(['ab','cd',ID]),X:[ID]}
    assert packet_jobs(dict(pending=[dict(id='e',events=[dict(video=EMBED,post=TT+'0')])]))[0]['post']==''
    assert not packet_jobs(dict(pending=[dict(id='a',events=[dict(video=EMBED,disclosed=True)])]))
    assert not post_jobs([dict(platform='x',url=X),dict(platform='x',url=X,product=True)])
    assert not packet_jobs(dict(pending=[dict(id='ad',promotion=True,events=[dict(post=X)])]))


def test_audit_keeps_every_job_and_rechecks_source(tmp_path):
    """缺片、错误状态和篡改摘要均不能抬高分子。图帖来源须随私有切片保留。"""
    jobs = post_jobs([dict(platform='x', url=X), dict(platform='tiktok', url=TT)])
    job = jobs[0]
    row = dict(job, kind='IMG', frames=[], route='x_widget', image_source=X+'/photo/1',
               status='sampled', version=VERSION, bound=True, paid_label=False,
               observed_at='2026-12-29T00:00:00Z')
    store_frame(tmp_path, row, frame(110), 0, [])
    dest = tmp_path/(stem(job)+'.json')
    dest.write_text(json.dumps(row))
    other = tmp_path/(stem(jobs[1])+'.json')
    result = audit(jobs, tmp_path)
    assert [r['result'] for r in result['results']] == ['usable', 'missing']
    assert result['platforms']['x'] == dict(posts=1, usable=1, frames=1, images=1, videos=0)
    assert result['platforms']['tiktok']['posts'] == 1
    assert next(iter(public_frames(tmp_path).values()))['recovery']['source'] == X+'/photo/1'
    other.write_text(json.dumps(dict(jobs[1], status='unavailable', error='usable')))
    (tmp_path/row['frames'][0]['file']).write_bytes(frame(73))
    result = audit(jobs, tmp_path)
    assert [r['result'] for r in result['results']] == ['invalid_receipt', 'unavailable']
    assert not any(s['usable'] for s in result['platforms'].values())
    with pytest.raises(ValueError):
        public_frames(tmp_path)
    dest.write_text('[]')
    assert not reusable(dest, job)


@pytest.mark.parametrize('url',[TT+'?a=1',X+'?ref=1','https://x.com.fake.net/art/status/'+ID,
                                X+'/photo/1','https://example.org','http://127.0.0.1/a'])
def test_invalid_urls(url):
    """只允许固定格式的公开永久链接。"""
    with pytest.raises(ValueError):
        post_jobs([dict(platform='tiktok'if 'tiktok'in url else'x',url=url)])


def test_no_ambiguous_owner():
    """链接冲突不盲选，官方组件更名后仍须原帖编号一致。"""
    changed=X.replace('/art/','/studio/')
    with pytest.raises(ValueError):
        post_jobs([dict(platform='x',url=X),dict(platform='x',url=changed)])
    assert own_photo(X,changed+'/photo/1')
    assert not own_photo(X,changed+'0/photo/1')
    assert not own_photo(X,changed.replace('x.com','example.org')+'/photo/1')
    assert not own_photo(X,changed+'/video/1')


def test_quality_and_short_video(tmp_path):
    """静帧、错误时序和零点几秒的抖动不能算动图，同画面定格只能占一张。"""
    with pytest.raises(ValueError,match='blank'):
        fingerprint(frame(-100))
    job=post_jobs([dict(platform='tiktok',permalink=TT)])[0]
    row=dict(job,kind='VIDEO',frames=[],version=VERSION,status='sampled',route='tt_post',bound=True,
             duration=1.17,paid_label=False)
    thumbs=[]
    store_frame(tmp_path,row,frame(40),0,thumbs)
    with pytest.raises(ValueError,match='duplicate_content'):
        store_frame(tmp_path,row,frame(40),1.1,thumbs)
    store_frame(tmp_path,row,frame(150),.85,thumbs)
    assert not qualified('VIDEO',row['frames'])
    store_frame(tmp_path,row,frame(150),1.04,thumbs)
    assert len(thumbs)==2 and row['later_keyframe']
    assert qualified('VIDEO',row['frames']) and not bound_media(row)
    row['guide_checked']=True
    assert bound_media(row)
    assert not bound_media(dict(row,post=TT+'0'))
    assert not bound_media(dict(row,duration=.8))
    assert not bound_media(dict(row,platform='x'))
    assert not bound_media(dict(row,frames=row['frames'][::-1]))
    assert not bound_media(dict(row,frames=row['frames']*2))
    assert not bound_media(dict(row,kind='IMG'))
    assert not qualified('VIDEO',[dict(time=0,sha256='4'*64),dict(time=True,sha256='5'*64)])
    dest=tmp_path/(ID+'.json')
    dest.write_text(json.dumps(row))
    assert reusable(dest,job)
    assert len(public_frames(tmp_path))==2
    assert not reusable(dest,dict(job,post=TT+'1'))
    (tmp_path/row['frames'][0]['file']).write_bytes(frame(100))
    assert not reusable(dest,job)
    assert targets(1.17, True)[0]==0
    assert 0<targets(20,True)[1]-targets(20,True)[0]<2


def test_photo_proof_and_ad_label(tmp_path):
    """图帖恰好一张，引用图和有推广披露的内容不得进入导出工具。"""
    job=post_jobs([dict(platform='x',permalink=X)])[0]
    row=dict(job,kind='IMG',version=VERSION,frames=[],status='sampled',route='x_widget',bound=True,
             paid_label=True,image_source=X+'/photo/1')
    store_frame(tmp_path,row,frame(72),0,[])
    assert bound_media(row)
    assert not bound_media(dict(row,image_source=X+'0/photo/1'))
    dest=tmp_path/(stem(job)+'.json')
    dest.write_text(json.dumps(row))
    assert public_frames(tmp_path)=={}
    assert DISCLOSED.search('Paid Partnership')
    assert DISCLOSED.search('Sponsored')
    assert DISCLOSED.search('作品\n广告')
    assert not DISCLOSED.search('A drawing by a friend')
    assert not retryable(dict(row,status='unavailable',attempts=[dict(result='timeout')]))


@pytest.mark.parametrize('reason',['region_restricted','login_required','verification_required','private_post'])
def test_stops_survive_resume(tmp_path,reason):
    """即使前面有超时或字幕提示，最终访问限制仍须优先。"""
    job=post_jobs([dict(platform='tiktok',permalink=TT)])[0]
    row=dict(job,status='unavailable',error=reason,attempts=[dict(result='timeout'),dict(result=reason)])
    dest=tmp_path/(ID+'.json')
    dest.write_text(json.dumps(row))
    assert restricted(dest,job) and not retryable(row)
    assert not restricted(dest,dict(job,post=TT+'1'))
    assert retryable(dict(row,error='timeout',attempts=[dict(result='timeout')]))


def test_guard_rejects_protected_and_unsolicited_prompts():
    """未知提示和访问门槛没有任何操作。截图之后若新出现遮挡，也不能把该帧纳入。"""
    class Notice:
        """仅提供检查接口，一旦尝试触碰页面就会失败。"""
        async def evaluate(self,script,selector):
            """模拟页面给出的遮挡状态。"""
            return self.state
    page=Notice()
    for state in ('verification_required','login_required','overlay','feed_tutorial','captions_notice'):
        page.state=state
        with pytest.raises(ValueError,match=state):
            asyncio.run(guard_overlay(page,TT_VIDEO,dismiss=False))
        if state in ('verification_required','login_required','overlay'):
            with pytest.raises(ValueError,match=state):
                asyncio.run(guard_overlay(page,TT_VIDEO))
