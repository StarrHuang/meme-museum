"""验证角色与商用权限分离、真实证据包、幂等和批次事务。"""
import copy
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import pytest
from PIL import Image

from museum import create_app, LOCALES
from museum import creator_intake as ci, english, social
from museum.models import db, Entry
from museum.similarity import ImageSample
from museum.public import absolute_image
from museum.radar import _source_url

SOURCE = Path(__file__).resolve().parents[1]/'museum/data/animation/2026-12-27.json'


def issue():
    """每项破坏性输入实验只修改内存副本。"""
    return json.loads(SOURCE.read_text())


def test_real_receipts_and_rank_cohorts():
    """榜单名次可从冻结数值重建，不把同系列和往期作品塞进样本。"""
    data=issue()
    readings=ci.validate(data)
    assert len(data['entries'])==18 and len(readings)==13
    assert readings['P02']['likes']==1932 and readings['P02']['rank']==11
    assert (readings['P08']['likes'],readings['P08']['rank'],readings['P08']['total'])==(5815,3,17)
    assert readings['B134']['total']==238 and readings['B134']['rank']==1
    assert readings['C046']['total']>=89 and readings['C046']['likes']==28785
    assert {k for k,r in readings.items()if 'rank'not in r}=={'C123','C107','R03','R08','R07'}
    assert readings['R08']['published']=='2026-11-25'
    assert readings['N001']['rank']==1 and readings['N001']['total']==15
    assert 'likes' not in readings['N001'] and not readings['N001']['published']
    assert len({r['art']['sha256']for r in data['entries']})==18
    calls=list(data['review']['calls'].values())
    assert [sum(r[field]for r in calls)for field in ('prompt','output','thoughts','total')]==data['review']['totals']


@pytest.mark.parametrize('key,bad', [('product',True),('depicts_real_people',True),('paid_label',True),
                                     ('artist_verified',False),('identity_verified',False),('source_checked',None)])
def test_failed_or_missing_preflight(key,bad):
    """原帖有广告、是真人或没有正面核实名字时均不建档。"""
    data=issue()
    data['entries'][0]['eligibility'][key]=bad
    with pytest.raises(ValueError,match='ineligible'):
        ci.validate(data)


def test_changed_pictures_sources_and_pools_blocked():
    """作品、图片、原帖和审核时间不能互换；冲突时停止整批。"""
    for attack in ('remote','name','dropped','result','wrong_channel','wrong_post','fake_rank','label','window','ordinary','board','timezone','artist','usage'):
        data=issue()
        first=data['entries'][0]
        if attack=='remote':first['art']['image']='https://example.org/example.jpg'
        elif attack=='name':first['name']='Another'
        elif attack=='dropped':data['review']['screen'].pop()
        elif attack=='result':data['review']['screen'][0]['verdict']='HOLD'
        elif attack=='wrong_channel':
            next(c for c in data['entries']if c.get('channel'))['page']='https://www.youtube.com/watch?v=xxxxxxxxxxx'
        elif attack=='wrong_post':data['sources']['P08']['post']='https://x.com/unmatched/status/1234567890123456789'
        elif attack=='fake_rank':data['sources']['P08']['rank']=1
        elif attack=='label':first['proofs'][0]['url']='https://www.glitchprod.com@other.example/o'
        elif attack=='window':data['sources']['R08']['scope']='week'
        elif attack=='ordinary':data['sources']['P08']['published']='2025-04-04'
        elif attack=='board':data['native']['Newgrounds']['positions'].pop()
        elif attack=='timezone':data['sources']['R08']['published']='2026-11-26'
        elif attack=='artist':data['entries'][-1]['page']='https://x.com/not_the_artist/status/2130032766796587324'
        elif attack=='usage':data['review']['totals'][-1]+=1
        with pytest.raises(ValueError):
            ci.validate(data)


@pytest.fixture()
def context(tmp_path):
    """使用独立测试库和假会话，不共享真实登录或个人数据。"""
    app=create_app(dict(TESTING=True,SECRET_KEY='test',SQLALCHEMY_DATABASE_URI='sqlite://',DATA_DIR=str(tmp_path)))
    with app.app_context():
        db.create_all()
        yield app
        db.session.rollback()


