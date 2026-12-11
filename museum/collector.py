"""定时追踪最近一个完整自然周，并保留历史。"""
from datetime import datetime, timedelta, timezone
import logging
import time
from . import create_app
from .regions import collect_regions
from .trends import ingest_weekly

def run():
    """每天重新尝试缺失观测，已有周记录由唯一约束保护。"""
    app=create_app()
    while True:
        today=datetime.now(timezone.utc).date()
        last_sunday=today-timedelta(days=today.weekday()+1)
        try:
            with app.app_context():
                collect_regions()
                ingest_weekly(last_sunday-timedelta(days=6),last_sunday)
        except Exception:
            logging.exception("Weekly collection did not complete")
        time.sleep(86400)

if __name__=="__main__":
    run()
