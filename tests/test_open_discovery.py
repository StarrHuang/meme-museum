"""回放非定向原帖采样、去重、身份校验及样本排名。"""
import json
from datetime import date,datetime,timezone,timedelta
from types import SimpleNamespace
import pytest
from museum.open_discovery import INDEX,discover,shortlist,count_value
from museum.observations import publish,public_posts

END=date(2026,12,27)
SECONDS=int(datetime(2026,12,25,tzinfo=timezone.utc).timestamp())


def sample(number=1,**extra):
    """构造只含合成原帖标识的匿名审核样本。"""
    code=((SECONDS*1000-1288834974657)<<22)+number
    row=dict(tag='P01',gateway='x-art',permalink=f'https://twitter.com/example/status/{code}?track=no',
        date='2026-12-25T00:00:00Z',platform='x',slug='sample',matched_slug='sample',kind='IMG',
        model='gemini-test',status='pending',likes='1.3K',disclosed=False,preselected=False,product=False,
        promotion=False,real_person=False,screened=True,identity_verified=True,reviewed=True,safe=True,
        frames=[dict(time=0,sha256='b'*64)],query_sha256='c'*64,blind_match=True,disclosure_checked=True)
    return dict(row,**extra)


def test_catalog():
    """只保留编号时间和公开记录相符且无广告的 TikTok 原帖，重复及坏页都不能扩充样本。"""
    def fetch(url):
        """模拟目录、重复条目和无法打开的榜单。"""
        if url==INDEX:
            return b'<a href="/trends/test"></a><a href="/trends/test"></a><a href="/trends/broken"></a>'
        if url.endswith('broken'):
            raise TimeoutError
        rows=[dict(item={'@type':'VideoObject','name':name,'url':f'https://www.tiktok.com/@demo/video/{(ts<<32)+i}',
            'uploadDate':'2026-12-25T00:00:00Z','interactionStatistic':{'interactionType':{'@type':'WatchAction'},'userInteractionCount':8}})
            for i,(ts,name) in enumerate([(SECONDS,'test'),(SECONDS,'#ad'),(SECONDS-400,'old')])]
        block=json.dumps({'@graph':[{'@type':'ItemList','itemListElement':rows+rows}]})
        return ('<script type="application/ld+json">'+block+'</script>').encode()
    result=discover(END,fetch)
    assert len(result['pending'])==1 and result['pending'][0]['views']==8
    assert result['ranking'] is None and len(result['scanned'])==2 and len(result['errors'])==1
    assert len(discover(END,fetch,1)['scanned'])==1


@pytest.mark.parametrize('bad',[dict(disclosed=True),dict(real_person=True),dict(product=True),dict(caption='sponsored'),
    dict(preselected=True),dict(promotion=True),dict(date='2026-12-25T00:03:00Z'),dict(gateway=[]),
    dict(gateway='instagram-animation'),dict(gateway='x-person'),dict(likes='1,4K')])
def test_exclude(tmp_path,bad):
    """自动筛选与正式回执两处都拒绝有风险或来源不匹配的原帖。"""
    row=sample(**bad)
    assert not shortlist([row],END)['pending']
    with pytest.raises(ValueError):
        publish(tmp_path,[row],END,True)


@pytest.mark.parametrize('bad',[dict(likes='999'),dict(likes=None),dict(gateway=None),dict(disclosure_checked=False),
    dict(query_sha256=None),dict(query_sha256='xyz'),dict(blind_match=False),dict(frames=[])])
def test_no_unverified(tmp_path,bad):
    """未核图、未核商业标签及低互动者不能进入公开样本排名。"""
    with pytest.raises(ValueError):
        publish(tmp_path,[sample(**bad)],END,True)


def test_pool_and_ties(tmp_path):
    """同一编号的排除标识优先，点赞按平台内数值并列，旧定向样本不参与。"""
    meta=sample(platform='threads',gateway='threads-comics',permalink='https://www.threads.net/@demo/post/Demo00',Like='1K')
    old=sample(platform='instagram',gateway=None,permalink='https://www.instagram.com/p/Test00/',likes='3M')
    assert not shortlist([sample(),sample(product=True)],END)['pending']
    rows=[sample(),sample(2,likes='1,300'),sample(3,likes='1000'),meta,old]
    assert len(shortlist(rows,END,1)['pending'])==2
    assert count_value('1.3K')==1300
    assert publish(tmp_path,rows,END,True)['added']==5
    assert public_posts(tmp_path,END,[])=={}
    from museum.discovery_pool import import_pool
    visible=[SimpleNamespace(slug='sample')]
    assert all('position' not in p for p in public_posts(tmp_path,END,visible)['sample'])
    observations=[dict(r,url=r['permalink'],likes=r.get('Like',r['likes']),reason='verified')for r in rows[:-1]]
    import_pool(tmp_path,END,observations,True)
    posts=public_posts(tmp_path,END,visible)['sample']
    later=public_posts(tmp_path,END+timedelta(days=6),visible)['sample']
    assert sorted(p['position'] for p in later if p['platform']=='X')==[1,1,3]
    assert public_posts(tmp_path,END+timedelta(days=7),visible)=={}
    assert sorted(p['position'] for p in posts if p['platform']=='X')==[1,1,3]
    assert next(p['sample_size'] for p in posts if p['platform']=='Threads')==1
    assert 'position' not in next(p for p in posts if p['platform']=='Instagram')
    assert not any('sha256' in str(p) or 'track=' in p['url'] for p in posts)


def test_names_need_context():
    """同名城市、英文动词和真人同名不计入新角色，明确作品语境仍应命中。"""
    from museum.social import matches
    from museum.english import identify,index_names
    names={'哈尔':'howl','莫妮卡':'monika-ddlc','克劳斯':'klaus'}
    assert not matches('哈尔滨冰雪大世界萌娃撒欢',names)
    assert not matches('吉卜力展在齐齐哈尔和哈尔滨举办',names)
    assert not matches('克劳斯和莫妮卡在哈尔滨',names)
    assert matches('哈尔滨的哈尔与苏菲同人画',names)==['howl']
    assert matches('哈尔的移动城堡',names)==['howl']
    en=index_names([SimpleNamespace(slug=x,names={'en':x})for x in ('howl','klaus','monika')])
    assert not identify('Hear wolves howl with Klaus and Monika',en)
    assert identify("Howl's Moving Castle",en)==['howl']
    assert identify("Just Monika DDLC",en)==['monika']
    assert identify("Jesper and Klaus",en)==['klaus']
