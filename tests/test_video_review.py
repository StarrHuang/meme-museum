"""视频审核裁剪 CLI 的本地输入校验回归测试。"""
import hashlib
import json

import pytest
from PIL import Image

from tools.video_review import build


URL = "https://www.tiktok.com/embed/v2/1234567890123456789"
FRAME = "1234567890123456789-0.png"


def make_case(tmp_path):
    """构造完全本地的播放器清单、原帧和审核 picks。"""
    folder = tmp_path / "frames"
    folder.mkdir()
    image_path = folder / FRAME
    Image.new("RGB", (12, 10), (22, 80, 140)).save(image_path)
    digest = hashlib.sha256(image_path.read_bytes()).hexdigest()
    (folder / "1234567890123456789.json").write_text(json.dumps({
        "video": URL, "status": "sampled", "frames": [
            {"file": FRAME, "time": 2.5, "sha256": digest}
        ]
    }))
    picks = tmp_path / "picks.json"
    picks.write_text(json.dumps([{
        "file": FRAME, "crop": [1, 2, 8, 9],
        "public_nonhuman": True, "no_handles": True
    }]))
    return folder, picks, image_path


def test_build_writes_clean_slice_and_private_source_manifest(tmp_path):
    """裁剪只含明确选择，manifest 保留准确视频、时间和原帧哈希。"""
    folder, picks, _ = make_case(tmp_path)
    output = tmp_path / "review"
    assert build(folder, picks, output) == 1
    with Image.open(output / "01.png") as image:
        assert image.size == (7, 7)
        assert image.info == {}
    manifest = json.loads((output / "manifest.json").read_text())
    with (output / "01.png").open("rb") as tile:
        slice_digest = hashlib.sha256(tile.read()).hexdigest()
    assert manifest == [{"slice": "01.png", "video": URL, "time": 2.5,
                         "sha256": hashlib.sha256((folder / FRAME).read_bytes()).hexdigest(),
                         "slice_sha256": slice_digest}]
    assert (output.stat().st_mode & 0o777) == 0o700
    assert (output / "manifest.json").stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("change", ["flag", "crop", "duplicate", "missing"])
def test_rejects_unreviewed_or_invalid_pick(tmp_path, change):
    """拒绝未审核标记、越界裁剪、重复原帧和清单外文件。"""
    folder, picks, _ = make_case(tmp_path)
    rows = json.loads(picks.read_text())
    if change == "flag":
        rows[0]["no_handles"] = False
    elif change == "crop":
        rows[0]["crop"] = [0, 0, 13, 10]
    elif change == "duplicate":
        rows.append(dict(rows[0]))
    else:
        rows[0]["file"] = "other.png"
    picks.write_text(json.dumps(rows))
    with pytest.raises(ValueError):
        build(folder, picks, tmp_path / "review")


def test_rejects_changed_source_hash_and_existing_output(tmp_path):
    """原帧哈希变更或目标已存在时拒绝继续且不覆盖。"""
    folder, picks, image_path = make_case(tmp_path)
    image_path.write_bytes(image_path.read_bytes() + b"altered")
    with pytest.raises(ValueError, match="哈希"):
        build(folder, picks, tmp_path / "review")
    output = tmp_path / "exists"
    output.mkdir()
    marker = output / "keep.txt"
    marker.write_text("keep")
    with pytest.raises(ValueError, match="已存在"):
        build(folder, picks, output)
    assert marker.read_text() == "keep"
