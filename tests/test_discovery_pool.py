"""入馆之前冻结原帖排名，验证整批重复、补缺与隐私隔离。"""
from datetime import date,timedelta
import json
import pytest
from museum.discovery_pool import import_pool,latest_pool
from museum.open_discovery import discover,INDEX,ROOT

END=date(2026,12,27)


def row(post,likes='2K',reason='verified',**changes):
    """构造不同短码的非定向原帖记录。"""
    return dict(dict(url=f'https://www.instagram.com/p/Code{post}/?ignored=x',preselected=False,
        date='2026-12-24T01:02:03Z',likes=likes,reason=reason,gateway='instagram-fanart'),**changes)


def test_complete_sample(tmp_path):
    """未入馆的热帖影响名次，未知不填零，点赞并列，未审核者不出现在公开结果。"""
    rows=[row(1),row(2,'5K','person'),row(3,None,'missing_likes'),row(4,'2,000'),
          row(5,'4K','unidentified'),row(6,'0','below_threshold'),row(1)]
    assert import_pool(tmp_path,END,rows)['duplicates']==1
    assert latest_pool(tmp_path,END)==({}, {})
    assert import_pool(tmp_path,END,rows,True)['unique']==6
    ranks,stats=latest_pool(tmp_path,END)
    assert stats['coverage']['Instagram']=={'observed':6,'measured':5}
    assert len(ranks)==2 and all(r['position']==3 and r['sample_size']==5 for r in ranks.values())
    assert 'Code2' not in str((ranks,stats))
    assert 'ignored' not in (tmp_path/'discovery-pools.json').read_text()
    assert latest_pool(tmp_path,END+timedelta(days=7))==({}, {})
    import_pool(tmp_path,END,rows,True)
    with pytest.raises(ValueError):
        import_pool(tmp_path,END,[row(1,'6K')],True)
    assert latest_pool(tmp_path,END)==(ranks,stats)


@pytest.mark.parametrize('bad',[dict(reason=''),dict(reason=None),dict(preselected=True),dict(gateway='x-art'),
    dict(url='https://other.example/p/abcde'),dict(date='2026-12-28T00:00:00Z'),dict(date='2026-12-27'),
    dict(likes=None),dict(likes='2,00K'),dict(likes='555'),dict(reason='missing_likes')])
def test_strict(tmp_path,bad):
    """不能因某条格式错误而只导入部分分母。"""
    with pytest.raises(ValueError):
        import_pool(tmp_path,END,[row(1),row(2,**bad)],True)
    assert latest_pool(tmp_path,END)==({}, {})


def test_monthly():
    """跨月时取两个月份目录，重复目录只访问一次。"""
    visited=[]
    def fetch(url):
        """返回相同入口以检查顺序去重。"""
        visited.append(url)
        return b'<a href="/trends/test"></a>'
    discover(date(2026,12,2),fetch,160,monthly=True)
    assert visited==[INDEX,ROOT+'/trends/2026-12',ROOT+'/trends/2026-11',ROOT+'/trends/test']
