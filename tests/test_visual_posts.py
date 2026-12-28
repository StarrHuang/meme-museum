"""验证原帖审查与榜单隔离、中文新线索发现，以及独立对照图。"""
from datetime import date, timedelta
from pathlib import Path
from hashlib import sha256
import json
import pytest
from PIL import Image
from museum import create_app, LOCALES
from museum.intake import chinese_packets, scan, admit
from museum.english import current
from museum.models import db, Entry
from museum.observations import publish, recent_posts
from tools.recall_batch import render

END=date(2026,12,27)


def evidence(**changes):
    """生成不含任何原帖正文或账号数据的测试回执。"""
    row=dict(slug='blue-ghost',matched_slug='blue-ghost',tag='T1',date='2026-12-27T00:00:00Z',
             platform='instagram',permalink='https://www.instagram.com/reel/Abcd00/?igsh=discard',
             status='pending',disclosed=False,likes='2.4K',kind='VIDEO',model='gemini-test',
             product=False,real_person=False,promotion=False,screened=True,identity_verified=True,
             safe=True,reviewed=True,frames=[dict(time=0,sha256='a'*64),dict(time=4,sha256='b'*64)])
    return dict(row,**changes)


@pytest.mark.parametrize('change',[dict(promotion=True),dict(real_person=True),dict(product=True),dict(status='unknown'),
    dict(disclosed=True),dict(matched_slug='other'),dict(identity_verified=False),dict(model=''),dict(reviewed=False),
    dict(frames=[dict(time=0,sha256='b'*64)]),dict(frames=[dict(time=0,sha256='a'*64),dict(time=0.9,sha256='b'*64)]),
    dict(frames=[dict(time=0,sha256='a'*64),dict(time=3,sha256='a'*64)])])
def test_review_rejects_unsafe_batches(tmp_path,change):
    """一条有疑点就不落库，防止绕过视频和推广检查。"""
    with pytest.raises(ValueError):
        publish(tmp_path,[evidence(),evidence(**change)],END,True)
    assert not recent_posts(tmp_path,END)


def test_post_isolation(tmp_path):
    """重复导入不产生计分，未公开身份不显示，媒体哈希及追踪参数不得泄露。"""
    row=evidence(caption='private',rank=1)
    assert publish(tmp_path,[row],END)['added']==1 and not recent_posts(tmp_path,END)
    assert publish(tmp_path,[row,row],END,True)['added']==1
    assert publish(tmp_path,[row],END,True)['added']==0
    with pytest.raises(ValueError):
        publish(tmp_path,[evidence(slug='other',matched_slug='other')],END,True)
    assert not recent_posts(tmp_path,END+timedelta(days=7))
    assert not current([],tmp_path,END)['posts']
    app=create_app(dict(TESTING=True,DATA_DIR=str(tmp_path),SQLALCHEMY_DATABASE_URI='sqlite://'))
    with app.app_context():
        db.create_all()
        packet=scan(tmp_path,END)[0]
        assert packet['kind']=='visual-post' and packet['best'] is None
        pic=tmp_path/'img.png'
        Image.new('RGB',(200,160),'cyan').save(pic)
        raw=pic.read_bytes()
        image='https://piapro.net/intl/images/ch_img_demo.png'
        def fetch(url,limit):
            """按地址返回测试图或含原图的页面。"""
            return (raw,'image/png') if url==image else (b'<img src="images/ch_img_demo.png">','text/html')
        card=dict(id=packet['id'],slug='blue-ghost',names=dict.fromkeys(LOCALES,'Blue Ghost'),
            summaries=dict.fromkeys(LOCALES,'Description'),kind='character',decision='verified',
            origin=packet['events'][0]['url'],page='https://piapro.net/intl/en_character.html',
            evidence='https://example.org/ghost',image=image,sha256=sha256(raw).hexdigest(),
            credit='publisher',version='test',viewed=True,safe=True,real_person=False,
            visual='blue ghost under a tree',model='gemini-test',screened=True,product=False,paid_label=False,
            independent=True,identity_verified=True,visual_identity_confirmed=True)
        with pytest.raises(ValueError,match='unverified post'):
            admit(dict(card,slug='mismatch'),packet,fetch)
        assert admit(card,packet,fetch)=='new'
        result=current(Entry.query.all(),tmp_path,END)
        assert not result['rows'] and not scan(tmp_path,END)
        posts=result['posts']
        assert posts['blue-ghost'][0]['likes']=='2.4K'
        assert all(x not in json.dumps(posts) for x in ('igsh','private','sha256','rank'))


def test_zh_cues(tmp_path):
    """单日创作线索及跨日事件可脱离馆藏被发现，不接纳推广和榜外位置。"""
    first=dict(board='bilibili',day='2026-12-27',rows=[[1,'蓝精灵手绘',40],[2,'卡通折扣码',20],[3,'新话题',1]])
    from museum.social import BOARDS
    first['board']=next(iter(BOARDS))
    days={first['board']+'/'+d:dict(first,day=d,rows=rows)
          for d,rows in [('2026-12-27',first['rows']),('2026-12-26',[[1,'新话题',5]]),('2026-12-25',[[2,'伪造动画',5]])]}
    packets=chinese_packets(days,[],END)
    assert {p['title']:p['days'] for p in packets}=={'蓝精灵手绘':1,'新话题':2}


def test_disjoint_queries(tmp_path):
    """同一画面换名不得进入盲测，查询产物不泄露真实角色名。"""
    def row(tag,color):
        """生成带有已知摘要的图片。"""
        p=tmp_path/(tag+'.png')
        Image.new('RGB',(50,60),color).save(p)
        return dict(path=str(p),tag=tag,slug='capylulu',sha256=sha256(p.read_bytes()).hexdigest())
    data=dict(reference=[row('R1','red')],queries=[row('Q1','red')])
    with pytest.raises(ValueError,match='重复样本'):
        render(data,tmp_path/'bad')
    data['queries']=[row('Q1','green')]
    render(data,tmp_path/'batch')
    assert sorted(x.name for x in (tmp_path/'batch').iterdir())==['Q1.png','prompts.json','reference.png']
