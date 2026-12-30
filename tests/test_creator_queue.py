"""回放不同措辞、相同原帖和限制转载时的分流，避免备注替代审核。"""
import json

import pytest

from tools import creator_queue as q
from tools.creator_context import propose
from tools.visual_clusters import cluster_rows, read_manifest


def record(i, **changes):
    """制作有署名、无真人和广告的匿名测试行。"""
    row = dict(id=f'N{i}', url=f'https://x.com/artist/status/{2136794360893300850+i}',
               safe=True, product=False, promotion=False, real_person=False,
               bound=True, access='visual', identity='open', frames=['frame.jpg'])
    return {**row, **changes}


def test_all_notes_route_by_preflight(tmp_path):
    """三种表述、空字段及多语种备注走同一队列，超出 25 条的部分独立成批。"""
    rows = [record(i, note=t) for i,t in enumerate(
        ['未确认固定身份','原创形象，未核实固定身份','未核实专名与独立出处','unknown','']*6)]
    rows.extend([record(30,identity='known'),record(31,access='links_only',frames=[]),
                 record(32,promotion=True),record(33,real_person=True),record(34,safe=False),
                 record(35,product=True),record(36,bound=False),record(37,identity=''),
                 record(38,frames=[])])
    manifest=tmp_path/'input.json'
    manifest.write_text(json.dumps(rows))
    dest=tmp_path/'queue'
    decisions=q.prepare(manifest,dest)
    batches=[json.loads(p.read_bytes()) for p in sorted(dest.glob('seeds-*.json'))]
    assert [len(v)for v in batches]==[25,5] and sum(batches,[])==[r['id']for r in rows[:30]]
    assert [d['lane'] for d in decisions[30:]]==['known','links_only']+['hold']*7
    assert json.loads((dest/'links-only.json').read_bytes())==[decisions[31]]
    assert 'frames' not in decisions[31]
    with pytest.raises(FileExistsError):
        q.prepare(manifest,dest)


def test_missing_flags_and_canonical_post():
    """快照内同一个作品更换 URL 仍不能重复进入队列。"""
    first=record(0)
    for key in ('identity','bound','access','safe','product','promotion','real_person'):
        assert q.disposition({k:v for k,v in first.items() if k!=key})[0]=='hold'
    with pytest.raises(ValueError,match='duplicate_post'):
        q.route([first,record(1,url=first['url'].replace('x.com','twitter.com')+'/photo/1')])


def test_author_restriction_reaches_both_tools(tmp_path):
    """即使下游误传附带文件的条目也不得打开、提取向量或查询该作者。"""
    restricted=record(1,access='links_only')
    manifest=tmp_path/'restricted.json'
    manifest.write_text(json.dumps([restricted]))
    with pytest.raises(ValueError,match='不得附带帧'):
        read_manifest(manifest)
    assert propose([restricted],['N1'],live=True)[0]['status']=='screened_out'
    assert cluster_rows([restricted],tmp_path,.78,5)['stats']['eligible_rows']==0
    assert not propose([record(2)],['N2'],extra=[restricted])[0]['links']
