"""验证自然入口、窗口口径、公开原贴归属、限流恢复和局部视觉对照。"""
import copy
from datetime import date
from io import BytesIO
import json

import pytest
from PIL import Image

from museum import animation_sources as src, animation_feeds as sky
from tools import animation_community as runner
from tools import creator_context as trace
from tools import visual_clusters as visual

END = date(2026,12,27)
ID = 'bKafHwTV0HU'
CID = 'UC'+'a'*22
DID = 'did:plc:'+'b'*24


def page(code=ID, **fields):
    """合成公开作品详情，不触发联网。"""
    base = dict(externalVideoId=code, externalChannelId=CID, canonicalUrl=src.watch(code),
                likeCount='1200', publishDate='2026-12-20T21:30:00-05:00')
    item = dict(videoId=code, channelId=CID, title='Animation', author='Drawing',
                isPrivate=False, viewCount='4200')
    base.update(fields)
    data = dict(playabilityStatus=dict(status='OK'),videoDetails=item,
                microformat=dict(playerMicroformatRenderer=base))
    return 'var ytInitialPlayerResponse = '+json.dumps(data)+'; '+src.still(code)


def test_generic_routes_and_public_origins():
    """发现前只能设置日期和总量，排除频道、广告、重复入口以及其他讨论社区。"""
    routes = src.routes(END)
    assert len(routes) == 34 and not any('@' in url for url in routes.values())
    assert '/hashtag/' in routes['catalog-videos-3']
    cards = [dict(videoRenderer=dict(videoId=ID)),
             dict(adSlotRenderer=dict(videoRenderer=dict(videoId='M'*11))),
             dict(shortsLockupViewModel=dict(entityId='shorts-shelf-item-'+'N'*11)),
             dict(playlistRenderer=dict(videoRenderer=dict(videoId='P'*11)))]
    text = 'var ytInitialData = '+json.dumps(dict(contents=cards+cards))
    assert src.listing(text) == [ID, 'N'*11]
    post = 'https://www.reddit.com/r/OriginalCharacter/comments/abc1234/episode/'
    reddit = '<a href="'+post+'"></a><a href="'+post.replace('OriginalCharacter','Elsewhere')+'"></a>'
    assert src.community_links(reddit,'originalcharacter') == [post]
    sample = src.snapshot(END, per_feed=1, fetch=lambda url: reddit if 'redlisten' in url else text)
    assert len(sample['rows']) == 2 and len(sample['rows'][0]['origins']) == 29
    with pytest.raises(ValueError):
        src.watch('https://example.org')


def test_dates_ids_paid_and_missing_are_separate():
    """时间归 UTC，档案作品不带入本周，缺失读数不按零处理。"""
    record=dict(url=src.watch(ID), origins=[dict(gateway='catalog-shorts-0')])
    def read(**meta):
        """解析给定的原始页面字段。"""
        return src.inspect_post(record, END, lambda _:page(**meta))
    assert read()['status'] == 'review_week'
    assert read(publishDate='2026-12-20T23:59:59Z')['status'] == 'review_archive_separate'
    assert read(publishDate='2026-12-28T00:00:00Z')['status'] == 'out_of_window'
    assert read(likeCount=None)['status'] == 'missing_likes'
    assert read(likeCount='0')['status'] == 'under_1000'
    assert read(canonicalUrl=src.YT+'/shorts/'+ID)['week']
    assert src.metadata(page().replace('Animation','sponsored'),ID)['disclosure']
    for key,value in [('externalVideoId','K'*11),('externalChannelId','UC'+'b'*22),
                      ('canonicalUrl','https://example.org/'), ('publishDate','2026-12-27')]:
        with pytest.raises(ValueError):
            read(**{key:value})


def test_preserve_reads_during_throttle_and_recovery():
    """遇到访问限制立即停，同一批再次执行保留首次成功，后续失败不误标为零。"""
    records = [dict(url=src.watch(s*11),origins=[dict(gateway='week-short')])for s in 'abc']
    data = dict(end=str(END),rows=records)
    fetched = []
    def fetch(link):
        """模拟第二条受限，验证第三条不发请求。"""
        fetched.append(link)
        if 'b'*11 in link:
            raise ValueError('http_429')
        return page('a'*11)
    initial=runner.observe(data,{},fetch=fetch,delay=0)
    assert [r['status'] for r in initial] == ['review_week','http_429','deferred']
    assert len(fetched)==2
    prior={r['id']:r for r in initial}
    updated=runner.observe(data,prior,fetch=lambda u:page(u.split('v=')[1][:11]),delay=0)
    assert updated[0]==initial[0] and updated[1]['prior_failure']=='http_429'
    assert all(r['status']=='review_week' for r in updated)
    bad=copy.deepcopy(prior)
    bad['C001']['url']=src.watch('d'*11)
    with pytest.raises(ValueError,match='snapshot_changed'):
        runner.observe(data,bad,fetch=fetch,delay=0)


