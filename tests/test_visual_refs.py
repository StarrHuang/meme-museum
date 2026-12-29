"""验证锁定角色参考特征的来源边界和公开索引行为。"""
import json
import base64
from collections import Counter
from hashlib import sha256
from pathlib import Path
import shutil
import subprocess

import pytest
from PIL import Image

from museum import create_app
from museum.bootstrap import initialize_database
from museum.similarity import checked_references, _visual_features, append_features
from tools.recall_batch import render
from tools.recall_library import MANIFEST, checked_tile, pixels, records, original
from tools.recall_rank import neighbors

COUNTS = {'capylulu': 7, 'milky-frog': 6, 'milk-egg': 2, 'milk-dragon': 2, 'da-wan-ji': 2,
          'paddi': 1, 'tibbie': 1, 'wolffy': 1, 'pleasant-goat': 1, 'pingtouge': 1}


def test_visual_reference_manifest_is_bounded_and_traceable():
    """原有四件的来源必须保持不变。新库只对已入馆的十个角色发布向量。"""
    path=Path(__file__).parents[1]/"museum"/"data"/"visual-references.json"
    rows=json.loads(path.read_text(encoding="utf-8"))["references"]
    expected={
        "capylulu":{
            "https://www.sina.cn/news/detail/5288738588201796.html":{
                "5f1feda7cd03babb9bf270ad99956e9e9341d0115aa21051319aedcf6dac4885",
                "664883bb5faf772bcd19dabc2d1c108cfccb07a1f56ecb181e8228642e1e101a",
            }
        },
        "milky-frog":{
            "https://works.cohub.live/w/0d0f026e-322c-4d1b-bd87-3d67c2ba7454/milk-frog-wiki/839b74847078/content/index.html":{
                "4247d355fae1df84de902fe55ddd8b9fe25d5c6415b93de320b75b965e3dc5a4",
                "d1789a8d3924954e65353115b463a785fee2fc6c6ece8478e2f52e0d2ce722cd",
            }
        },
    }
    assert len(rows)==24
    assert {(row["slug"],row["source"],row["sha256"]) for row in rows}>={
        (slug,source,digest)
        for slug,sources in expected.items()
        for source,digests in sources.items()
        for digest in digests
    }
    assert all(len(base64.b64decode(row["vector"],validate=True))==432 for row in rows)
    raw = path.read_bytes()
    assert Counter(row['slug'] for row in rows) == COUNTS
    assert json.loads(raw)['manifest_sha256'] == sha256(MANIFEST.read_bytes()).hexdigest()
    assert {k:len(v) for k,v in checked_references(raw).items()} == COUNTS
    assert checked_references(raw.replace(b'capylulu', b'other')) == {}
    refs = records()
    assert len(refs) == 28 and len({r['sha256'] for r in refs}) == 28
    assert {r['slug'] for r in refs if r.get('control')} == {
        'milk-bean', 'milk-mouse', 'milk-cat', 'little-capybara'}
    assert [r['sha256'] for r in refs if not r.get('control')] == [r['sha256'] for r in rows]
    for row in refs:
        if row['image'].startswith('https://trends-world.com/'):
            assert sha256(original(row)).hexdigest() == row['sha256']


def test_public_visual_index_exposes_only_valid_public_role_references(tmp_path):
    """参考向量仅附在对应的公开角色条目，原索引字段继续可用。"""
    app=create_app({"TESTING":True,"DATA_DIR":str(tmp_path),"SQLALCHEMY_DATABASE_URI":"sqlite://"})
    with app.app_context():
        initialize_database()
    items=app.test_client().get("/memes/zh/api/v1/visual-index").json["items"]
    by_slug={}
    for item in items:
        assert len(item["vector"])>0
        by_slug.setdefault(item["slug"],[]).append(item)
    for slug in ("capylulu","milky-frog"):
        matching=[item for item in by_slug[slug] if item.get("references")]
        assert matching
        assert all(len(item["references"])==COUNTS[slug] for item in matching)
        assert all(item["id"].startswith("wiki/") for item in matching)
    assert not any(item.get("references") for slug,entries in by_slug.items() if slug not in COUNTS for item in entries)
    assert not any('features' in item for item in items)
    more=app.test_client().get('/memes/zh/api/v1/visual-index?features=1').json['items']
    assert [item['id'] for item in items] == [item['id'] for item in more]
    for item in more:
        if item.get('references'):
            assert len(item['features']) == len(item['references'])+1
            assert all(len(base64.b64decode(v, validate=True)) == 288 for v in item['features'][1:])
    changed = dict(vector='Z'*576)
    append_features(changed, _visual_features())
    assert 'features' not in changed


