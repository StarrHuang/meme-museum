"""真实原帖包、可见结果、受限图片、数据事务和搜索入口的回归测试。"""
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
import os
import re

from PIL import Image
import pytest

from museum import create_app, LOCALES
from museum import social_edition as dossier
from museum.models import Entry, db
from museum.radar import equivalent_week
from museum.similarity import ImageSample

END = '2026-12-29'


def bundle():
    """每次独立读入一份可变副本，不污染网站缓存。"""
    return json.loads((dossier.ROOT/(END+'.json')).read_text(encoding='utf-8'))


@pytest.fixture
def local(tmp_path):
    """只使用进程内的测试数据库。"""
    app = create_app(dict(TESTING=True, SECRET_KEY=os.urandom(32),
                          SQLALCHEMY_DATABASE_URI='sqlite://', DATA_DIR=str(tmp_path)))
    with app.app_context():
        db.create_all()
        yield app
        db.session.rollback()


def populate():
    """添加真实档案的元数据，页面测试不读取远程媒体。"""
    db.session.add_all([dossier.new_entry(row) for row in dossier.catalogue().values()])
    db.session.commit()


def metadata(body):
    """提取服务器渲染的主结构，避免把脚本里的示例当可见记录。"""
    return json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', body, re.S)[1])


def test_receipts_and_ranks():
    """复核四个平台各自的分母、并列名次、题组消耗和多角色帖子。"""
    base = bundle()
    data = dossier.edition(END)
    assert (data['routes'],data['samples'],len(data['profiles'])) == (20,761,19)
    sizes = [(n['sample'],n['valid'],n['ranked'],n['popular']) for n in data['stats'].values()]
    assert sorted(sizes) == sorted([(132,124,125,70),(139,134,139,138),(130,128,112,66),(360,341,238,10)])
    assert sum(base['unique'].values()) == 1971
    assert sum(s['input'] for s in base['checks'].values()) == 19945
    assert sum(s['output'] for s in base['checks'].values()) == 3505
    assert len(base['checks']) == 14
    assert len({p for c in base['profiles'] for p in c['posts']}) == 16
    assert sum(c['kind']=='template' for c in base['profiles']) == 1
    for tag, key, n, rank, total in [('T070','hat',70900,17,125),('X078','lamia',3297,63,139)]:
        event = data['events'][tag]
        assert (event['likes'],event['rank'],event['total']) == (n,rank,total)
        assert not event['subjects'] and event['watch']==key and len(data['previous'][key])==2
    assert len(data['events']['T061']['subjects']) == 3
    assert data['events']['H346']['role'] == 'repost'
    assert sorted(data['events'][k]['rank'] for k in ('T027','T036')) == [6,24]


@pytest.mark.parametrize('cause', ['sample','rank','likes','author','image','post','grant','risk','safety',
                                    'duplicate','name','proof','blind','frames','period','promo','alias'])
def test_false_evidence_blocked(cause):
    """不允许把审核图移给另一人、替换作者、伪造授权、改动排名分母或漏掉复核项。"""
    current = bundle()
    card, signal = current['profiles'][0], current['signals'][0]
    row = next(r for r in current['sample'] if r[0]==signal['tag'])
    if cause=='sample':
        current['sample'].pop()
    elif cause=='rank':
        current['stats']['x']['ranked'] -= 1
    elif cause=='likes':
        row[4] = None
    elif cause=='author':
        signal['account'] = '@somebody'
    elif cause=='image':
        card['art']['sha256'] = 'a'*64
    elif cause=='post':
        signal['post'] = signal['post'][:-1]+'0'
    elif cause=='grant':
        card['allow_ai'] = True
    elif cause=='risk':
        card['eligibility']['depicts_real_people'] = True
    elif cause=='safety':
        card['eligibility'].pop('unsafe')
    elif cause=='duplicate':
        current['sample'][1][1] = current['sample'][0][1]
    elif cause=='name':
        card['names']['pt'] = ''
    elif cause=='proof':
        card['page'] = 'https://localhost/abc'
    elif cause=='blind':
        card['checks'] = ['blind-a']
    elif cause=='frames':
        signal['frames'] = []
    elif cause=='period':
        row[2] = current['collected']
    elif cause=='promo':
        row[-1] = True
    elif cause=='alias':
        card['slug'] = 'hatsune-miku'
    with pytest.raises(ValueError):
        dossier.validate(current)


