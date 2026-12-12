"""覆盖模型展厅的公开范围、署名、权限和资产路由。"""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from museum import create_app
from museum.dimension import COPY, has_model, model_evidence_status
from museum.models import Entry, User, Work, db
from museum.studio import seed_exhibit


@pytest.fixture()
def app(tmp_path):
    """建立含原创 Signal Moth 的隔离应用。"""
    application = create_app({
        "TESTING": True,
        "SECRET_KEY": "dimension-test-secret",
        "DATA_DIR": str(tmp_path),
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'dimension.sqlite'}",
        "PUBLIC_ORIGIN": "https://museum.test",
    })
    with application.app_context():
        db.create_all()
        seed_exhibit(db, Entry, Work, User)
    yield application
    with application.app_context():
        db.session.remove()
        db.drop_all()


def _approved_views(slug):
    """建立三张已复核、来源与许可分列的创作者参考图记录。"""
    return [
        {"slug": slug, "version": "turnaround-1", "kind": "creator", "subject": "character",
         "angle": angle, "path": f"proof/{angle}.png", "source": f"https://creator.example/{angle}",
         "credit": "Creator Studio", "rights": "licensed-display",
         "permission_url": "https://creator.example/license", "sha256": f"{index:064x}"}
        for index, angle in enumerate(("front", "side", "back"), 1)
    ]


def test_signal_moth_model_room_is_indexable_in_all_locales_with_absolute_raster_og(app):
    """原创角色 3D 页提供稳定多语言 URL 与真实、绝对 OG 图片。"""
    client = app.test_client()
    for lang in ("en", "zh", "es", "pt", "fr", "ja", "ko"):
        response = client.get(f"/memes/{lang}/wiki/signal-moth/model/")
        page = response.get_data(as_text=True)
        assert response.status_code == 200
        assert 'https://museum.test/memes/static/exhibits/signal-moth-lost-frequency.png' in page
        assert 'content="noindex,follow"' not in page
        assert 'data-model-url="/memes/static/models/signal-moth-studio.glb"' in page
        assert 'dimension-viewer.js' in page
        assert 'signal-moth-model-sheet.svg' in page


def test_gltf_and_local_three_bundle_are_served_from_museum_static(app):
    """可下载 GLB 与本地打包查看器无需 CDN 即可访问。"""
    client = app.test_client()
    model = client.get("/memes/static/models/signal-moth-studio.glb")
    viewer = client.get("/memes/static/dimension-viewer.js")
    assert model.status_code == viewer.status_code == 200
    assert model.data[:4] == b"glTF"
    assert len(model.data) > 50_000
    assert b"GLTFLoader" in viewer.data
    assert b"OrbitControls" in viewer.data


def test_signal_moth_geometry_report_is_bound_to_current_asset_and_shows_three_views(app):
    """馆内对照报告绑定当前 GLB，三种语言都标出方法、指标和导出证据。"""
    root = Path(__file__).resolve().parents[1]
    report_path = root / "museum/static/models/signal-moth-geometry.json"
    model_path = root / "museum/static/models/signal-moth-studio.glb"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    model_hash = hashlib.sha256(model_path.read_bytes()).hexdigest()
    assert report["status"] == "interpretive_reconstruction"
    assert report["official_accuracy_claim"] is False
    assert report["model"]["sha256"] == model_hash
    assert set(report["views"]) == {"front", "side", "back"}
    for angle in ("front", "side", "back"):
        metrics = report["views"][angle]
        assert 0 < metrics["silhouette_iou_pct"] <= 100
        assert 0 <= metrics["mean_landmark_deviation_pct_height"] < 15
        assert report["change"][angle]["iou_delta_pp"] > 0
        assert report["change"][angle]["landmark_deviation_delta_pp"] < 0

    client = app.test_client()
    for lang in ("en", "zh", "es", "pt", "fr", "ja", "ko"):
        page = client.get(f"/memes/{lang}/wiki/signal-moth/model/").get_data(as_text=True)
        assert "geometry-review" in page
        assert COPY[lang]["geometry_title"] in page
        assert COPY[lang]["geometry_iou"] in page
        assert COPY[lang]["geometry_points"] in page
        assert "/memes/static/models/signal-moth-geometry.png" in page
        assert "/memes/static/models/signal-moth-geometry.json" in page
    chinese_page = client.get("/memes/zh/wiki/signal-moth/model/").get_data(as_text=True)
    assert "不是官方准确率" in chinese_page
    assert "轮廓重叠" in chinese_page


def test_signal_moth_comparison_evidence_is_served_as_local_static_assets(app):
    """三视图重叠图和测量 JSON 可由展厅本地静态路由读取。"""
    client = app.test_client()
    image = client.get("/memes/static/models/signal-moth-geometry.png")
    report = client.get("/memes/static/models/signal-moth-geometry.json")
    assert image.status_code == report.status_code == 200
    assert image.mimetype == "image/png"
    assert image.data[:8] == b"\x89PNG\r\n\x1a\n"
    assert json.loads(report.data)["official_accuracy_claim"] is False