def test_sample_ranks_are_not_reordered_by_identity():
    """筛查前按相同的样本去重，同分并列，含广告帖子不会被下一个角色顶替。"""
    rows = [dict(url=str(i),likes=n,week=i!=4) for i,n in enumerate([5000,3500,3500,500,9000,True,None])]
    rows[0]['status']='disclosure_or_selling'
    result=src.ranks(rows)
    assert [s['rank'] for s in result.values()]==[1,2,2,4]
    assert result['2']==dict(rank=2,total=4,likes=3500)
    assert len(src.frozen_sample(rows,'2026-12-30')['posts'])==4
    with pytest.raises(ValueError):
        src.ranks(rows+rows[:1])
    native=dict(gateway='https://www.newgrounds.com/portal', board='Best of the Week',period='platform',
                seen='2026-12-30', rows=[dict(position=i,url='https://www.newgrounds.com/portal/view/'+str(1111100+i))for i in range(1,16)])
    assert len(src.native_board(native)['positions'])==15
    native['rows'][2]['position']=1
    with pytest.raises(ValueError):
        src.native_board(native)


def feed_item(did=DID):
    """构造仅含平台公开字段的原帖。"""
    return dict(post={'uri':'at://'+did+'/app.bsky.feed.post/'+'3'*13,'author':{'did':did},'likeCount':2000,
        'record':{'$type':'app.bsky.feed.post','text':'my animation','createdAt':'2026-12-26T10:00:00Z'},
        'embed':{'$type':'app.bsky.embed.images#view','images':[{'thumb':
            'https://cdn.bsky.app/img/feed_thumbnail/plain/'+did+'/'+'a'*57}]}})


def test_feeds_authorship_and_protection():
    """同一帖子跨社区只取一次。广告、转发、敏感标记、回复和错配作者不能进视觉池。"""
    feeds={'at://'+DID+'/app.bsky.feed.generator/'+k:'Animation' for k in ('one','two')}
    a=feed_item()
    b=feed_item();b['post']['author']['did']='did:plc:'+'d'*24
    c=feed_item();c['post']['record']['reply']={'parent':'x'}
    d=feed_item();d['post']['labels']=['warn']
    ad=feed_item('did:plc:'+'g'*24);ad['post']['record']['text']='paid partnership'
    alias=feed_item('did:plc:'+'h'*24);alias['post']['embed']=a['post']['embed']
    records=[a,b,c,d,ad,alias,dict(a,reason={'x':1})]
    result=sky.collect(END,feeds,pages=1,request=lambda *args:{'feed':records},delay=0)
    assert len(result['rows'])==3 and all(r['origins']==[0,1] for r in result['rows'])
    assert [r['status']for r in result['rows']]==['visual_review','ad_or_sensitive','no_bound_preview']
    assert result['gateways'][0]['reasons']['repost_or_reply']==2
    assert not sky._preview(a['post']['embed']['images'][0]['thumb']+'?next=123',DID)
    with pytest.raises(ValueError,match='binding'):
        sky.preview_bytes(result['rows'][1])
    recovered=feed_item('did:plc:'+'h'*24)['post']
    recovered['likeCount']=4200
    filled=sky.recheck(result,request=lambda *args:dict(posts=[recovered]))
    assert filled['rows'][-1]['likes']==2000 and filled['rows'][-1]['status']=='visual_review'
    assert result['rows'][-1]['status']=='no_bound_preview'


def test_images_require_binding():
    """禁止用其他作品的封面补位，禁止把商品图片送审。"""
    row=src.inspect_post(dict(url=src.watch(ID),origins=[dict(gateway='week-pilot')]),END,lambda _:page())
    image=BytesIO()
    Image.new('RGB',(480,360)).save(image,'JPEG')
    def peek(url,limit):
        """复核主机和读取上限。"""
        assert url==src.still(ID) and limit<=2000000
        return image.getvalue(),'image/jpeg'
    assert runner.approved_preview(row,cover_read=peek)==(image.getvalue(),src.still(ID))
    for data in [dict(row,disclosure=True),dict(row,still_on_page=False),dict(row,url=src.watch('a'*11))]:
        with pytest.raises(ValueError):
            runner.approved_preview(data,cover_read=peek)


