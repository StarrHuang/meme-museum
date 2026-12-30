"""非定向入口、视觉媒体复核与追踪隔离。所有测试使用虚拟图及本地回执。"""
from datetime import date
from hashlib import sha256
from io import BytesIO
import json

from PIL import Image, ImageDraw
import pytest

from museum.open_discovery import social_gateways
from tools import community_cards, community_motion, social_receipts, social_run, social_scan, thread_photos

END = date(2026,12,29)
H = 'https://www.threads.com/@carnage4life/post/DhVvB11pNQx'
X = 'https://x.com/jazzy__jynx/status/2137768425099567482'
T = 'https://www.tiktok.com/@gjws44/video/7722815191661940020'
I = 'https://www.instagram.com/p/Dhbu3lGKG-s/'


def fixture(root, key, rows, **extra):
    """每个模拟入口只写一次。"""
    data = dict(source=social_gateways(END)[key], key=key, at='2026-12-30T06:00:00Z', list=rows)
    social_run._write(root/(key+'.json'), dict(data,**extra))


def art(index=0):
    """用色块变化模拟两张内容不同的实际帧。"""
    image = Image.new('RGB',(280,240),'white')
    ImageDraw.Draw(image).rectangle((index*105,20,index*105+125,219), fill='green')
    blob = BytesIO()
    image.save(blob,'PNG')
    return blob.getvalue()


def test_dedup_before_publish(tmp_path):
    """引用不进样本，重复原帖只读首次赞数，后发现的推广标识不得丢失。"""
    routes = social_gateways(END)
    assert len(routes)==20 and not any('@' in s or 'gjws44' in s or 'a2ndsense' in s for s in routes.values())
    fixture(tmp_path,'x-top',[dict(url=X),dict(url=X,dateText='Dec 29',likes='2,751',kind='photo')])
    fixture(tmp_path,'x-latest',[dict(url=X,dateText='Dec 29',likes='3K',promo=True)])
    fixture(tmp_path,'tiktok-top',[dict(url=T,kind='video',likes='880'),
        dict(url=T.replace('/video/','/photo/'),kind='photo')])
    snapshot = social_scan.freeze(tmp_path,END,complete=False)
    a,b = snapshot['posts']
    assert snapshot['unique']=={'x':1,'tiktok':1}
    assert a['promo'] and a['likes']=='2,751' and a['order']==2 and b['likes'] is None
    assert [row.get('repeat',0) for row in snapshot['routes']]==[0,1,1]
    with pytest.raises(FileNotFoundError):
        social_scan.freeze(tmp_path,END)


@pytest.mark.parametrize('suffix', ['&q=person','&next=https://other.example/','&from=person','#profile'])
def test_extra_query_blocked(suffix):
    """只允许事先列出的宽搜索词，不接受有定向参数的二次链接。"""
    original = social_gateways(END)['x-top']
    assert not social_scan.route_matches(original+suffix,original)
    assert not social_scan.route_matches(original.replace('x.com','x.com.example'),original)
    assert social_scan.route_matches(original.replace('+','%20'),original)


@pytest.mark.parametrize('bad', ['target','day','conflict'])
def test_source_sanity(tmp_path,bad):
    """拒绝定向追查混入、跨期错误时间，以及窗口还未关闭的观测。"""
    data = dict(url=H,kind='photo',likes=None)
    if bad=='target':
        data['followup']=True
    if bad=='conflict':
        data['date']='2023-12-23T00:00:00Z'
    fixture(tmp_path,'threads-original',[data],**({'at':'2026-12-27T22:00:00Z'} if bad=='day' else {}))
    with pytest.raises(ValueError):
        social_scan.freeze(tmp_path,END,complete=False)


def test_rank_and_watch():
    """空值和零区分。不同帖的并列名次跳位，同一账号不等于同一角色。"""
    rows = [dict(platform='x',tag=str(i),url=X[:-1]+str(i),likes=n)
            for i,n in enumerate(('2,000','2K','999',0,None))]
    rows.append(dict(platform='tiktok',tag='T001',url=T,likes='1K'))
    result = social_scan.positions(rows)
    assert [r['position'] for r in result.values()] == [1,1,3,4,None,1]
    assert result['4']['size']==4 and result['T001']['size']==1
    with pytest.raises(ValueError,match='duplicate_or_targeted'):
        social_scan.positions(rows+[dict(rows[0],tag='other')])
    with pytest.raises(ValueError,match='duplicate_or_targeted'):
        social_scan.positions([dict(rows[0],followup=True)])
    hits = social_run.followups([dict(rows[-1], canonical=T[:-1]+'9', hashes=['b'*64],promo=False)],END)
    assert hits['hat']['matches'][0]['clues']==['author_only']
    assert hits['hat']['review']=='open' and not hits['lamia']['matches']
    assert social_scan.positions(rows)==result