def test_scout_archive_evidence_partial_uses_only_recorded_images_views_and_rights(app):
    """Scout 来源档案只显示已登记的单图、多视图和改编许可状态。"""
    root = Path(__file__).resolve().parents[1]
    records = json.loads((root / "museum/data/signal-collection.json").read_text(encoding="utf-8"))
    assert len(records) >= 6
    for record in records:
        hero = {
            "src": record["src"],
            "url": record["page"],
            "credit": record["credit"],
            "origin": "publisher" if record["kind"] == "character" else "template",
            "reviewed_media_sha256": record["sha"],
        }
        item = SimpleNamespace(
            slug=record["slug"],
            kind=record["kind"],
            details={"scout_id": record["external"], "catalog_hero": hero, "allow_remix": False},
        )
        status = model_evidence_status(item, "zh")
        assert status["image_status"] == "已登记一张来源图并记录校验值"
        assert status["turnaround_status"] == "没有已批准的完整正、侧、背三视图（0/3）"
        assert status["rights_status"] == "尚无改编许可记录"
        assert status["can_model"] is False
        with app.test_request_context("/memes/zh/wiki/model-evidence/"):
            app.preprocess_request()
            from flask import render_template
            page = render_template("dimension/evidence.html", item=item, lang="zh")
        assert "3D 建模依据" in page
        assert record["slug"] in page
        assert "没有已批准的完整正、侧、背三视图" in page
        if record["kind"] == "template":
            assert "平面迷因模板" in page
        else:
            assert "角色美术图" in page
    dynamic_template = SimpleNamespace(
        slug="imgflip-131087935",
        kind="template",
        details={
            "scout_id": "131087935",
            "catalog_hero": {
                "src": "https://i.imgflip.com/abc123.jpg",
                "url": "https://imgflip.com/memegenerator/131087935",
                "origin": "template",
            },
        },
    )
    dynamic_status = model_evidence_status(dynamic_template, "zh")
    assert dynamic_status["image_status"] == "已登记一张来源图，但尚未核验校验值"
    assert dynamic_status["can_model"] is False
    assert model_evidence_status(SimpleNamespace(
        slug="unclassified",
        kind="template",
        details={"scout_id": "123", "catalog_hero": {"src": "https://example.test/image.jpg", "url": "https://example.test"}},
    ), "zh") is None
    assert model_evidence_status(SimpleNamespace(
        slug="no-source",
        kind="template",
        details={"scout_id": "123"},
    ), "zh") is None

    with app.app_context():
        entry = Entry(
            slug="imgflip-131087935",
            kind="template",
            status="published",
            names={"en": "Dynamic Imgflip template", "zh": "动态 Imgflip 模板"},
            summaries={"en": "A source image only.", "zh": "仅有一张来源图。"},
            sources=[{"title": "Imgflip", "url": "https://imgflip.com/memegenerator/131087935"}],
            details={
                "scout_id": "131087935",
                "discovery": {
                    "url": "https://imgflip.com/memesearch?q=sample",
                    "title": "Imgflip",
                    "date": "2026-12-13",
                    "views": 12,
                },
                "catalog_hero": {
                    "src": "https://i.imgflip.com/abc123.jpg",
                    "url": "https://imgflip.com/memegenerator/131087935",
                    "credit": "Imgflip",
                    "origin": "template",
                },
                "allow_remix": False,
            },
        )
        db.session.add(entry)
        db.session.commit()
    public_page = app.test_client().get("/memes/zh/wiki/imgflip-131087935/")
    rendered = public_page.get_data(as_text=True)
    assert public_page.status_code == 200
    assert "/memes/static/dimension.css" in rendered
    assert 'data-model-evidence="imgflip-131087935"' in rendered
    assert "平面迷因模板" in rendered


def test_approved_community_views_show_evidence_without_inventing_a_3d_model_or_rights(app):
    """创作者三视图保留社区来源，并分别呈现展示、下载、改编与 AI 权限。"""
    with app.app_context():
        entry = Entry(slug="creator-turnaround", kind="character", status="published",
                      names={"en": "Creator Turnaround"}, summaries={},
                      details={"approved_model": {"state": "approved", "version": "turnaround-1",
                                                   "views": _approved_views("creator-turnaround")}}, sources=[])
        db.session.add(entry)
        db.session.commit()
        assert has_model(entry)
    response = app.test_client().get("/memes/en/wiki/creator-turnaround/model/")
    page = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "Reviewed creator-supplied reference" in page
    assert "Display permission only" in page
    assert "geometry-review" not in page
    assert "/memes/static/exhibits/signal-moth-model-sheet.svg" not in page
    assert 'property="og:image"' not in page
    assert 'name="robots" content="noindex,follow"' in page
    assert "Not granted" in page


@pytest.mark.parametrize("slug,details", [
    ("distracted-boyfriend", {"approved_model": {"state": "approved", "views": []}}),
    ("unapproved-turnaround", {"model_sheet": "/memes/static/exhibits/signal-moth-model-sheet.svg"}),
])
def test_model_page_rejects_real_people_and_unapproved_or_unrelated_sheets(app, slug, details):
    """真人档案与未审核、借用的模型图不能进入展厅。"""
    with app.app_context():
        entry = Entry(slug=slug, kind="character", status="published", names={"en": slug},
                      summaries={}, details=details, sources=[])
        db.session.add(entry)
        db.session.commit()
        assert not has_model(entry)
    assert app.test_client().get(f"/memes/en/wiki/{slug}/model/").status_code == 404
