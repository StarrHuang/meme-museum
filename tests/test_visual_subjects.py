"""覆盖局部图的审核归属、离线重建和原接口兼容性。"""
import base64
from hashlib import sha256
import json
from pathlib import Path

import pytest

from museum import create_app, creator_intake, similarity
from museum.models import db
from tools.visual_subjects import PACK, regions


def test_region_source_and_lengths():
    """重读标注时忽略已有向量，生产只加载逐字节核准的特征包。"""
    rows = regions(PACK)
    index = similarity._visual_subjects()
    assert len(index) == len(rows) == 13
    assert sum(len(row['views']) for row in rows) == 19
    for row in rows:
        views = index[row['slug'], row['sha256']]
        assert len(views) == len(row['views']) <= 3
        assert all(set(v) == {'box', 'thumb_sha256'} for v in row['views'])
        for vector, feature in views:
            assert len(base64.b64decode(vector, validate=True)) == 432
            assert len(base64.b64decode(feature, validate=True)) == 288


@pytest.mark.parametrize('problem', ['unknown', 'sha', 'bounds', 'count', 'repeat'])
def test_reject_unapproved_regions(tmp_path, problem):
    """错误档案、过多取样、重复区域及过界坐标都要在解码前拒绝。"""
    row = regions(PACK)[0]
    if problem == 'unknown':
        row['slug'] = 'not-in-catalogue'
    elif problem == 'sha':
        row['sha256'] = '0' * 64
    elif problem == 'bounds':
        row['views'][0]['box'][0] = -1
    elif problem == 'count':
        row['views'] = [dict(box=[0, 0, i+1, 1], thumb_sha256=str(i)*64) for i in range(4)]
    else:
        row['views'].append(row['views'][0])
    path = tmp_path/'areas.json'
    path.write_text(json.dumps([row]))
    with pytest.raises(ValueError):
        regions(path)


def test_damaged_index_degrades_without_new_reference(monkeypatch):
    """局部包损坏时原有参考库和整图特征不受影响。"""
    original = Path.read_bytes

    def read(path):
        """仅在内存中模拟审过的特征被替换。"""
        return b'bad' if path == PACK else original(path)

    similarity._visual_subjects.cache_clear()
    with monkeypatch.context() as patch:
        patch.setattr(Path, 'read_bytes', read)
        assert not similarity._visual_subjects()
        assert similarity._visual_features() and similarity._visual_references()
    similarity._visual_subjects.cache_clear()
    assert similarity._visual_subjects()


def test_public_regions_require_matching_primary_and_review(tmp_path, monkeypatch):
    """同一图只占一个位置。撤回、改图或脱离审批记录后不能获得旧参考。"""
    app = create_app(dict(TESTING=True, SECRET_KEY='test', SQLALCHEMY_DATABASE_URI='sqlite://',
                          DATA_DIR=str(tmp_path)))
    row = creator_intake.catalogue()['bob-my-ghost-friend']
    art = row['card']['art']
    vector, feature = 'A'*576, 'A'*384
    monkeypatch.setattr(similarity, '_visual_features', lambda: {sha256(vector.encode()).hexdigest(): feature})
    with app.app_context():
        db.create_all()
        entry = creator_intake.build_record(row)
        sample = similarity.ImageSample(digest=art['sha256'], src=art['image'], vector=vector)
        db.session.add_all((entry, sample))
        db.session.commit()
        client = app.test_client()
        path = '/memes/zh/api/v1/visual-index'

        def load(query='?features=1'):
            """走实际检索接口，保留默认请求作为兼容性对照。"""
            return client.get(path+query).get_json()['items']

        plain, = load('')
        assert 'references' not in plain and 'features' not in plain
        item, = load()
        assert len(item['features']) == 3 and item['features'][0] == feature
        assert len(item['references']) == 2 and item == load()[0]
        assert plain == load('')[0]
        sample.src = art['image']+'?changed=1'
        db.session.commit()
        assert not load()
        sample.src = art['image']
        sample.vector = 'B'*576
        db.session.commit()
        assert 'references' not in load()[0]
        sample.vector = vector
        entry.details = dict(entry.details, creator_evidence='mismatch')
        db.session.commit()
        assert 'references' not in load()[0]
        entry.status = 'pending'
        db.session.commit()
        assert not load()
