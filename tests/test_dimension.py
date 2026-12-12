"""覆盖模型展厅的公开范围、署名、权限和资产路由。"""

import pytest

from museum import create_app
from museum.dimension import has_model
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
