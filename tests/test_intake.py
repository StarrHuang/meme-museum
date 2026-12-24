"""验证从零馆藏发现到限制权限基础档案的流程。"""
from datetime import date
from io import BytesIO
from hashlib import sha256
import pytest
from PIL import Image
from museum import create_app, LOCALES
from museum.models import Entry,db
from museum.intake import discover, admit
from museum.english import video_ids,current

END=date(2026,12,23)


def source(title='Blue Ghost meme'):
    """构造可定位且不依赖馆藏的公开榜单。"""
    return {'tiktok/searches/2026-12-23':dict(board='tiktok/searches',day=str(END),rows=[[1,title,None]])}


def receipt(packet):
    """用测试像素验证原图哈希，无需请求外部站点。"""
    b=BytesIO()
    Image.new('RGB',(150,200)).save(b,'PNG')
    raw=b.getvalue()
    card=dict(id=packet['id'],kind='template',slug='blue-ghost',decision='verified',viewed=True,safe=True,
              independent=True,identity_verified=True,real_person=False,model='gemini-test',visual='blue example in front of a tree',
              origin='https://a.example/post',evidence='https://b.example/info',credit='test',version='test image',
              page='https://b.example/image',image='https://i.imgflip.com/abc.png',sha256=sha256(raw).hexdigest(),
              names=dict.fromkeys(LOCALES,'Blue Ghost'),summaries=dict.fromkeys(LOCALES,'A test.'))
    return card,lambda *args:(raw,'image/png')


@pytest.fixture
def site(tmp_path):
    """隔离数据库与审核文件。"""
    app=create_app(dict(TESTING=True,SECRET_KEY='test',SQLALCHEMY_DATABASE_URI='sqlite://',DATA_DIR=str(tmp_path)))
    with app.app_context():
        db.create_all()
        yield app


def test_new_identity(site):
    """空库可建档，重复安全，权限不继承，排名不可由回执填写。"""
    packet=discover(source(),[],END)[0]
    c,fetch=receipt(packet)
    c['rank']=72
    assert admit(c,packet,fetch)=='new'
    assert admit(c,packet,fetch)=='known'
    entry=Entry.query.one()
    assert entry.status=='basic' and not any(entry.details[x] for x in ('allow_ai','allow_remix','allow_story'))
    assert entry.details['discovery']['rank']==1
    assert c['image'] in site.test_client().get('/memes/en/wiki/blue-ghost/').text


def test_reject_invalid_receipts(site):
    """真人、错图、错摘要和未核验来源不能建档。"""
    packet=discover(source(),[],END)[0]
    c,fetch=receipt(packet)
    for change in [dict(id='bad'),dict(real_person=True),dict(safe=False),dict(sha256='bad'),
                   dict(image='https://example.org/x'),dict(evidence=c['origin']),dict(viewed=False)]:
        with pytest.raises(ValueError):
            admit({**c,**change},packet,fetch)
    assert not Entry.query.count()


def test_media_discovery_without_title(site,tmp_path):
    """无名称的短视频只在独立盲核后计入对应视频，不能把任意文字当作别名。"""
    import json
    url='https://www.tiktok.com/embed/v2/1234567890123456789'
    videos=video_ids(f'| 1 | [hey]({url}) | 50 |')
    data={'tiktok/videos-us/2026-12-23':dict(board='tiktok/videos-us',day=str(END),rows=[[1,'hey',50]],videos=videos)}
    p=discover(data,[],END)[0]
    assert p['kind']=='video'
    c,fetch=receipt(p)
    with pytest.raises(ValueError):
        admit(c,p,fetch)
    assert admit(dict(c,video=url,frame_sha256='a'*64),p,fetch)=='new'
    (tmp_path/'english-days.json').write_text(json.dumps(data))
    assert current(Entry.query.all(),tmp_path,END)['rows'][0]['value']==100
    assert discover(source('#Ad Blue Ghost meme'),[],END)==[]
