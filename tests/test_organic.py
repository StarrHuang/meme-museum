"""备源合并、推广过滤和周榜与原帖的证据绑定。"""
from datetime import date,datetime,timezone,timedelta
from types import SimpleNamespace

import pytest

from museum import english as en, organic as org
from museum.intake import discover, verify_card, digest
from museum.meta_visuals import editorial_source
from museum import LOCALES

END=date(2026,12,27)
NOW=datetime(2026,12,28,2,tzinfo=timezone.utc)
POST='https://www.tiktok.com/@example/video/7715658305112182023'


def weekly_html():
    """生成日期清晰、名次连续的十项周榜。"""
    head='<time id="upd-time" datetime="2026-12-27T18:00:00Z">TRENDING MEMES THIS WEEK -- TOP 10 (DEC 21 - DEC 27, 2026)'
    return head+''.join(f'<li class="chart"><span class="zone-lead">Rank {i}. </span><a href="../meme/cat-{i}/">Cat {i}</a><img class="thumb" src="../images/cat-{i}.jpg"><a href="{POST[:-2]}{i:02d}">Source</a></li>' for i in range(1,11))


def test_strict_week_dates_and_original():
    """不接受窗口混用、缺项、多个原帖和仿冒站点。"""
    html=weekly_html()
    w=org.weekly(html)
    assert w['start']=='2026-12-21' and w['rows'][0]['video'].endswith('01')
    for bad in [html.replace('DEC 21','DEC 20'),html.replace('Rank 3','Rank 4'),html.rsplit('<li ',1)[0]]:
        with pytest.raises(ValueError):
            org.weekly(bad)
    for bad in [html.replace('www.tiktok.com','www.tiktok.com.example'),html.replace('Source',f'<a href="{POST}">Source</a>')]:
        assert not org.weekly(bad)['rows'][0]['post']


def test_backfill_without_loss_or_forward_look(tmp_path):
    """缺页时发布独立周榜，拒绝覆盖有效记录，缓存命中不发起请求。"""
    path=tmp_path/'english-days.json'
    key='x/gb/'+str(END)
    old=dict(day=str(END),board='x/gb',rows=[[1,'old',None]])
    org.save(path,{key:old})
    def fetch(url):
        """模拟只有周榜源可用。"""
        if url==org.WEEK_URL:
            return weekly_html().encode()
        raise ValueError('404')
    assert org.repair(tmp_path,NOW,fetch)==[]
    assert org.repair(tmp_path,NOW,lambda u:pytest.fail(u))==[]
    assert org.read(path)[key]==old
    assert not org.recent(tmp_path,END-timedelta(days=1))
    assert not org.recent(tmp_path,END+timedelta(days=7))
    w=org.recent(tmp_path,END)
    entry=SimpleNamespace(details={'intake_origin':w['rows'][3]['post']},kind='template',slug='blue')
    assert [x['rank'] for x in org.matches(w,[entry])]==[4]
    w['rows'][3]['title']='Cat 4 #sponsored'
    assert not org.matches(w,[entry])


def test_snapshot_upgrades_to_daily_only(tmp_path,monkeypatch):
    """备源小时榜可以升级为完整日榜，已核日榜不会被新快照替换。"""
    path=tmp_path/'english-days.json'
    key='x/gb/'+str(END)
    old=dict(day=str(END),board='x/gb',sample=str(END)+'T16:30:00+00:00',rows=[[1,'hour',None]])
    org.save(path,{key:old})
    monkeypatch.setattr(org,'parse_calendar',lambda text,board,day:[[1,'daily',None]])
    def fetch(url):
        """仅该地区有新的完整日榜。"""
        if url==org.calendar_url('x/gb',END):
            return b'daily'
        raise ValueError('404')
    assert org.repair(tmp_path,NOW,fetch)==[key]
    daily=org.read(path)[key]
    assert daily['provider']=='Trend Calendar' and 'sample' not in daily
    assert org.repair(tmp_path,NOW+timedelta(days=1),fetch)==[]
    assert org.read(path)[key]==daily


def test_no_promotional_scores_or_empty_matches(tmp_path):
    """单日跨平台题名进入发现队列，广告不计分也不再进入待核队列。"""
    page=dict(day=str(END),board='threads',rows=[[1,'Shrek #affiliate',900],[2,'BlueFox',500]])
    data={'threads/'+str(END):page}
    org.save(tmp_path/'english-days.json',data)
    assert [x['title'] for x in discover(data,[],END)]==['bluefox']
    entries=[SimpleNamespace(slug='shrek',names={'en':'Shrek'})]
    result=en.current(entries,tmp_path,END)
    assert result['rows']==[] and result['seen']==1 and result['excluded']==1


def test_weekly_cross_item_rejected_before_any_request():
    """阻止原帖与周榜图像串错以及未经筛查的回执。"""
    row=org.weekly(weekly_html())['rows'][0]
    event=dict(row,board='weekly',url=row['page'])
    packet=dict(events=[event],id=digest([event]))
    card=dict(id=packet['id'],kind='template',slug='cat',decision='verified',viewed=True,product=False,
              independent=True,safe=True,identity_verified=True,real_person=False,model='gemini-test',
              credit='example',version='cat',names=dict.fromkeys(LOCALES,'cat'),summaries=dict.fromkeys(LOCALES,'A cat.'),
              visual='A blue cat on the grass.',origin=row['post'],evidence='https://www.example.com/cat',
              image=row['image'],page=row['page'],usage='reaction',screened=True)
    for change in [dict(image='https://memestand.com/images/wrong.jpg'),dict(origin=POST),dict(usage=''),dict(screened=False)]:
        with pytest.raises(ValueError,match='weekly identity'):
            verify_card(dict(card,**change),packet,lambda *args:pytest.fail('network'))
    with pytest.raises(ValueError,match='weekly source'):
        verify_card(card,packet,lambda *args:(b'nothing','text/html'))


def test_instagram_input_guard():
    """公开编辑页必须使用可信地址。"""
    assert editorial_source('https://later.com/blog/instagram-reels-trends/')
    for u in ['http://localhost/', 'https://later.com/blog/other?data=private','https://later.com.evil/blog/x']:
        with pytest.raises(ValueError):
            editorial_source(u)
