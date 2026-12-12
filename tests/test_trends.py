import io
import json
import tempfile
import unittest
import urllib.error
from datetime import date, datetime, timezone
from unittest.mock import patch

from museum import create_app
from museum.models import Entry, db
from museum.trends import (Trend, _fetch_views, _request_json, _store_records, available_weeks,
                           ingest_weekly, seed_portable_data, weekly_rankings)


class TrendTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "test-only-key",
            "DATA_DIR": self.temp.name,
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
        })
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()
        self.temp.cleanup()

    def test_partial_week_is_not_reported_as_complete(self):
        rows = [{"timestamp": day + "00", "views": 3} for day in ["20261130", "20261201", "20261202", "20261203", "20261204", "20261205"]]
        payload = io.BytesIO(json.dumps({"items": rows}).encode())
        with patch("museum.trends.urllib.request.urlopen", return_value=payload):
            views, _ = _fetch_views("en", "Shrek", date(2026, 11, 30), date(2026, 12, 6))
        self.assertIsNone(views)

    def test_collector_accepts_exact_seven_days_and_rejects_duplicates(self):
        days = ["20261130", "20261201", "20261202", "20261203", "20261204", "20261205", "20261206"]
        rows = [{"timestamp": day + "00", "views": 3} for day in days]
        with patch("museum.trends.urllib.request.urlopen", return_value=io.BytesIO(json.dumps({"items": rows}).encode())):
            views, _ = _fetch_views("en", "Shrek", date(2026, 11, 30), date(2026, 12, 6))
        self.assertEqual(views, 21)
        duplicate = rows[:-1] + [{"timestamp": "2026120500", "views": 3}, {"timestamp": "2026120700", "views": 3}]
        with patch("museum.trends.urllib.request.urlopen", return_value=io.BytesIO(json.dumps({"items": duplicate}).encode())):
            views, _ = _fetch_views("en", "Shrek", date(2026, 11, 30), date(2026, 12, 6))
        self.assertIsNone(views)

    def test_collector_rejects_non_monday_or_non_seven_day_window(self):
        with self.assertRaises(ValueError):
            ingest_weekly(date(2026, 11, 30), date(2026, 12, 5), locales=["en"], session=db.session)
        with self.assertRaises(ValueError):
            ingest_weekly(date(2026, 12, 1), date(2026, 12, 7), locales=["en"], session=db.session)

    def test_snapshot_seeds_basic_entries_and_rankings_in_throwaway_db(self):
        result = seed_portable_data()
        self.assertGreater(result["trends"], 0)
        entry = db.session.get(Entry, "yoda")
        self.assertIsNotNone(entry)
        self.assertEqual(entry.status, "basic")
        self.assertEqual(entry.details["first_appearance"], "2026-11-23")
        board = weekly_rankings(region="global", locale="all")
        self.assertEqual(board["week_start"], "2026-11-30")
        self.assertEqual(board["coverage"]["observed"], 10)
        self.assertEqual(board["coverage"]["tracked"], 37)
        self.assertEqual(available_weeks()[0], {"week_start": "2026-11-30", "week_end": "2026-12-06"})
        self.assertTrue(all(len(item.daily_views) == 7 for item in db.session.query(Trend).all()))
        self.assertTrue(all(row["source_url"].startswith("https://wikimedia.org/") for item in board["rankings"] for row in item["editions"]))

    def test_existing_week_observation_is_immutable(self):
        ts = datetime(2026, 12, 11, tzinfo=timezone.utc).isoformat()
        base = {"region": "global", "locale": "en", "slug": "shrek", "page_title": "Shrek (character)",
                "week_start": "2026-12-07", "week_end": "2026-12-13", "views": 100,
                "previous_views": 80, "change_pct": 25.0, "source_url": "https://wikimedia.org/test", "observed_at": ts}
        self.assertEqual(_store_records([base], db.session), 1)
        changed = {**base, "views": 900, "observed_at": datetime.now(timezone.utc).isoformat()}
        self.assertEqual(_store_records([changed], db.session), 0)
        self.assertEqual(_store_records([{**base, "slug": "yoda"}], db.session), 0)
        stored = db.session.query(Trend).filter_by(slug="shrek", week_start=date(2026, 12, 7)).one()
        self.assertEqual(stored.views, 100)

    def test_legacy_coverage_and_readings_survive_new_mappings(self):
        """历史观测及语言版分母不随新条目变化，也不为重跑发请求。"""
        seed_portable_data()
        db.session.add(Entry(slug="new", status="basic", details={"article_titles": {"zh": "新角色"}}))
        db.session.commit()
        with patch("museum.trends._fetch_daily") as fetch:
            result = ingest_weekly(date(2026, 11, 30), date(2026, 12, 6))
        fetch.assert_not_called()
        self.assertEqual((result["status"], result["observed"], result["tracked"]), ("published", 10, 37))
        self.assertEqual(weekly_rankings(locale="zh", week_start="2026-11-30")["coverage"]["tracked"], 5)
        self.assertEqual(weekly_rankings()["coverage"]["tracked"], 37)

    def test_collector_rejects_wrong_article_project_and_invalid_readings(self):
        """校验来源口径及日值，不能混入另一实体、爬虫、零填充或小数。"""
        rows = [{"timestamp": f"202601{day:02d}00", "views": 0} for day in range(5, 12)]
        for invalid in ({"article": "Wrong"}, {"project": "fr.wikipedia"}, {"agent": "spider"},
                        {"views": True}, {"views": 1.2}, {"views": -1}, {"views": None}, {"timestamp": "2026010518"}):
            with self.subTest(invalid=invalid), patch("museum.trends._request_json",
                                                    return_value={"items": [{**rows[0], **invalid}, *rows[1:]]}):
                self.assertIsNone(_fetch_views("en", "Yoda", date(2026, 1, 5), date(2026, 1, 11))[0])

    def test_api_throttle_defers_other_requests(self):
        """限流期间不向服务重复发请求。"""
        url = "https://example.test/pageviews"
        error = urllib.error.HTTPError(url, 429, "Busy", {"Retry-After": "900"}, None)
        with patch("museum.trends._paused_until", 0), patch("museum.trends._next_request", 0), \
                patch("museum.trends.urllib.request.urlopen", side_effect=error) as request:
            with patch("museum.trends.time.time", return_value=100):
                self.assertEqual(_request_json(url, 1), {})
            with patch("museum.trends.time.time", return_value=800):
                self.assertEqual(_request_json(url, 1), {})
            request.assert_called_once()


if __name__ == "__main__":
    unittest.main()