def test_real_route_names_and_sources(context):
    """真实清单逐语言渲染，没有活动档案就不生成空页或站点地图链接。"""
    http=context.test_client()
    assert http.get('/memes/zh/rankings/animation/').status_code==404
    assert b'rankings/animation/' not in http.get('/memes/sitemap.xml').data
    for row in ci.catalogue().values():
        db.session.add(ci.build_record(row))
    db.session.commit()
    assert http.get('/memes/sitemap.xml').data.count(b'rankings/animation/')==7
    for lang in LOCALES:
        path=f'/memes/{lang}/rankings/animation/'
        body=http.get(path).get_data(as_text=True)
        assert path in http.get(f'/memes/{lang}/').get_data(as_text=True)
        assert body.count('class="post-rank"')==8 and body.count('class="still"')==18
        assert body.count('https://x.com/d0msauce/status/2137243301699105000')==2
        assert 'None' not in body
    for obj in Entry.query.all():
        assert obj.status=='basic' and not any(obj.details[k]for k in ['depicts_real_people','allow_story','allow_ai','allow_remix'])
        assert obj.owner_id is None and obj.kind=='character'
        html=http.get(f'/memes/zh/wiki/{obj.slug}/').get_data(as_text=True)
        rec=ci.record_for(obj)
        ev=rec['event']
        src=rec['card']['art']['image']
        assert ev['post'] in html and src in html
        assert (f"#{ev['rank']} / {ev['total']}" in html if 'rank' in ev else '原帖样本排名' not in html)
        assert absolute_image(src)==_source_url(src)==src
        if src.startswith('https://images.castingcall.club'):
            assert _source_url(src+'?new=1')=='' and not absolute_image(src+'?new=1')
    obj=db.session.get(Entry,'tip-tat')
    assert len(obj.details['relations'])==3
    obj.status='pending'
    db.session.commit()
    assert '/wiki/tip-tat/' not in http.get('/memes/zh/rankings/animation/').get_data(as_text=True)


def test_no_generic_text_matches(context):
    """创作者角色的短名不能误认同名真人或普通词。"""
    rows=[ci.build_record(r) for r in ci.catalogue().values()]
    index=english.index_names(rows)
    assert english.identify('Bob and Frankie visited Clara on Friday',index)==[]
    assert english.identify('Bob from My Ghost Friend',index)==['bob-my-ghost-friend']
    assert english.identify('My Ghost Friend - Susie',index)==['susie-my-ghost-friend']
    assert english.identify('Susie and Bob from My Ghost Friend',index)==['bob-my-ghost-friend','susie-my-ghost-friend']
    assert english.identify('My Ghost Friend: Susie, Bob',index)==['bob-my-ghost-friend','susie-my-ghost-friend']
    assert english.identify('Lostreak Chicken fan art',index)==['lostreak-chicken']
    assert english.identify('Chicken dinner with Bob',index)==[]
    assert english.identify('Clara and the Below premiere',index)==[]
    zh=social.aliases(rows)
    assert not social.matches('今天的鸡哥打篮球',zh)
    assert social.matches('星有野的鸡哥',zh)==['lostreak-chicken']


def test_idempotence_and_rollback(context,monkeypatch):
    """测试图与身份包同时变更后执行真实校验；半途错图不留档案和孤立向量。"""
    records=copy.deepcopy(ci.catalogue())
    blobs={}
    for i,row in enumerate(records.values()):
        art=row['card']['art']
        mime='PNG' if art['image'].endswith('.png')else 'JPEG'
        f=BytesIO()
        Image.new('RGB',(260,230),(i*12,30,80)).save(f,mime)
        raw=f.getvalue()
        art.update(sha256=sha256(raw).hexdigest(),size=[260,230],bytes=len(raw))
        blobs[art['image']]=(raw,Image.MIME[mime])
    monkeypatch.setattr(ci,'catalogue',lambda:records)
    def fetch(url,limit):
        """返回已核样本。"""
        return blobs[url]
    def corrupted(url,limit):
        """中途将图片内容与原审核声明错开。"""
        return (b'old image','image/png') if url==list(blobs)[5]else blobs[url]
    with pytest.raises(ValueError, match='art_changed'):
        ci.stage(fetch=corrupted)
    db.session.rollback()
    assert Entry.query.count()==ImageSample.query.count()==0
    result=ci.stage(fetch=fetch)
    assert result['indexed']==18
    db.session.commit()
    assert ci.stage(fetch=lambda *_:pytest.fail('duplicate request'))['retained']==18
    assert Entry.query.count()==ImageSample.query.count()==18
    obj=db.session.get(Entry,'tip-tat')
    obj.details={}
    db.session.commit()
    with pytest.raises(ValueError, match='slug_conflict'):
        ci.stage(fetch=fetch)
