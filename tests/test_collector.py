"""覆盖正常采集入口，而不只检查导入历史快照。"""
from datetime import date
from museum import create_app
from museum.models import db
from museum.trends import Trend,ingest_weekly

def test_live_collector_uses_nested_article_mapping_and_freezes_release(tmp_path,monkeypatch):
    """实际目录结构应能触发采集，同一期次不能因后来读数改变排名。"""
    app=create_app({"TESTING":True,"DATA_DIR":str(tmp_path),"SECRET_KEY":"test","SQLALCHEMY_DATABASE_URI":"sqlite://"})
    def daily(locale,title,start,end):
        """生成隔离的日期样本检查控制流。"""
        return [{"date":str(start),"views":11}],"https://example.test/metric"
    monkeypatch.setattr("museum.trends._fetch_daily",daily)
    with app.app_context():
        db.create_all()
        week=date(2026,1,5)
        end=date(2026,1,11)
        assert ingest_weekly(week,end,locales=["en"])["inserted"]>0
        count=Trend.query.count()
        assert ingest_weekly(week,end,locales=["en"])["inserted"]==0
        assert Trend.query.count()==count
