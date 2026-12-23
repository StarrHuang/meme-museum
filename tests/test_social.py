"""中文日榜可复算性与失败保护。"""
from datetime import date
from types import SimpleNamespace
import pytest
from museum.social import ranking,parse
from museum import signals

def test_shared():
    """同名长词不重计，多角色均摊，同日同平台择优，重复存档给出对照。"""
    entries=[SimpleNamespace(slug=n,names={'zh':n+' / Artist'}) for n in ['甲甲','乙乙','甲甲蛋']]
    data={k:dict(day='2026-12-'+day,board=b,rows=[[1,title,40]]) for k,day,b,title in
        [('a','21','douyin','甲甲乙乙'),('b','21','douyin/topics','甲甲乙乙'),('c','22','douyin','甲甲乙乙'),('d','22','weibo','甲甲蛋')]}
    result=ranking(entries,data,date(2026,12,22))
    assert result['duplicates']==1
    assert [(r['value'],r['rank']) for r in result['rows']]==[(100,1)]*3
    assert next(r['distinct_rank'] for r in result['rows'] if r['slug']=='甲甲')==2

def test_invalid():
    """拒绝错日、空壳与缺行。"""
    with pytest.raises(ValueError):
        parse('2026年12月22日 读取的 10 条',date(2026,12,22))

def test_cooldown(monkeypatch):
    """限流只暂停一段时间，并保留双字中文名。"""
    assert '奶蛙' in signals._clean_aliases(['奶蛙'])
    monkeypatch.setattr(signals,'_google_paused',10)
    monkeypatch.setattr(signals.sleep_clock,'monotonic',lambda:11)
    monkeypatch.setattr(signals,'_google_next_request',0)
    def checked(*a,**kw):
        """过期后重新发起请求。"""
        raise LookupError
    monkeypatch.setattr(signals.requests,'get',checked)
    with pytest.raises(LookupError):
        signals.fetch_google_news(['奶蛙'],'zh-TW','TW','zh-TW',signals._utc(None),signals._utc(None))
