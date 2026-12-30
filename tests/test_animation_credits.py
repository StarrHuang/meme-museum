"""复核既有档案的新出演记录，不依赖线上数据库或网络。"""
import copy
import json

import pytest

from museum import create_app, LOCALES
from museum import creator_intake as ci
from museum.models import db, Entry
from museum.public import _animation_groups


def issue():
    """每次从独立文件读取，以免污染长驻的只读缓存。"""
    return (json.loads((ci.ROOT/'credits-2026-12-27.json').read_bytes()),
            json.loads((ci.ROOT/'2026-12-27.json').read_bytes()))


def existing():
    """模拟原有馆编档案，不以新周选数据代替建档审批。"""
    credit = issue()[0]['appearances'][0]
    art = credit['art']
    hero = dict(src=art['image'], reviewed_media_sha256=art['sha256'], url=art['page'],
                width=570, height=1446, credit='Twin Drill', alt={'en': credit['name']})
    return Entry(slug=credit['slug'], kind='character', status='basic',
                 names={'en': credit['name'], 'zh': '重音Teto'},
                 summaries={'en': 'A virtual singer.'},
                 sources=[dict(title='Twin Drill', url=art['page'])],
                 details=dict(allow_ai=False, allow_remix=False, catalog_hero=hero))


def test_existing_subject_source_and_ranking():
    """分母为整个原样本，不能因其他原帖未能核名而重排或重复建档。"""
    entry = existing()
    assert entry.slug not in ci.catalogue()
    credit, = ci.appearances_for(entry)
    event = credit['event']
    assert event['platform'] == 'TikTok' and (event['likes'], event['rank'], event['total']) == (6952, 3, 3)
    assert event['published'] == '2026-12-26' and event['collected'] == '2026-12-28'
    entries = [ci.build_record(row) for row in ci.catalogue().values()]
    board, = _animation_groups([*entries, entry])
    assert [r['event']['rank'] for r in board['platforms']['X']] == [2,3,5,8,9,11]
    assert len(board['platforms']['X'][3]['characters']) == 2
    assert board['platforms']['TikTok'][0]['characters'] == [entry]
    assert len(board['native']) == 1 and len(board['additional']) == 5
    assert credit['anchor'].startswith(entry.slug+'--')
    entry.owner_id = 9
    assert not ci.appearances_for(entry)
    entry.owner_id = None
    entry.names = {'en': 'Another role'}
    assert not ci.appearances_for(entry)


@pytest.mark.parametrize('case', ['unsourced', 'unmatched', 'dupe', 'modified', 'other', 'observer',
                                  'human', 'date', 'wrong_art', 'replaced_sample', 'sponsor', 'empty'])
def test_credit_boundaries(case):
    """拒绝跨周、换图、错署名、变更分母、商业内容或真人。"""
    data, original = issue()
    existing_credit = data['appearances'][0]
    if case == 'unsourced':
        existing_credit['proofs'] = existing_credit['proofs'][2:]
    elif case == 'unmatched':
        existing_credit['proofs'][4]['url'] = 'https://x.com/other/status/2136788545750921511'
    elif case == 'dupe':
        data['appearances'].append(copy.deepcopy(existing_credit))
    elif case == 'modified':
        data['digests']['original-ten.json'] = 'a'*64
    elif case == 'other':
        existing_credit['review']['sha256'] = 'a'*64
    elif case == 'observer':
        existing_credit['proofs'][1]['artist'] = existing_credit['proofs'][0]['artist']
    elif case == 'human':
        existing_credit['review']['depicts_real_people'] = True
    elif case == 'date':
        data['sources']['P11']['published'] = '2026-12-25'
    elif case == 'wrong_art':
        existing_credit['art']['sha256'] = ''
    elif case == 'replaced_sample':
        data['samples']['X'] = data['samples']['TikTok']
    elif case == 'sponsor':
        existing_credit['paid_label'] = True
    else:
        data['appearances'] = []
    with pytest.raises(ValueError):
        ci.validate_appearances(data, original)