def test_visible_sources_and_sitemap(local):
    """档案、原帖及榜单双向链接。主图、署名、日期页和七种语言都从同一组数据生成。"""
    client = local.test_client()
    assert client.get('/memes/zh/rankings/social/').status_code == 404
    assert b'/rankings/social/' not in client.get('/memes/sitemap.xml').data
    populate()
    assert client.get('/memes/sitemap.xml').data.count(b'/rankings/social/')==7
    for lang in LOCALES:
        base = '/memes/'+lang+'/'
        url = base+'rankings/social/'+END+'/'
        assert client.get(base+'rankings/social/').location == url
        assert client.get(base+'rankings/social/2001-12-31/').status_code == 404
        raw = client.get(url).get_data(as_text=True)
        schema = metadata(raw)
        assert schema['url'].endswith(url)
        assert schema['temporalCoverage'] == '2026-12-23/2026-12-29'
        assert sum(len(n['itemListElement']) for n in schema['mainEntity']) == 16
        assert raw.count('id="post-t061"') == 1 and 'id="watch"' in raw
        for label in ('hat','lamia','yellow','kimi'):
            assert raw.count(f'data-post-share="track-{label}"') == 1
        assert 'TikTok · <time>2026-12-27</time>' in raw
        assert 'TikTok · <time>2026-12-29</time>' in raw
        assert 'X · <time>2026-11-26</time>' in raw and 'Bluesky ↗' in raw
        assert 'id="post-x108"' not in raw
        assert 'https://x.com/a2ndsense/status/2135762758323073345' in raw
        home = client.get(base).get_data(as_text=True)
        assert len(metadata(home)['hasPart']) == 4
        assert (url+'#post-t007') in home
        obj = db.session.get(Entry, 'espeon')
        page = client.get(base+'wiki/espeon/').get_data(as_text=True)
        assert url+'#post-t061' in page and base+'wiki/glaceon/' in page
        assert metadata(page)['mentions'][0]['url'] == dossier.edition(END)['events']['T061']['post']
        assert metadata(page)['about']['@id'].endswith('/memes/en/wiki/espeon/#identity')
        assert not any(obj.details.get('allow_'+k) for k in ('ai','remix','story'))
        assert obj.status=='basic' and 'class="remix-now"' not in page
        assert dossier.approved(obj.details['catalog_hero']['src'])
        assert not dossier.approved(obj.details['catalog_hero']['src']+'?x=1')
        repost = client.get(base+'wiki/say-i-am-alive/').get_data(as_text=True)
        assert 'erraticpulse-' in repost and '@carnage4life' in repost and 'reddit.com/r/' in repost
    obj = db.session.get(Entry,'glimm-lantern')
    obj.owner_id = 1
    assert not dossier.matches(obj)
    db.session.rollback()
    obj = db.session.get(Entry,'glimm-lantern')
    obj.details = {}
    db.session.commit()
    assert b'id="post-x010"' not in client.get(url).data
    Entry.query.update({'status':'draft'})
    db.session.commit()
    assert client.get(url).status_code == 404
    assert b'/rankings/social/' not in client.get('/memes/sitemap.xml').data


