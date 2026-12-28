import json
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import visual_clusters


def _row(ident, path, url=None, **flags):
    """创建测试用匿名清单行。"""
    return {
        "id": ident,
        "url": url or f"https://example.org/post/{ident}",
        "frames": [path],
        "safe": flags.get("safe", True),
        "real_person": flags.get("real_person", False),
        "promotion": flags.get("promotion", False),
        "product": flags.get("product", False),
    }


def _draw_character(path, color=(220, 30, 50), mirror=False, pose="standing"):
    """绘制可调整配色和镜像的虚构几何角色。"""
    image = Image.new("RGB", (96, 96), (245, 245, 240))
    draw = ImageDraw.Draw(image)
    draw.ellipse((28, 15, 68, 55), fill=color)
    draw.rectangle((35, 48, 61, 83), fill=(35, 70, 180))
    if pose == "waving":
        draw.polygon(((56, 52), (72, 39), (78, 21), (83, 24), (79, 45), (63, 62)), fill=(35, 70, 180))
    draw.ellipse((38, 26, 43, 31), fill=(0, 0, 0))
    draw.ellipse((53, 26, 58, 31), fill=(0, 0, 0))
    draw.ellipse((29, 34, 35, 39), fill=(255, 220, 50))
    draw.rectangle((24, 46, 34, 69), fill=(30, 200, 110))
    if mirror:
        image = image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    image.save(path)


def test_similar_geometric_role_is_candidate_and_blank_is_ignored(tmp_path):
    """确认跨帖近似角色召回且纯色空白不参与聚类。"""
    _draw_character(tmp_path / "one.png")
    _draw_character(tmp_path / "two.png", (190, 45, 65), mirror=True, pose="waving")
    Image.new("RGB", (64, 64), (248, 248, 248)).save(tmp_path / "blank.png")
    rows = [_row("anon-1", "one.png"), _row("anon-2", "two.png"), _row("anon-3", "blank.png")]

    result = visual_clusters.cluster_rows(rows, tmp_path)

    assert result["stats"]["eligible_rows"] == 3
    assert any({"anon-1", "anon-2"} <= set(cluster["members"]) for cluster in result["clusters"])
    assert not result["duplicate_pairs"]
    assert not any(pair["a"] == "anon-3" or pair["b"] == "anon-3" for pair in result["pairs"])


def test_safety_filter_and_same_post_are_not_cross_post_candidates(tmp_path):
    """安全标记先筛选，且同一原帖的近重复不冒充跨帖匹配。"""
    _draw_character(tmp_path / "one.png")
    _draw_character(tmp_path / "two.png")
    rows = [
        _row("anon-1", "one.png", url="https://example.org/post/shared?frame=1"),
        _row("anon-2", "two.png", url="https://example.org/post/shared?frame=2"),
        _row("anon-3", "one.png", real_person=True),
    ]

    result = visual_clusters.cluster_rows(rows, tmp_path)

    assert result["stats"]["screened_out_rows"] == 1
    assert result["stats"]["qualified_pairs"] == 0
    assert result["stats"]["duplicate_pair_count"] == 1
    assert result["duplicate_pairs"][0]["same_post"] is True


def test_same_frame_and_mirror_are_separate_duplicate_pairs(tmp_path):
    """逐像素相同与镜像素材只进入 duplicate_pairs。"""
    _draw_character(tmp_path / "original.png")
    _draw_character(tmp_path / "mirror.png", mirror=True)
    rows = [_row("anon-a", "original.png"), _row("anon-b", "mirror.png")]

    result = visual_clusters.cluster_rows(rows, tmp_path)

    assert result["pairs"] == []
    assert result["clusters"] == []
    assert len(result["duplicate_pairs"]) == 1
    assert result["duplicate_pairs"][0]["mirrored"] is True


def test_same_platform_short_link_variants_are_same_post(tmp_path):
    """X/Twitter 状态短链路由、用户名和查询参数变体归并为同帖。"""
    assert visual_clusters._post_key("https://x.com/user/status/123456?ref=home") == visual_clusters._post_key(
        "https://twitter.com/i/status/123456?utm_source=x"
    )
    assert visual_clusters._post_key("https://youtu.be/abc123") == visual_clusters._post_key(
        "https://www.youtube.com/watch?v=abc123"
    )


def test_cli_writes_json_and_rejects_path_escape(tmp_path):
    """验证独立 CLI 写出 JSON，并拒绝清单目录外图片路径。"""
    _draw_character(tmp_path / "role.png")
    manifest = tmp_path / "input.json"
    output = tmp_path / "result.json"
    manifest.write_text(json.dumps([_row("anon-a", "role.png")]), encoding="utf-8")
    completed = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "visual_clusters.py"), str(manifest), "--output", str(output)],
        capture_output=True, text=True,
    )
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert set(payload) == {"clusters", "pairs", "duplicate_pairs", "stats"}
    assert payload["stats"]["threshold"] == 0.78

    manifest.write_text(json.dumps([_row("anon-a", "../outside.png")]), encoding="utf-8")
    completed = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "visual_clusters.py"), str(manifest), "--output", str(output)],
        capture_output=True, text=True,
    )
    assert completed.returncode == 2
    assert "越出清单目录" in completed.stderr


def test_duplicate_ids_are_rejected(tmp_path):
    """重复匿名编号会在处理图像前报错。"""
    rows = [_row("same", "missing.png"), _row("same", "missing.png")]
    manifest = tmp_path / "duplicates.json"
    manifest.write_text(json.dumps(rows), encoding="utf-8")
    try:
        visual_clusters.read_manifest(manifest)
    except ValueError as exc:
        assert "id 重复" in str(exc)
    else:
        raise AssertionError("重复 id 应该被拒绝")


def test_reviewed_clusters_require_direct_edges_and_same_decisions():
    """复核不能串联异角，梗相同和单方确认均不足以合并。"""
    pairs = [dict(a=a, b=b, frame_a=0, frame_b=0, score=score)
             for a,b,score in [('a','b',0.94), ('b','c',0.91), ('a','c',0.8)]]
    decisions = [dict(p,decision="SAME",reviewed_same=True) for p in pairs]
    assert visual_clusters.reviewed_groups(pairs, decisions) == [{"members": ["a","b","c"]}]
    decisions[2]["decision"] = "MEME"
    assert visual_clusters.reviewed_groups(pairs, decisions) == [{"members": ["a","b"]}]
    decisions[0]["reviewed_same"] = False
    assert visual_clusters.reviewed_groups(pairs, decisions) == [{"members": ["b","c"]}]


def test_different_small_foregrounds_are_not_reposts():
    """大面积相同白底不能吞掉不同的小主体。"""
    white = bytes([255]*3072)
    left = {"pixels": bytes(42)+white[42:]}
    assert not visual_clusters._duplicate_match(left, {"pixels": white})[0]


def test_corrupt_native_vector_is_rejected():
    """本地视觉进程输出错误时中止，不能静默降级。"""
    import io
    from types import SimpleNamespace
    import pytest
    child = SimpleNamespace(stdin=io.BytesIO(),stdout=io.BytesIO(bytes(3072)))
    with pytest.raises(ValueError):
        visual_clusters._vector(child, Path("frame.png"))
