"""在同一后台服务内分别推进每日地区采样和自然周任务。"""
from datetime import datetime, timedelta, timezone
import logging
import time

from . import create_app
from .regions import collect_regions
from .weekly import last_week, run_week


def tick(app, now):
    """地区源故障不阻断周榜，失败的地区只补缺失观测。"""
    try:
        from .social import capture
        capture(app.config["DATA_DIR"])
    except Exception:
        logging.exception("Social charts unavailable")
    from .english import capture as english_capture, snapshot_ig
    from .organic import repair
    for fetch in (english_capture,snapshot_ig,repair):
        try:
            fetch(app.config['DATA_DIR'],now)
        except Exception:
            logging.exception("English collection failed for %s",fetch.__name__)
    with app.app_context():
        try:
            from .intake import review
            result=review(app.config['DATA_DIR'])
            logging.info("social intake pending=%d reviewed=%d",len(result['pending']),result['reviewed'])
        except Exception:
            logging.exception("Social intake failed")
    with app.app_context():
        try:
            collect_regions()
        except Exception:
            logging.exception("Region sampling failed")
    with app.app_context():
        try:
            result = run_week(last_week(now), scheduled=True, now=now)
            if not result.get("reused") and "week" in result:
                logging.info("week=%s discovery=%s candidates=%d metrics=%s screens=%s", result["week"],
                             result.get("coverage", {}).get("observed_days"), len(result.get("candidates", [])),
                             result.get("metrics", {}).get("status"), result.get("screens"))
        except Exception:
            logging.exception("Weekly collection failed")
    with app.app_context():
        try:
            from .scout import scout
            from .signals import live_schedule_week
            if live_schedule_week(now) == now.date() - timedelta(days=now.weekday()):
                report = scout(now)
                if not report.get("reused"):
                    logging.info("scout complete=%s templates=%s", report.get("complete"), report.get("templates"))
        except Exception:
            logging.exception("Extra weekly sources unavailable")
    with app.app_context():
        try:
            from .radar import run_maintenance
            result = run_maintenance(now.date())
            logging.info("radar created=%d processed=%d calls=%d budget_remaining=%d",
                         result.get("created", 0), result.get("processed", 0),
                         result.get("http_calls", 0), result.get("http_budget_remaining", 0))
        except Exception:
            logging.exception("Radar maintenance failed")


def run():
    """启动即检查，之后按 UTC 整点唤醒。已完成周期只查本地状态。"""
    logging.basicConfig(level=logging.INFO)
    app = create_app()
    while True:
        tick(app, datetime.now(timezone.utc))
        time.sleep(3600 - time.time() % 3600)


if __name__ == "__main__":
    run()