@pytest.mark.parametrize('case', ['domain', 'post', 'call', 'signature', 'screen', 'pair', 'hidden'])
def test_fail_closed_on_unknown_version(case):
    """核验静帧归属、具体版本和模型回执，原立绘不得冒充动画帧。"""
    data, original = issue()
    credit = data['appearances'][0]
    frame, check = credit['frame'], credit['review']['screen']
    if case == 'domain':
        frame['image'] = frame['image'].replace('twimg.com/', 'twimg.com.invalid/')
    elif case == 'post':
        frame['page'] = credit['proofs'][0]['url']
    elif case == 'call':
        check['total'] += 1
    elif case == 'signature':
        check['post']['sha256'] = 'a'*64
    elif case == 'screen':
        check['version']['verdict'] = 'HOLD'
    elif case == 'pair':
        check['pair'] = 'UNSURE'
    else:
        frame['caption'].pop('ko')
    with pytest.raises(ValueError):
        ci.validate_appearances(data, original)


def test_frame_audit_readonly(monkeypatch, tmp_path):
    """命令不能同时写档，出现原图漂移时必须失败。"""
    app = create_app(dict(TESTING=True, SECRET_KEY='test', SQLALCHEMY_DATABASE_URI='sqlite://',
                          DATA_DIR=str(tmp_path)))
    runner = app.test_cli_runner()
    monkeypatch.setattr(ci, '_bounded_get', lambda *args: (b'changed', 'image/jpeg'))
    assert runner.invoke(args=['creator-intake', '--check-frames', '--apply']).exit_code != 0
    result = runner.invoke(args=['creator-intake', '--check-frames'])
    assert result.exit_code != 0 and 'art_changed' in result.output


def test_appearance_does_not_change_or_extend_permissions(tmp_path):
    """实测七种语言的回链、主图和名次。改图后撤回关联，不改图库和原始来源。"""
    app = create_app(dict(TESTING=True, SECRET_KEY='test', SQLALCHEMY_DATABASE_URI='sqlite://',
                          DATA_DIR=str(tmp_path)))
    with app.app_context():
        db.create_all()
        client = app.test_client()
        obj = existing()
        original = copy.deepcopy((obj.details, obj.sources))
        db.session.add(obj)
        db.session.commit()
        row, = ci.appearances_for(obj)
        for lang in LOCALES:
            base = '/memes/'+lang+'/'
            path = base+'rankings/animation/'
            listing = client.get(path).get_data(as_text=True)
            profile = client.get(base+'wiki/kasane-teto/').get_data(as_text=True)
            frame = row['card']['frame']
            assert frame['image'] in listing and frame['image'] in profile
            assert frame['caption'][lang] in profile and row['card']['art']['image'] in profile
            assert frame['image'] in client.get(base).get_data(as_text=True)
            assert 'id="'+row['anchor']+'"' in listing and base+'wiki/kasane-teto/' in listing
            assert path+'#'+row['anchor'] in profile and '#3 / 3' in profile
            assert obj.sources[0]['url'] in profile and '6,952' in profile and '/remix/' not in profile
            assert row['event']['post'] in profile and row['event']['post'] in listing
            assert all('href="'+p['url']+'"' in profile for p in row['card']['proofs'])
        assert Entry.query.count() == 1 and (obj.details, obj.sources) == original
        obj.details = dict(obj.details, catalog_hero=dict(obj.details['catalog_hero'], reviewed_media_sha256='a'*64))
        db.session.commit()
        assert client.get('/memes/zh/rankings/animation/').status_code == 404
        assert row['event']['post'] not in client.get('/memes/zh/wiki/kasane-teto/').get_data(as_text=True)
        assert b'rankings/animation/' not in client.get('/memes/sitemap.xml').data