def test_atomic_images_and_preview(local,monkeypatch):
    """模拟失效原图、命令预览、重复执行及已有登记冲突。测试不向数据库提交半个批次。"""
    records = deepcopy(dossier.catalogue())
    fixtures = {}
    for i, record in enumerate(records.values()):
        image = record['card']['art']
        file = BytesIO()
        Image.new('RGB',(212,174),(i*12,145,76)).save(file, 'PNG')
        data = file.getvalue()
        image.update(bytes=len(data), size=[212,174], sha256=sha256(data).hexdigest())
        fixtures[image['image']] = (data,'image/png')
    monkeypatch.setattr(dossier,'catalogue',lambda:records)

    def fetch(url, limit):
        """核对读取上限并返回测试图片。"""
        assert limit == 4000000
        return fixtures[url]

    def wrong(url, limit):
        """在前五张成功后让第六张返回错误字节。"""
        return (b'broken','image/png') if url==list(fixtures)[5] else fetch(url,limit)

    with pytest.raises(ValueError,match='art_changed'):
        dossier.stage(fetch=wrong)
    db.session.rollback()
    assert Entry.query.count()==ImageSample.query.count()==0
    stage = dossier.stage
    monkeypatch.setattr(dossier, 'stage', lambda:stage(fetch=fetch))
    execute = local.test_cli_runner()
    assert '--end' in execute.invoke(args=['social-intake','--help']).output
    assert '--end' not in execute.invoke(args=['social-edition','--help']).output
    trial = execute.invoke(args=['social-edition'])
    assert trial.exit_code==0 and json.loads(trial.output)['applied'] is False
    assert Entry.query.count()==ImageSample.query.count()==0
    assert execute.invoke(args=['social-edition','--apply']).exit_code==0
    assert Entry.query.count()==ImageSample.query.count()==19
    assert stage(fetch=lambda *_:pytest.fail('unexpected_fetch'))['retained']==19
    db.session.get(Entry,'espeon').details = {}
    db.session.commit()
    with pytest.raises(ValueError,match='slug_conflict'):
        stage(fetch=fetch)


def test_exact_fallback_only(local,monkeypatch):
    """总榜只有在期次、顺序和所有数值都能对齐时才指向阅读周榜。"""
    populate()
    period = '2026-12-14'
    rows = [{'slug':'espeon', 'value':700},{'slug':'glaceon','value':300}]
    live = dict(week_start=period, fallback=True, rows=rows)
    monkeypatch.setattr('museum.trends.weekly_rankings',lambda **kwargs:dict(
        rankings=[dict(slug=r['slug'],views=r['value']) for r in rows]))
    assert equivalent_week('global', live)==period
    assert equivalent_week('china', live) is None
    assert equivalent_week('global', dict(live,fallback=False)) is None
    assert equivalent_week('global', dict(live,rows=rows[::-1])) is None
    assert equivalent_week('global', dict(live,rows=[rows[0],dict(rows[1],value=301)])) is None


def test_existing_archive_with_and_without_art(local):
    """没有签收主图的旧档案也显示榜单出处。群像单独标为同人图，不能冒充官方图。"""
    for slug, name in dossier.KNOWN.items():
        db.session.add(Entry(slug=slug,status='basic',kind='character',details={},names={'en':name},
                             summaries={'en':name},sources=[]))
    db.session.commit()
    client = local.test_client()
    assert b'/rankings/social/' not in client.get('/memes/zh/wiki/q3244512/').data
    populate()
    for slug in dossier.KNOWN:
        html = client.get('/memes/zh/wiki/'+slug+'/').get_data(as_text=True)
        assert '/rankings/social/'+END+'/#post-' in html
        assert 'class="remix-now"' not in html
        if slug=='q3244512':
            assert '同人图' in html and '查看官方原图' not in html and '猫头鹰' in html
            assert metadata(html)['image']==dossier.illustrations()[slug]['art']['image']
    chart = client.get('/memes/zh/rankings/social/'+END+'/').get_data(as_text=True)
    assert 'src="None"' not in chart and 'src=""' not in chart
    item = db.session.get(Entry,'q3244512')
    assert not item.details and dossier.illustration(item)
    item.details={'source_only':True}
    assert dossier.illustration(item) is None
    current = bundle()
    current['illustrations']['q3244512']['tag']='X113'
    with pytest.raises(ValueError,match='fan_source'):
        dossier.validate(current)
