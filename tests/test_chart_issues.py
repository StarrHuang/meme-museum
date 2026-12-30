"""固定刊期、署名分享、公开许可和同意统计的边界。"""
import csv
from datetime import date
from html import unescape
from io import StringIO
import json
import os
import re
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from museum import LOCALES, chart_issues as ci, create_app, english
from museum.bootstrap import initialize_database
from museum.engagement import Engagement
from museum.models import db, Entry


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    """隔离库补齐测试所需的公开名称，不依赖外网和生产实例。"""
    app = create_app({"TESTING": True, "DATA_DIR": str(tmp_path_factory.mktemp("issues")),
                      "PUBLIC_ORIGIN": "https://testing.example", "SECRET_KEY": os.urandom(32),
                      "SQLALCHEMY_DATABASE_URI": "sqlite://"})
    with app.app_context():
        initialize_database()
        existing = {r.slug for r in Entry.query.all()}
        for slug in {r[0] for d in ci.catalogue().values() for r in d["hits"]} - existing:
            db.session.add(Entry(slug=slug, names={"en": slug}, status="basic", summaries={"en": "public"}))
        db.session.commit()
    return app


def packet(text):
    """只读取嵌入页面的公开引用参数。"""
    return json.loads(re.search(r'<script type="application/json" id="press-packet">(.*?)</script>', text)[1])


def test_coverage_and_independent_scoring():
    """用集合独立复算，不预置人工分数，保留完整日期与并列。"""
    assert ci.interval("weekly", "2026-01-05") == ("2025-12-30", "2026-01-05")
    assert not ci.provisional({"kind": "monthly", "end": "2024-02-29"})
    assert ci.provisional({"kind": "monthly", "end": "2024-02-28"})
    snapshot = ci.catalogue()["weekly", "2026-12-29"]
    assert (len(snapshot["pages"]), ci.coverage(snapshot)["expected"]) == (85, 105)
    for item in ci.catalogue().values():
        raw = {}
        for slug, key, _, _ in item["hits"]:
            raw.setdefault(slug, set()).add((key.split("/")[0], key.split("/")[-1]))
        assert len(raw) == len(ci.score(item))
        for row in ci.score(item):
            size = len(raw[row["slug"]])
            assert row["count"] == size
            assert row["rank"] == 1 + sum(len(v) > size for v in raw.values())


def test_noise_and_duplicate_regions():
    """地名、企业、推广和小时快照不计。X 同日两区只给一分，保留两个证据。"""
    entries = [SimpleNamespace(names={"en": name, "zh": zh}, slug=slug) for slug, name, zh in
               [("rica", "Rica", "丽卡"), ("p", "Pingtouge", "平头哥"), ("s", "Shrek", "史瑞克")]]
    daily = {}
    for board in ("x/us", "x/gb", "threads", "douyin", "tiktok/videos-us"):
        day = "2026-12-29"
        titles = ["Shrek", "Costa Rica", "#BrandPartner Shrek", "平头哥芯片训练模型"]
        daily[f"{board}/{day}"] = dict(board=board, day=day, sha="a" * 64, sample=board == "threads",
                                      rows=[[i, t, None] for i, t in enumerate(titles, 1)])
    daily["tiktok/videos-us/2026-12-29"].update(videos={"1": "paid"}, paid_videos=["paid"])
    result = ci.build(entries, daily, "weekly", day)
    rows = ci.score(result)
    assert len(rows) == 1 and rows[0]["slug"] == "s" and rows[0]["count"] == 1
    assert len(rows[0]["events"][0]["evidence"]) == 2
    assert ci.coverage(result)["observed"] == 4
    with pytest.raises(ValueError):
        ci.source("x/gb/2026-12-29", "https://invalid.example")
    daily["x/us/2026-12-29"]["rows"][0][0] = 3
    with pytest.raises(ValueError):
        ci.build(entries, daily, "weekly", day)


def test_first_reading_is_not_a_like_count():
    """首个观测日没有变化列。只接受已知的天数表头和完整日期。"""
    day = date(2026, 12, 10)
    text = ("# Search on December 10, 2026 (all 1)\nCanonical page: " + english.ROOT +
            "tiktok/searches/2026-12-10/\nThis is the first day kept for this board, so there is no change.\n"
            "| Rank | Entry | Days on |\n| 1 | [name](https://www.tiktok.com/) | 1/1 |")
    assert english.parse(text, "tiktok/searches", day) == [[1, "name", None]]
    for bad in ("first day", "Days on", "1/1"):
        with pytest.raises(ValueError):
            english.parse(text.replace(bad, "bad"), "tiktok/searches", day)


