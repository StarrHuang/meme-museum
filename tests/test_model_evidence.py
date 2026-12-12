"""核对每周建档的证据边界、原件一致性和人工放行条件。"""
from hashlib import sha256

from PIL import Image, ImageDraw, ImageOps
import pytest

from museum.model_evidence import ANGLES, model_checklist


@pytest.fixture
def packet(tmp_path):
    """准备三个可辨认的独立图案，混用馆藏路径和相对路径。"""
    rows = []
    for index, angle in enumerate(ANGLES):
        image = Image.new("RGB", (128, 160), "white")
        draw = ImageDraw.Draw(image)
        draw.ellipse((8, 14, 65 + 24 * index, 138), fill=("red", "green", "blue")[index])
        path = tmp_path / (angle + (".jpg" if index == 2 else ".png"))
        image.save(path)
        rows.append(dict(slug="kite", version="2025-v1", subject="character", kind="official", angle=angle,
                         path=("/memes/static/" if index else "") + path.name, sha256=sha256(path.read_bytes()).hexdigest(),
                         source="https://example.org/kite", credit="Kite Studio", rights="licensed-display",
                         permission_url="https://example.org/kite/terms"))
    return dict(slug="kite", version="2025-v1", views=rows, approved=True, state="approved")


def test_only_moderator_can_approve_matching_images(tmp_path, packet):
    """清单可重验，包内自报许可和审批字段不能改变状态。"""
    packet["views"].reverse()
    packet["views"][0]["allow_ai"] = True
    report = model_checklist("kite", packet, static_root=tmp_path)
    assert report["state"] == "needs_review" and not report["missing"]
    assert [row["angle"] for row in report["views"]] == list(ANGLES)
    assert report["views"][0]["path"] == "/memes/static/front.png"
    assert all("allow_ai" not in row for row in report["views"])
    assert model_checklist("kite", report, static_root=tmp_path, approved=True)["state"] == "approved"
    (tmp_path / "front.png").write_bytes(b"changed")
    changed = model_checklist("kite", report, static_root=tmp_path, approved=True)
    assert changed["state"] == "rejected" and changed["missing"] == ["front"]
    assert "SHA-256" in changed["issues"][0]


@pytest.mark.parametrize("bad", [
    {"version": "2026"}, {"slug": "other"}, {"source": "unknown"}, {"credit": "未知"},
    {"kind": "fan-art"}, {"subject": "portrait"}, {"depicts_real_people": True},
    {"angle": "oblique"}, {"angle": "back"}, {"rights": "unknown"}, {"permission_url": ""},
    {"path": "../front.png"}, {"path": "/memes/static/../front.png"}, {"source": "javascript:alert(1)"},
])
def test_mixed_or_unknown_material_rejected(tmp_path, packet, bad):
    """即使手动放行也不允许混用、换角、真人或无授权图片。"""
    packet["views"][0].update(bad)
    result = model_checklist("kite", packet, static_root=tmp_path, approved=True)
    assert result["state"] == "rejected" and result["issues"]


@pytest.mark.parametrize("rewrite", ["copy", "resize", "mirror"])
def test_duplicate_angles_rejected(tmp_path, packet, rewrite):
    """同一张图即使翻转、缩放重压后更新文件摘要也不能充当另一角度。"""
    front, side, _ = packet["views"]
    if rewrite == "copy":
        side.update(path=front["path"], sha256=front["sha256"])
    else:
        with Image.open(tmp_path / front["path"]) as im:
            transformed = ImageOps.mirror(im) if rewrite == "mirror" else im.resize((64, 80))
            target = tmp_path / "side.jpg"
            transformed.save(target, quality=85)
        side.update(path=target.name, sha256=sha256(target.read_bytes()).hexdigest())
    result = model_checklist("kite", packet, static_root=tmp_path, approved=True)
    assert result["state"] == "rejected" and result["missing"] == ["side"]
    assert "重复或近似" in result["issues"][0]


def test_incomplete_and_person_packets_never_publish(tmp_path, packet):
    """只有一张时明确缺口，含真人模板即使申报为虚拟角色也拦截。"""
    packet["views"] = packet["views"][:1]
    report = model_checklist("kite", packet, static_root=tmp_path, approved=True)
    assert report["state"] == "incomplete" and report["missing"] == ["side", "back"]
    packet["slug"] = packet["views"][0]["slug"] = "distracted-boyfriend"
    assert model_checklist(packet["slug"], packet, static_root=tmp_path)["state"] == "rejected"
    assert model_checklist("kite")["state"] == "missing"
    assert model_checklist("kite", {"slug": "kite", "version": "1", "views": [1]})["state"] == "rejected"


def test_existing_model_sources_and_real_angle_order(tmp_path):
    """原板不得被拆成三份冒充独立视图，登记线索不得冒充可转载素材。"""
    frog = model_checklist("milky-frog")
    assert frog["state"] == "approved" and frog["views"] == [] and frog["missing"] == []
    assert frog["sheet"]["order"] == ["side", "front", "back"]
    assert frog["sheet"]["path"] == "/memes/static/frog/turnaround.webp"
    assert frog["sheet"]["source"].endswith("#look")
    assert model_checklist("milky-frog", static_root=tmp_path)["state"] == "rejected"
    lulu = model_checklist("capylulu")
    assert lulu["state"] == "missing" and not lulu["sheet"] and lulu["missing"] == list(ANGLES)
    assert lulu["references"][0]["source"].endswith(".pdf#page=2")
    assert "斜侧" in lulu["references"][0]["note"]