def test_references_fail_closed(tmp_path):
    """不能用同名的其他图片替换已验收的缓存，不能把同一页的图分到两组。"""
    pic = Image.new('RGB',(160,140),'yellow')
    path = tmp_path/'R1.png'
    pic.save(path)
    row = dict(tag='R1', slug='milky-frog', source='https://example.org/source',
               path=str(path), sha256=sha256(path.read_bytes()).hexdigest(), thumb_sha256=pixels(pic))
    assert checked_tile(row,tmp_path).size == pic.size
    with pytest.raises(ValueError,match='来源相同'):
        render(dict(reference=[row],queries=[dict(row,tag='Q1',source=row['source']+'#more')]),tmp_path/'new')
    Image.new('RGB',(160,140),'blue').save(path)
    with pytest.raises(ValueError,match='像素'):
        checked_tile(row,tmp_path)


def test_cache_only_the_versioned_visual_encoder(tmp_path):
    """带版本的精确资源可私有缓存。未指定版本、错误页、其他脚本和查询图不适用。"""
    app = create_app(dict(TESTING=True, DATA_DIR=str(tmp_path), SQLALCHEMY_DATABASE_URI='sqlite://'))
    client = app.test_client()
    for suffix in ('visual/encoder-v1.bin', 'visual/encoder.js?v=1'):
        response = client.get('/memes/static/'+suffix)
        assert response.status_code == 200
        assert response.cache_control.private and response.cache_control.max_age == 604800
        assert 'immutable' in response.headers['Cache-Control']
        assert 'Set-Cookie' not in response.headers
        cached = client.get('/memes/static/'+suffix, headers={'If-None-Match': response.headers['ETag']})
        assert cached.status_code == 304 and cached.cache_control.max_age == 604800
    for other in ('visual/encoder.js','visual/encoder.js?v=2','visual/encoder.js?v=1&x=1',
                  'visual/encoder-v1.bin?z','discover.js?v=17','other.bin'):
        result = client.get('/memes/static/'+other)
        assert 'immutable' not in result.headers.get('Cache-Control', '')


def test_visual_neighbors_group_one_name():
    """同一角色多个角度只占一位，不把易混对照自动升级为角色。"""
    a = dict(tag='R1',slug='blue',name='蓝')
    b = dict(tag='R3',slug='red',name='红',control=True)
    choices=neighbors([(a,[.9,.1]),(dict(a,tag='R2'),[1,0]),(b,[.4,.6])],[1,0])
    assert [x['ref'] for x in choices] == ['R2','R3'] and choices[-1]['control']


@pytest.mark.skipif(not shutil.which('node'),reason='本机 Node 未安装')
def test_local_encoder_is_deterministic():
    """两个相同输入得到相同的 288 字节输出，不同色块不能被编码成同一结果。"""
    root=Path(__file__).resolve().parents[1]
    raw=(root/'museum/static/visual/encoder-v1.bin').read_bytes()
    assert sha256(raw).hexdigest() == '94502b8b941c685ef4c77a903782c578b06635895b6dc440b5777c7ad1fb698f'
    a = bytes([60,30,200])*(160*160)
    b = bytes([40,180,30])*(160*160)
    p=subprocess.run(['node',str(root/'tools/visual_encode.cjs')],input=a+b+a,capture_output=True,
                     check=True,timeout=15)
    results=[base64.b64decode(row,validate=True)for row in p.stdout.splitlines()]
    assert len(results)==3 and results[0]==results[2]!=results[1]
    assert all(len(s)==288 for s in results)