def test_author_comparison_keeps_automatic_threshold(tmp_path):
    """同作者的异装可以定向对照，但不能越过真人、广告、同帖、近重复及复核门槛。"""
    def example(tag,number,handle='test',**flags):
        """生成可独立校验的匿名作品。"""
        data=dict(id=tag,url=f'https://x.com/{handle}/status/{number}',frames=[tag+'.png'],
                  safe=True,real_person=False,promotion=False,product=False)
        data.update(flags)
        return data
    rows=[example('A',1),example('B',2),example('C',1),example('D',4,'another'),
          example('E',5,real_person=True),example('F',6,promotion=True)]
    assert visual.author_pairs(rows,['A'])==[('A','B')]
    for tag in 'ABCD':
        im=Image.new('RGB',(128,128),'white')
        im.paste((0,150,110) if tag=='A'else (140,70,30),
                 (11,8,61,42) if tag=='A'else (51,43,95,100))
        im.save(tmp_path/(tag+'.png'))
    with pytest.raises(ValueError):
        visual.cluster_rows(rows,tmp_path,compare=[['A','C']])
    with pytest.raises(ValueError):
        visual.cluster_rows(rows,tmp_path,compare=[['A','E']])
    r=visual.cluster_rows(rows,tmp_path,threshold=1,compare=[['A','B'],['A','B']])
    assert not r['pairs'] and r['source_pair_count']==1 and len(r['source_pairs'])==1
    vote=dict(r['source_pairs'][0],decision='SAME',reviewed_same=True)
    with pytest.raises(ValueError):
        visual.source_groups(r,[vote])
    vote.update(source_checked=True,model_checked=True,independent_art=True)
    assert visual.source_groups(r,[vote])==[{'members':['A','B']}]
    assert visual.source_groups(r,[dict(vote,decision='UNKNOWN')])==[]
    with pytest.raises(ValueError):
        visual.source_groups(r,[dict(vote,frame_a=3)])


def test_context_is_not_a_ranking_source(monkeypatch):
    """仅由合格原帖导出待核清单，剔除原帖变体、其他作者和已排除的原帖。"""
    def item(key,name,number):
        """模拟同一作者的多条自然发现。"""
        return dict(id=key, url=f'https://x.com/{name}/status/{number:019d}', frames=['one.png'],
                    safe=True, real_person=False, promotion=False, product=False)
    rows=[item('A','Artist',1),item('B','Artist',2),item('C','other',3),item('D','voice',4)]
    rows[1]['promotion']=True
    saved=copy.deepcopy(rows)
    other=item('E','artist',5)
    links=[dict(url=rows[0]['url']+'?q=1'), dict(url=rows[1]['url']),
           dict(url=other['url']+'?a=3'), dict(url=other['url']),
           dict(url=other['url'].replace('x.com','x.com:443'))]
    called=[]
    def fetch(kind, name):
        """模拟一次限流，同平台后续作者只处理离线链接。"""
        called.append((kind,name))
        raise ValueError('http_429')
    monkeypatch.setattr(trace,'author_page',fetch)
    out=trace.propose(rows,list('ABCD'),links,live=True,delay=0)
    assert called==[('x','artist')]
    assert rows==saved
    assert out[0]['links']==[dict(url=other['url'],origin='frozen',status='needs_post_check')]
    assert [v['status']for v in out]==['http_429','screened_out','deferred','deferred']
    assert all(not r['links'] for r in out[1:])
    with pytest.raises(ValueError,match='seed_list'):
        trace.propose(rows,['absent'])


def test_author_proposals_have_no_external_link_or_unsafe_media():
    """不同账号的帖子、引流站点、广告、转发和混用作者图片不能进入复查清单。"""
    reader=trace.AuthorLinks('x','abc')
    reader.feed('<a href="/Abc/status/1234567890123456#foo">x</a>'
                '<a href="https://third.invalid/abc/status/1111111111111111">y</a>'
                '<a href="/other/status/1111111111111111">z</a>')
    assert list(reader.links)==['https://x.com/abc/status/1234567890123456']
    tt=trace.AuthorLinks('tiktok','woo')
    tt.feed('<a href="/@woo/video/1111111111111111">y</a><a href="/@wooo/video/1111111111111112">z</a>')
    assert list(tt.links)==['https://www.tiktok.com/@woo/video/1111111111111111']
    a=feed_item();a['post']['record']['createdAt']='2020-01-01T00:00:00Z'
    a['post']['likeCount']=21
    invalid=copy.deepcopy(a);invalid['post']['embed']['images'][0]['thumb']='https://unsafe.invalid/'
    ad=copy.deepcopy(a);ad['post']['record']['text']='Buy now!'
    other=feed_item('did:plc:'+'d'*24)
    result=trace.author_sky(DID,lambda *args:{'feed':[a,invalid,other,ad,dict(a,reason={'by':'other'})]})
    assert result==['https://bsky.app/profile/'+DID+'/post/'+'3'*13]


def test_channel_lookback_requires_checked_observations():
    """YouTube 复用已核过的频道与视频关系，不据作者名合并。"""
    row=dict(id='A',url=src.watch('b'*11),channel_id=CID,frames=['still'],
             safe=True,real_person=False,product=False,promotion=False)
    verified=src.metadata(page(),ID)
    candidates=[verified,dict(verified,channel_id='UC'+'b'*22),dict(verified,code='c'*11),
                dict(verified,still_on_page=False),dict(verified,disclosure=True)]
    assert trace.propose([row],['A'],candidates)[0]['links']==[
        dict(url=src.watch(ID),origin='frozen',status='needs_post_check')]
    assert not trace.propose([row],['A'],candidates[1:])[0]['links']