def test_post_card_and_alias(tmp_path):
    """作者、帖子编号和图片字节分别核对，禁止从回复、相似域名或说明中的大数字取图取赞。"""
    anchor = 'https://www.instagram.com/dillybydally/reel/Dhbu3lGKG-s/'
    markup = f"""<meta property="og:url" content="{anchor}">
    <meta property="og:description" content="94K likes, 55 comments - dillybydally on December 26, 2026: &quot;hello&quot;">
    <meta property="og:image" content="https://a.cdninstagram.com/public.png?expires=1"></head>"""
    card,url = community_cards.inspect_card(I,markup)
    assert card['likes']=='94K' and card['preview'] and card['canonical']==anchor
    with pytest.raises(ValueError):
        community_cards.inspect_card(anchor.replace('dillybydally','other'),markup)
    with pytest.raises(ValueError):
        community_cards.inspect_card(I,markup.replace('Dhbu3lGKG-s','Dxbu3lGKG-s'))
    with pytest.raises(ValueError,match='conflicting_meta'):
        community_cards.inspect_card(I,'<meta property="og:url" content="'+H+'">'+markup)
    row = dict(platform='instagram',url=I,kind='Reel',promo=False,tag='I001',attempts=[])
    folder=tmp_path/'cards'
    folder.mkdir()
    record = community_cards.check(row,folder,lambda key,_:markup.encode() if key==I else art())
    assert record.get('sha256') and url not in json.dumps(record)
    social_run._write(folder/'I001.json',record)
    assert social_receipts._meta(row,tmp_path)[0]=='preview'
    assert row['likes']=='94K'
    forged = community_cards.check(row,folder,lambda *_:markup.replace('cdninstagram.com','cdninstagram.com.invalid').encode())
    assert forged['error']=='untrusted_image'
    assert not community_motion.valid_motion(dict(bound=True),card,folder)


def movement(root):
    """构造只属于同一原帖的独立视频证据。"""
    tag='H001'
    for folder in ('cards','motion','motion2','native'):
        (root/folder).mkdir()
    row=dict(tag=tag,platform='threads',url=H,kind='video',attempts=[],promo=False)
    card=dict(url=H,canonical=H+'/',preview=True,promo=False)
    social_run._write(root/'cards'/'H001.json',card)
    frames=[]
    for i in range(2):
        raw=art(i)
        digest=sha256(raw).hexdigest()
        name='threads-DhVvB11pNQx-'+digest[:20]+'.png'
        (root/'motion2'/name).write_bytes(raw)
        frames.append(dict(file=name,sha256=digest,time=i*2,end=i*2+.1))
    record=dict(post=H+'/',status='sampled',platform='threads',bound=True,version=1,kind='VIDEO',
                duration=6,frames=frames)
    social_run._write(root/'motion2'/'H001.json',record)
    return row,card,record


@pytest.mark.parametrize('error,ok', [('wrong_player',True),('no_video',True),('verification_required',False),
                                     ('login_required',False),('wrong_post',False),('private_post',False)])
def test_repeat_binding(tmp_path,error,ok):
    """前次选错播放器可以整条重读；登录、验证或原帖不符时，残留回执也不能起效。"""
    row,card,record=movement(tmp_path)
    assert community_motion.valid_motion(record,card,tmp_path/'motion2')
    social_run._write(tmp_path/'motion'/'H001.json',dict(error=error))
    state,_,paths=social_receipts._meta(row,tmp_path)
    assert (state=='motion') == ok and len(paths)==(2 if ok else 0)
    assert not community_motion.valid_motion(dict(record,post=T),card,tmp_path/'motion2')
    assert not community_motion.valid_motion(dict(record,frames=record['frames'][:1]),card,tmp_path/'motion2')
    assert not community_motion.valid_motion(record,dict(card,promo=True),tmp_path/'motion2')
    assert not community_motion.valid_motion(dict(record,frames=list(reversed(record['frames']))),card,tmp_path/'motion2')


def test_access_limits():
    """访问限制优先于临时错误和缺赞补读，无须启动浏览器。"""
    for error in ('http_302','http_429','wrong_author','not_public','verification_required'):
        assert social_receipts.stopped(dict(error=error))
    blocked = dict(status='unavailable',attempts=[dict(result='verification_required')])
    assert not social_run._retry_video(dict(platform='tiktok'),blocked)
    assert social_run._retry_video(dict(platform='tiktok'),dict(status='sampled',attempts=[]))
    assert not social_run._retry_video(dict(platform='tiktok'),dict(status='sampled',attempts=[],likes=0))
    for field in (dict(promo=True),dict(kind='text'),dict(source='threads-weekvideo'),dict(media=False)):
        with pytest.raises(ValueError):
            thread_photos.target(dict(url=H,**field))


def test_local_snapshot_and_bounded_chunks(tmp_path,monkeypatch):
    """验证离线模式不联网。在线模式最多十条一组，重启仅处理尚无回执的原帖。"""
    for key in social_gateways(END):
        fixture(tmp_path,key,[dict(url=X,dateText='Dec 29',likes='1.5K',kind='photo')] if key=='x-top' else [])
    calls=[]
    async def stub(rows,folder,*args):
        """记录每个浏览器批次的数量，实际不访问平台。"""
        calls.append(len(rows))
    monkeypatch.setattr(social_run.video_frames,'capture',stub)
    result=social_run.run(tmp_path,END)
    assert result['statistics']['x']['ranked']==1 and not calls
    social_run._pack(list(range(21)),stub,tmp_path)
    assert calls==[10,10,1]
    source = social_scan.freeze(tmp_path,END)
    social_run.collect(source,tmp_path)
    assert calls[-1]==1
    with pytest.raises(ValueError,match='changed_snapshot'):
        social_run.collect(dict(source,posts=[]),tmp_path)
