"""跨帖参考库不能改变原始样本，X 图集不得吞掉其他作品或用用户限制补位。"""
from contextlib import nullcontext
from copy import deepcopy
from io import BytesIO
import json

import pytest
from PIL import Image, ImageDraw
from tools import post_media as media, social_watch as watch
from tools.social_receipts import _video
from tools.video_review import public_frames

POST = 'https://x.com/artist/status/2135762758323073345'
PRIOR = 'https://x.com/artist/status/2126096645125521426'
END = '2026-12-29'


def picture(offset):
    """用几何色块模拟静图页，不用任何外部图片。"""
    image = Image.new('RGB',(220,160),'white')
    ImageDraw.Draw(image).rectangle((offset,20,offset+60,120),fill='navy')
    blob = BytesIO()
    image.save(blob,'PNG')
    return blob.getvalue()


def gallery(folder):
    """同一帖第 3 张先解码，第 1 张后加载。回执必须保留各自出处。"""
    folder.mkdir()
    job = media.post_jobs([dict(platform='x',tag='X001',url=POST)])[0]
    rec = dict(job, image_source=POST+'/photo/3', kind='IMG', status='sampled', version=media.VERSION,
               frames=[], paid_label=False, bound=True, observed_at='2026-12-30T00:00:00Z',
               attempts=[],route='x_widget')
    thumbs = []
    for x,num in [(30,3),(98,1)]:
        media.store_frame(folder,rec,picture(x),0,thumbs,photo=POST+'/photo/'+str(num))
    path = folder/(media.stem(rec)+'.json')
    path.write_text(json.dumps(rec))
    return job,rec,path


def test_album_as_one_post(tmp_path):
    """两个静图均可复核，各自链接正确；榜单仍只认一次赞数和一个帖子。"""
    job,rec,path = gallery(tmp_path/'frames')
    assert media.reusable(path,job)
    audit = media.audit([job],path.parent)
    assert audit['platforms']['x'] == dict(posts=1,usable=1,images=1,videos=0,frames=2)
    links = [POST+'/photo/3', POST+'/photo/1']
    assert audit['results'][0]['image_sources']==links
    recovered = public_frames(path.parent)
    assert [recovered[f['file']]['recovery']['source'] for f in rec['frames']]==links
    row = dict(tag='X001',url=POST,platform='x',attempts=[],promo=False)
    assert _video(row,tmp_path)==('photo','',[path.parent/f['file'] for f in rec['frames']])


@pytest.mark.parametrize('bad',[PRIOR+'/photo/2',POST+'/photo/3',POST+'/photo/3?foo=1',
                                POST.replace('artist','other')+'/photo/3',None])
def test_gallery_cannot_borrow_or_repeat(tmp_path,bad):
    """拒绝引用图、重复序号、缺来源、附带参数及重命名带来的重复。"""
    job,rec,path = gallery(tmp_path/'media')
    rec['frames'][1]['photo'] = bad
    assert not media.bound_media(rec)


def fixture():
    """测试中两个帖子都有明确出处，只有当前帖位于比较样本中。"""
    cue = dict(review='virtual_only',allowed=True)
    row = dict(tag='X001',platform='x',canonical=POST,url=POST,hashes=['a'*64,'b'*64],
               files=['frames/a.png','frames/b.png'],promo=False,visual='photo')
    replay = dict(end=END,posts=[row],followups={'open':{'anchors':[{'url':PRIOR}]}})
    review = dict(end=END,references=[dict(cue,watch='open',post=PRIOR,sha256='c'*64)],
                  scenes=[dict(cue,post=POST,tag='X001',hashes=row['hashes'][:])])
    return replay,review


def test_review_checks_post_frames_and_scope(tmp_path):
    """原帖号、首图顺序、每帧指纹、授权和当周范围任一冲突均不得继续。"""
    replay,review = fixture()
    original = deepcopy(replay)
    groups,scenes = watch.prepare(replay,review,tmp_path,tmp_path)
    assert list(groups)==['open'] and [d for d,_ in scenes['X001']]==['a'*64,'b'*64]
    assert replay==original
    for flag in (dict(allowed=False),dict(post=PRIOR),dict(tag='T777'),dict(sensitive=True),
                 dict(real_person=True),dict(no_ai=True),dict(promo=True),dict(product=True),
                 dict(hashes=['f'*64]),dict(hashes=['b'*64,'a'*64]),dict(hashes=['a'*64,'a'*64])):
        bad = deepcopy(review)
        bad['scenes'][0].update(flag)
        with pytest.raises(ValueError):
            watch.prepare(replay,bad,tmp_path,tmp_path)
    replay['posts'][0]['promo']=True
    with pytest.raises(ValueError):
        watch.prepare(replay,review,tmp_path,tmp_path)


def test_previous_and_new_works_are_independent(tmp_path):
    """拒绝同一图片或同一帖换了发布账号的情况。"""
    replay,review = fixture()
    ref=review['references'][0]
    for post,digest in ((PRIOR,'a'*64),(POST,'c'*64),(POST.replace('artist','other'),'c'*64)):
        ref.update(post=post,sha256=digest)
        replay['followups']['open']['anchors'][0]['url'] = post
        with pytest.raises(ValueError):
            watch.prepare(replay,review,tmp_path,tmp_path)


def test_private_album_stops_on_restriction(tmp_path):
    """补取画面须绑定本帖和审核过的摘要。出现平台限制时保留旧统计、停止本次比较。"""
    replay,review = fixture()
    job,rec,path=gallery(tmp_path/'album')
    shot=rec['frames'][1]
    review['scenes'][0]['hashes'].append(shot['sha256'])
    assert watch.prepare(replay,review,tmp_path,tmp_path,path.parent)[1]['X001'][-1][1].name==shot['file']
    path.write_text(json.dumps(dict(rec,status='unavailable',error='login_required')))
    with pytest.raises(ValueError, match='supplement_restricted'):
        watch.prepare(replay,review,tmp_path,tmp_path,path.parent)


def test_second_image_matches_without_text(monkeypatch):
    """只按传入向量对比；封面未命中而第二页命中时，整帖仍只占一个位置。"""
    monkeypatch.setattr(watch,'encoder',nullcontext)
    monkeypatch.setattr(watch,'describe',lambda proc, img:[img[1]]*5)
    refs={'key':[('r',(1.,0.))]}
    rows={'A':[('first',(0.,1.)),('second',(1.,0.))], 'B':[('third',(.6,.8))]}
    report=watch.rank(refs,rows)
    assert report['review_only'] and report['posts']==2
    result=report['results']['key']
    assert [r['tag'] for r in result['first']]==['B','A']
    assert [r['tag'] for r in result['panels']]==['A','B']
    assert result['all'][0]['image']=='second'
    assert result['panels'][0]['score']==1
