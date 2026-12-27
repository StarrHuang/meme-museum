"""按审核者明确选择的公开非真人帧生成脱敏裁剪图和私有来源映射。"""
import argparse
import hashlib
import io
import json
import os
import re
import stat
from pathlib import Path

from PIL import Image

PLAYER = re.compile(r"https://www\.tiktok\.com/embed/v2/([0-9]{15,24})")
FRAME_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.png")


def fail(message):
    """以可读原因拒绝不满足审核约束的输入。"""
    raise ValueError(message)


def public_frames(folder):
    """从抽帧器清单构建公开播放器帧索引，并核对原帧哈希。"""
    indexed = {}
    for sidecar in sorted(folder.glob("*.json")):
        if sidecar.is_symlink() or sidecar.resolve().parent != folder.resolve():
            fail(f"抽帧清单路径越界: {sidecar.name}")
        try:
            data = json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            fail(f"无法读取抽帧清单 {sidecar.name}: {exc}")
        if data.get("status") != "sampled":
            continue
        video = data.get("video", "")
        match = PLAYER.fullmatch(video) if isinstance(video, str) else None
        if not match or sidecar.stem != match.group(1):
            fail(f"抽帧清单不是匹配的公开播放器记录: {sidecar.name}")
        frames = data.get("frames")
        if not isinstance(frames, list):
            fail(f"抽帧清单 frames 格式错误: {sidecar.name}")
        for frame in frames:
            name = frame.get("file") if isinstance(frame, dict) else None
            digest = frame.get("sha256") if isinstance(frame, dict) else None
            stamp = frame.get("time") if isinstance(frame, dict) else None
            if (not isinstance(name, str) or not FRAME_NAME.fullmatch(name)
                    or not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest)
                    or isinstance(stamp, bool) or not isinstance(stamp, (int, float))):
                fail(f"抽帧清单帧记录格式错误: {sidecar.name}")
            path = folder / name
            if path.is_symlink() or not path.is_file() or path.resolve().parent != folder.resolve():
                fail(f"原帧不存在或路径越界: {name}")
            raw = path.read_bytes()
            actual = hashlib.sha256(raw).hexdigest()
            if actual != digest:
                fail(f"原帧哈希与清单不符: {name}")
            if name in indexed:
                fail(f"原帧在多个公开播放器记录中重复: {name}")
            indexed[name] = {"video": video, "time": stamp, "sha256": actual, "raw": raw}
    return indexed


def prepare(folder, picks_path):
    """核验 picks 的来源、审核标记和裁剪边界，返回待写入切片。"""
    try:
        picks = json.loads(picks_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        fail(f"无法读取 picks.json: {exc}")
    if not isinstance(picks, list) or not 1 <= len(picks) <= 6:
        fail("picks.json 必须是 1 至 6 条记录的数组")
    indexed = public_frames(folder)
    used = set()
    prepared = []
    for item in picks:
        if not isinstance(item, dict):
            fail("每条 pick 必须是对象")
        name = item.get("file")
        if not isinstance(name, str) or Path(name).name != name or name not in indexed:
            fail(f"pick 未引用公开播放器清单中的原帧: {name}")
        if name in used:
            fail(f"同一原帧不可重复使用: {name}")
        used.add(name)
        if item.get("public_nonhuman") is not True or item.get("no_handles") is not True:
            fail(f"原帧缺少审核者明确的非真人/无账号标记: {name}")
        crop = item.get("crop")
        if (not isinstance(crop, list) or len(crop) != 4
                or any(type(x) is not int for x in crop)):
            fail(f"裁剪框必须是四个整数: {name}")
        left, top, right, bottom = crop
        try:
            with Image.open(io.BytesIO(indexed[name]["raw"])) as image:
                width, height = image.size
                if not (0 <= left < right <= width and 0 <= top < bottom <= height):
                    fail(f"裁剪框超出原帧边界: {name} ({width}x{height})")
                tile = image.convert("RGB").crop((left, top, right, bottom))
                out = io.BytesIO()
                tile.save(out, format="PNG", optimize=True)
        except (OSError, ValueError) as exc:
            fail(f"原帧无法读取或裁剪: {name}: {exc}")
        prepared.append((out.getvalue(), {key: indexed[name][key] for key in ("video", "time", "sha256")}))
    return prepared


def build(folder, picks_path, output):
    """安全写入无元数据切片和权限受限的私有来源映射。"""
    folder = folder.resolve(strict=True)
    picks_path = picks_path.resolve(strict=True)
    output = output.absolute()
    if output.exists() or output.is_symlink():
        fail(f"输出路径已存在，拒绝覆盖: {output}")
    prepared = prepare(folder, picks_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.mkdir(mode=0o700)
    manifest = []
    for index, (raw, source) in enumerate(prepared, start=1):
        name = f"{index:02d}.png"
        (output / name).write_bytes(raw)
        manifest.append({"slice": name, **source, "slice_sha256": hashlib.sha256(raw).hexdigest()})
    manifest_path = output / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(manifest_path, stat.S_IRUSR | stat.S_IWUSR)
    return len(manifest)


def main():
    """解析 folder、picks.json、output 三个位置参数并运行本地审核导出。"""
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="video_frames.py 抽帧目录")
    parser.add_argument("picks", type=Path, help="审核者本机明确筛选的 picks.json")
    parser.add_argument("output", type=Path, help="必须尚不存在的输出目录")
    args = parser.parse_args()
    try:
        count = build(args.folder, args.picks, args.output)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(f"已写入 {count} 张切片和私有 manifest；不得上传 manifest.json。")


if __name__ == "__main__":
    main()