def test_publication_routes_and_csv(app):
    """短链只跳到本馆最新公开刊期。CSV 的计数列可复算，快照和月结始终分开。"""
    client = app.test_client()
    site = client.get("/memes/sitemap.xml").text
    for lang in LOCALES:
        for (kind, end), item in ci.catalogue().items():
            path = f"/memes/{lang}/rankings/{kind}/{end}/"
            page = client.get(path + "?via=x&private=ignored")
            assert page.status_code == 200 and path in site
            data = packet(page.text)
            assert data["url"] == "https://testing.example" + path
            assert "ignored" not in str(data)
            assert page.text.count('hreflang="') == 8
            assert "trends-world.com" not in data["intent"]
            assert parse_qs(urlsplit(data["intent"]).query)["url"] == [data["url"] + "?via=x"]
            assert data["sample"].startswith(str(len(item["pages"])) + "/")
            assert unescape(page.text).count("data-rank-card") == len(ci.score(item))
    for kind in ("weekly", "monthly"):
        path = "/memes/en/rankings/" + kind + "/"
        assert client.get(path).location == path + max(end for key, end in ci.catalogue() if key == kind) + "/"
        for bad in ("2027-02-31/", "2026-12-29/foo", "2026-12-29/card.svg"):
            assert client.get(path + bad).status_code == 404
    path = "/memes/en/rankings/monthly/2026-12-29/"
    rows = list(csv.DictReader(StringIO(client.get(path + "data.csv").data.decode("utf-8-sig"))))
    sources = list(csv.DictReader(StringIO(client.get(path + "sources.csv").data.decode("utf-8-sig"))))
    assert len(sources) == 348 and len(rows) == 119
    assert all(r["url"].startswith("https://") and len(r["source_sha256"]) == 64 for r in sources)
    for slug in {row["slug"] for row in rows}:
        subset = [r for r in rows if r["slug"] == slug]
        assert sum(int(r["counted"]) for r in subset) == int(subset[0]["platform_days"])
    for value in (" +2", "=1", "\r\t@func", "－1", "-1"):
        assert ci.spreadsheet_cell(value).startswith("'")
    assert ci.spreadsheet_cell("正常") == "正常"
    assert client.get(path + "card.png").status_code == 404  # 自托管不能返回原站的二维码。


def test_withdrawal(app):
    """撤展后不通过旧图、索引或 CSV 泄露内容，恢复后名次不变。"""
    client = app.test_client()
    path = "/memes/en/rankings/monthly/2026-12-29/"
    before = client.get(path + "data.csv").data
    with app.app_context():
        target = db.session.get(Entry, "capylulu")
        original = target.status
        target.status = "pending"
        db.session.commit()
    try:
        assert path not in client.get("/memes/sitemap.xml").text
        for tail in ("", "sources.csv", "data.csv", "card.png"):
            assert client.get(path + tail).status_code == 404
    finally:
        with app.app_context():
            db.session.get(Entry, "capylulu").status = original
            db.session.commit()
    assert client.get(path + "data.csv").data == before


def test_source_and_consent(app):
    """真人仅引用。点击编辑器、下载和回访都不冒充发帖，未同意不计。"""
    client = app.test_client()
    for key, credit, image in [("wiki/milky-frog", "Neta", True), ("wiki/distracted-boyfriend", "Antonio Guillem", False),
                                ("works/nai-wa-belly-laugh", "Maple498", True), ("wiki/capylulu", "ptgptg6", False)]:
        value = packet(client.get("/memes/zh/" + key + "/?untrusted=ab").text)
        assert bool(value["image"]) == image
        assert credit in value["credit"] and credit in value["quote"]
        assert "Meme Museum" in value["quote"] and "untrusted" not in str(value)
    with client.session_transaction(path="/memes/") as session:
        headers = {"X-CSRF-Token": session["csrf"]}
    url = "/memes/en/activity/"
    data = dict(action="x_intent", id="rankings/weekly/2026-12-29")
    assert client.post(url, json=data, headers=headers).status_code == 400
    data["optIn"] = True
    assert client.post(url, json=data, headers={**headers, "Sec-GPC": "1"}).status_code == 204
    assert client.post(url, json={**data, "id": "rankings/weekly/bad"}, headers=headers).status_code == 404
    assert client.post(url, json={**data, "action": "posted"}, headers=headers).status_code == 400
    with app.app_context():
        assert Engagement.query.count() == 0
    for action in ("x_intent", "x_intent", "card_download", "visit_x", "visit_card"):
        assert client.post(url, json={**data, "action": action}, headers=headers).status_code == 204
    with app.app_context():
        assert Engagement.query.count() == 4
