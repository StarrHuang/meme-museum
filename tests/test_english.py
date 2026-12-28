"""英文榜公开来源、推广和交叉归因回归。"""
from datetime import date
from types import SimpleNamespace
import json
import pytest
from museum import english as en


def test_archive():
    """拒绝错日、错误表头和不完整榜。"""
    day=date(2026,12,23)
    body='# Threads trending topics on December 23, 2026 (all 1)\nCanonical page: '+en.ROOT+'threads/2026-12-23/\n| Rank | Entry | Posts | Change | Days on |\n| 1 | [A](https://www.threads.com/) | 54 | new | 1/7 |'
    assert en.parse(body,'threads',day)==[[1,'A',54]]
    for bad in ('all 1','Posts','December'):
        with pytest.raises(ValueError):
            en.parse(body.replace(bad,'bad'),'threads',day)


def test_english_scoring(tmp_path):
    """跨地区取一次，去除推广时保留非推广次优名次，避免普通词误判。"""
    day=date(2026,12,23)
    entries=[SimpleNamespace(slug=n,names={'en':n}) for n in ('Shrek','Static','Tony Stark')]
    data={b:dict(day=str(day),board=b,rows=[[1,'#Ad Shrek',None],[2,'TonyStark and Shrek',None],[3,'Static electricity',None]]) for b in ['x/us','x/gb']}
    (tmp_path/'english-days.json').write_text(json.dumps(data))
    r=en.current(iter(entries),tmp_path,day)
    assert [(v['slug'],v['value'],v['unmarked']) for v in r['rows']]==[('Shrek',33.33,1),('Tony Stark',33.33,1)]
    assert r['rows'][1]['including_disclosures']==2
    assert r['count']==6 and r['seen']==2


def test_sample_staleness():
    """样本拒绝过期或异常占比。"""
    body='Last updated December 23, 2026 50 Videos sampled'+''.join(f'<tr><td>{i}</td><td>#x{i}</td><td>5%</td><td>30</td></tr>' for i in range(1,11))
    assert en.instagram(body,date(2026,12,24))['size']==50
    with pytest.raises(ValueError):
        en.instagram(body,date(2026,12,26))
