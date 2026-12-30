#!/usr/bin/env python3
"""为安全的无名虚拟角色图片生成可人工复核的视觉相似候选。"""

from __future__ import annotations

import argparse
import array
import math
import re
import subprocess
import json
import sys
from collections import defaultdict
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from PIL import Image, ImageOps, UnidentifiedImageError


MAX_INPUT_BYTES = 16 * 1024 * 1024
MAX_ROWS = 5000
MAX_FRAMES_PER_ROW = 6
MAX_IMAGE_BYTES = 50 * 1024 * 1024
MAX_IMAGE_PIXELS = 32_000_000
MAX_BUCKET_MEMBERS = 128
MAX_CANDIDATE_PAIRS = 20_000
IMAGE_SIZE = (64, 64)


def read_manifest(path: Path) -> list[dict]:
    """安全读取受限大小的 JSON 清单并验证输入字段。"""
    if path.stat().st_size > MAX_INPUT_BYTES:
        raise ValueError(f"清单超过 {MAX_INPUT_BYTES} 字节上限")
    rows = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rows, list) or len(rows) > MAX_ROWS:
        raise ValueError(f"清单必须是最多 {MAX_ROWS} 行的 JSON 数组")
    seen = set()
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f"第 {index + 1} 行不是对象")
        ident = row.get("id")
        if not isinstance(ident, str) or not ident or len(ident) > 128:
            raise ValueError(f"第 {index + 1} 行 id 必须是 1 到 128 字符的匿名编号")
        if ident in seen:
            raise ValueError(f"id 重复: {ident}")
        seen.add(ident)
        parsed = urlparse(row.get("url", ""))
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError(f"{ident}: url 必须是正规 HTTPS 公开原帖 URL")
        if not isinstance(row.get("frames"), list) or len(row["frames"]) > MAX_FRAMES_PER_ROW:
            raise ValueError(f"{ident}: frames 必须是最多 {MAX_FRAMES_PER_ROW} 项的数组")
        if 'access' in row and row['access'] != 'visual' and row['frames']:
            raise ValueError(f"{ident}: 未开放画面的条目不得附带帧文件")
        for flag in ("safe", "real_person", "promotion", "product"):
            if not isinstance(row.get(flag), bool):
                raise ValueError(f"{ident}: {flag} 必须为 JSON 布尔值")
    return rows


def visual_allowed(row):
    """兼容已审核的旧清单。新清单中仅限链接或未绑定的原帖不得用作视觉对照。"""
    if any(k in row for k in ('access', 'bound', 'identity')):
        if (row.get('access') != 'visual' or row.get('bound') is not True
                or row.get('identity') not in ('open', 'known')):
            return False
    return row['safe'] is True and all(row[k] is False for k in ('real_person', 'promotion', 'product'))


def _post_key(url: str) -> tuple[str, str]:
    """将常见平台同一作品的短链和路由变体归并为同帖键。"""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    path = unquote(parsed.path).rstrip("/")
    parts = [part for part in path.split("/") if part]
    query = parse_qs(parsed.query)
    if host in {"x.com", "twitter.com"}:
        for i, part in enumerate(parts[:-1]):
            if part == "status" and parts[i + 1].isdigit():
                return "x", parts[i + 1]
    if host == "instagram.com":
        for i, part in enumerate(parts[:-1]):
            if part in {"p", "reel", "reels", "tv"}:
                return "instagram", parts[i + 1]
    if host == "tiktok.com":
        for i, part in enumerate(parts[:-1]):
            if part == "video" and parts[i + 1].isdigit():
                return "tiktok", parts[i + 1]
    if host == "youtube.com" or host == "m.youtube.com":
        video_id = query.get("v", [None])[0]
        if video_id:
            return "youtube", video_id
        if len(parts) >= 2 and parts[0] in {"shorts", "live", "embed"}:
            return "youtube", parts[1]
    if host == "youtu.be" and parts:
        return "youtube", parts[0]
    if host == "bsky.app" and len(parts) == 4 and parts[0] == "profile" and parts[2] == "post":
        return "bluesky", parts[1].lower() + "/" + parts[3]
    if host == "reddit.com":
        for i, part in enumerate(parts[:-1]):
            if part == "comments":
                return "reddit", parts[i + 1]
    return host, path


def author_key(row):
    """只从已经采到的原帖提取平台内署名，不依据昵称或同名跨平台拼接。"""
    parsed = urlparse(row['url'])
    host = (parsed.hostname or '').removeprefix('www.')
    route = unquote(parsed.path).rstrip('/')
    if host in ('twitter.com', 'x.com'):
        found = re.fullmatch(r'/([a-zA-Z0-9_]{1,15})/status/\d+(?:/(?:photo|video)/\d+)?', route)
        if found and found[1].lower() != 'i':
            return 'x', found[1].lower()
    if host == 'tiktok.com':
        found = re.fullmatch(r'/@([a-zA-Z0-9_.]{1,32})/(?:video|photo)/\d+', route)
        if found:
            return 'tiktok', found[1].lower()
    if host == 'bsky.app':
        found = re.fullmatch(r'/profile/(did:plc:[a-z2-7]{24})/post/[a-z2-7]{13}', route)
        if found:
            return 'bluesky', found[1]
    if host in ('youtube.com', 'youtu.be') and _post_key(row['url'])[0] == 'youtube':
        if re.fullmatch(r'UC[A-Za-z0-9_-]{22}', row.get('channel_id') or ''):
            return 'youtube', row['channel_id']
    return None


def author_pairs(rows, seeds, limit=20):
    """在锁定的自然发现原帖之后补齐作者对照。只生成待查边，不增榜单样本、不指定角色。"""
    if (not isinstance(seeds, list) or not seeds or len(seeds) > 500
            or not all(isinstance(s, str) for s in seeds) or len(set(seeds)) != len(seeds)
            or not 1 <= limit <= 20):
        raise ValueError("作者核对入口需提供不重复的原帖编号")
    by_id = {r['id']: r for r in rows}
    if any(key not in by_id for key in seeds):
        raise ValueError("发现清单中找不到起始帖")
    eligible = {r['id']: r for r in rows if visual_allowed(r) and r['frames']}
    authors = defaultdict(list)
    for key, row in eligible.items():
        owner = author_key(row)
        if owner:
            authors[owner].append(key)
    result = set()
    for key in seeds:
        if key not in eligible:
            continue
        row = eligible[key]
        visited = {_post_key(row['url'])}
        for other in authors.get(author_key(row), []):
            target = _post_key(eligible[other]['url'])
            if target in visited:
                continue
            visited.add(target)
            result.add(tuple(sorted((key, other))))
            if len(result) > 500:
                raise ValueError("作者对照超过 500 对，请拆分种子清单")
            if len(visited) > limit:
                break
    return sorted(result)


def _load_thumb(image_path: Path) -> Image.Image:
    """验证图像文件并只解码缩小后的 RGB 缩略图。"""
    if image_path.stat().st_size > MAX_IMAGE_BYTES:
        raise ValueError("图像文件过大")
    with Image.open(image_path) as source:
        if source.width * source.height > MAX_IMAGE_PIXELS:
            raise ValueError("图像像素数过大")
        source.seek(0)
        source.thumbnail(IMAGE_SIZE, Image.Resampling.LANCZOS)
        thumb = ImageOps.exif_transpose(source).convert("RGB")
        canvas = Image.new("RGB", IMAGE_SIZE, (128, 128, 128))
        canvas.paste(thumb, ((64 - thumb.width) // 2, (64 - thumb.height) // 2))
        return canvas


def _feature(image: Image.Image, mirrored: bool = False, frame_index: int = 0) -> dict:
    """提取低分辨率亮度边缘、主体遮罩与分区配色特征。"""
    if mirrored:
        image = ImageOps.mirror(image)
    small = image.resize((32, 32), Image.Resampling.BILINEAR)
    gray = small.convert("L")
    values = list(gray.tobytes())
    dhash = 0
    for y in range(8):
        for x in range(8):
            left = gray.getpixel((x * 4, y * 4))
            right = gray.getpixel((x * 4 + 1, y * 4))
            dhash = (dhash << 1) | int(left > right)
    border = [gray.getpixel((x, y)) for x, y in [(x, 0) for x in range(32)] + [(x, 31) for x in range(32)] + [(0, y) for y in range(1, 31)] + [(31, y) for y in range(1, 31)]]
    bg = sum(border) / len(border)
    mask = [abs(v - bg) >= 24 for v in values]
    # 4x4 主体占比描述外形；淡化背景边框与小噪点影响。
    shape = []
    for gy in range(4):
        for gx in range(4):
            block = [mask[y * 32 + x] for y in range(gy * 8, (gy + 1) * 8) for x in range(gx * 8, (gx + 1) * 8)]
            shape.append(sum(block) / len(block))
    rgb = [small.getpixel((x, y)) for y in range(32) for x in range(32)]
    colors = []
    for gy in range(3):
        for gx in range(3):
            block = [rgb[y * 32 + x] for y in range(gy * 10, min(32, (gy + 1) * 10 + (2 if gy == 2 else 0))) for x in range(gx * 10, min(32, (gx + 1) * 10 + (2 if gx == 2 else 0)))]
            avg = tuple(sum(pixel[i] for pixel in block) // len(block) for i in range(3))
            colors.append(tuple(component // 48 for component in avg))
    # 方向不敏感的粗色彩签名，用于姿势变化时的候选召回。
    palette = tuple(sorted(set(colors)))
    occupied = sum(mask) / len(mask)
    informative = 0.035 <= occupied <= 0.92 and (max(values) - min(values) >= 32)
    result = {"hash": dhash, "shape": shape, "colors": colors, "palette": palette, "informative": informative, "frame": frame_index}
    if not mirrored:
        result["pixels"] = small.tobytes()
    return result


def _hamming(a: int, b: int) -> float:
    """返回两份 64 位差分哈希的相似比例。"""
    return 1.0 - (a ^ b).bit_count() / 64


def _similarity(a: dict, b: dict) -> dict:
    """计算哈希、主体占比和局部配色的可解释组合分数。"""
    hash_score = _hamming(a["hash"], b["hash"])
    shape_error = sum(abs(x - y) for x, y in zip(a["shape"], b["shape"])) / len(a["shape"])
    shape_score = max(0.0, 1.0 - shape_error)
    color_score = sum(1.0 - min(1.0, sum(abs(x - y) for x, y in zip(ca, cb)) / 9) for ca, cb in zip(a["colors"], b["colors"])) / 9
    score = 0.35 * hash_score + 0.35 * shape_score + 0.30 * color_score
    if "vector" in a:
        # 主体特征比大块底色更有区分度。分数只用于排队，不代表同一角色的概率。
        cosine = sum(x * y for x, y in zip(a["vector"], b["vector"]))
        return {"score": round(0.8 * cosine + 0.2 * score, 4), "vision": round(cosine, 4),
                "hash": round(hash_score, 4), "shape": round(shape_score, 4), "color": round(color_score, 4)}
    return {"score": round(score, 4), "hash": round(hash_score, 4), "shape": round(shape_score, 4), "color": round(color_score, 4)}


def _frame_keys(feature: dict) -> list[tuple]:
    """生成有限个局部召回桶键，不为全部样本建立全连接矩阵。"""
    value = feature["hash"]
    keys = [("h", i, (value >> (i * 16)) & 0xFFFF) for i in range(4)]
    keys.extend(("c", color) for color in feature["palette"])
    if "vector" in feature:
        vector = feature["vector"]
        keys.extend(("v", i, vector[i] > 0) for i in sorted(range(len(vector)), key=lambda i: -abs(vector[i]))[:8])
    return keys


def _duplicate_match(a: dict, b: dict, threshold: float = 0.975) -> tuple[bool, float, bool]:
    """检测同帧原样、镜像或极近重复，返回匹配分和镜像标记。"""
    pixels_a, pixels_b = a.get("pixels"), b.get("pixels")
    if pixels_a is None or pixels_b is None:
        return False, 0.0, False
    direct_error = sum(abs(x - y) for x, y in zip(pixels_a, pixels_b)) / (len(pixels_a) * 255)
    flipped = b"".join(pixels_b[y * 96 + x * 3:y * 96 + x * 3 + 3] for y in range(32) for x in range(31, -1, -1))
    mirror_error = sum(abs(x - y) for x, y in zip(pixels_a, flipped)) / (len(pixels_a) * 255)
    # 小主体占画面很少，整图平均误差可能只反映大面积相同背景。
    if direct_error <= 1 - threshold and sum(abs(x-y) > 40 for x,y in zip(pixels_a,pixels_b)) <= 30:
        return True, round(1 - direct_error, 4), False
    if mirror_error <= 1 - threshold and sum(abs(x-y) > 40 for x,y in zip(pixels_a,flipped)) <= 30:
        return True, round(1 - mirror_error, 4), True
    return False, round(max(1 - direct_error, 1 - mirror_error), 4), False


def _vector(process, path):
    """每次向本机进程传一个已检查的文件路径，读取固定长度的归一化特征。"""
    name = str(path)
    if "\n" in name or "\r" in name or len(name.encode()) > 8000:
        raise ValueError("无法编码路径")
    process.stdin.write((name + "\n").encode())
    process.stdin.flush()
    buf = array.array("f", process.stdout.read(768 * 4))
    norm = math.sqrt(sum(x*x for x in buf))
    if len(buf) != 768 or not 0.9 < norm < 1.1:
        raise ValueError("本机特征无效")
    return array.array("f", (x/norm for x in buf))


def cluster_rows(rows: list[dict], base_dir: Path, threshold: float = 0.78, top_pairs: int = 500,
                 vision_bin: Path | None = None, *, compare=()) -> dict:
    """便携模式只用 Pillow，审核机可主动启用逐图处理的本地 Vision。"""
    if vision_bin is None:
        return _cluster(rows, base_dir, threshold, top_pairs, None, compare)
    with subprocess.Popen([str(vision_bin.resolve())], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
        try:
            result = _cluster(rows, base_dir, threshold, top_pairs, child, compare)
        finally:
            child.stdin.close()
        if child.wait() != 0:
            raise ValueError("本机特征进程异常退出")
        return result


def _cluster(rows, base_dir, threshold, top_pairs, vision, compare=()):
    """筛选后流式提取特征，将重复画面、候选边和完全链接的簇分开输出。"""
    accepted = [r for r in rows if visual_allowed(r)]
    rejected = len(rows) - len(accepted)
    features = {}
    post_keys = {}
    for row in accepted:
        ident = row["id"]
        post_keys[ident] = _post_key(row["url"])
        feats = []
        for frame_index, rel in enumerate(row["frames"]):
            candidate = (base_dir / rel).resolve()
            if not candidate.is_relative_to(base_dir.resolve()):
                raise ValueError(f"{ident}: 图片路径越出清单目录")
            try:
                thumb = _load_thumb(candidate)
            except (OSError, ValueError, UnidentifiedImageError) as exc:
                raise ValueError(f"{ident}: 无法读取图片 {rel}: {exc}") from exc
            variants = [_feature(thumb, frame_index=frame_index), _feature(thumb, mirrored=True, frame_index=frame_index)]
            if vision is not None and any(hi - lo >= 32 for lo, hi in thumb.getextrema()):
                vector = _vector(vision, candidate)
                for feature in variants:
                    feature["vector"] = vector
                feats.extend(variants)
            else:
                feats.extend(feature for feature in variants if feature["informative"] and vision is None)
        features[ident] = feats
    buckets = defaultdict(list)
    for ident, feats in features.items():
        for fidx, feat in enumerate(feats):
            for key in _frame_keys(feat):
                bucket = buckets[key]
                if len(bucket) < MAX_BUCKET_MEMBERS:
                    bucket.append((ident, fidx))
    candidate_pairs = set()
    for bucket in buckets.values():
        if len(bucket) > 1:
            for i, (left, _) in enumerate(bucket):
                for right, _ in bucket[i + 1:]:
                    if left != right:
                        pair = tuple(sorted((left, right)))
                        if pair not in candidate_pairs and len(candidate_pairs) >= MAX_CANDIDATE_PAIRS:
                            raise ValueError(f"候选对超过 {MAX_CANDIDATE_PAIRS} 上限；请拆分清单重跑，未生成不完整结果")
                        candidate_pairs.add(pair)
    # 相同创作者的不同作品可能换装或同框。仅另列点对点核对项，绝不降低自动聚类阈值。
    requested = set()
    for pair in compare:
        if (not isinstance(pair, (tuple, list)) or len(pair) != 2
                or any(not isinstance(item, str) or item not in features for item in pair)
                or post_keys[pair[0]] == post_keys[pair[1]]):
            raise ValueError("核对项必须来自不同的合格原帖")
        requested.add(tuple(sorted(pair)))
        if len(requested) > 500:
            raise ValueError("请分批核对，每批最多 500 对")
    reviewed = []
    scored = []
    duplicate_pairs = []
    for left, right in sorted(candidate_pairs | requested):
        duplicate_frames = set()
        duplicate_best = None
        for fa in features[left]:
            if "pixels" not in fa:
                continue
            for fb in features[right]:
                if "pixels" not in fb:
                    continue
                matched, similarity, mirrored = _duplicate_match(fa, fb)
                if matched:
                    duplicate_frames.add((fa["frame"], fb["frame"]))
                    if duplicate_best is None or similarity > duplicate_best["score"]:
                        duplicate_best = {"score": similarity, "frame_a": fa["frame"], "frame_b": fb["frame"], "mirrored": mirrored}
        same_post = post_keys[left] == post_keys[right]
        if duplicate_best is not None:
            duplicate_pairs.append({"a": left, "b": right, **duplicate_best, "same_post": same_post})
        if same_post:
            continue
        best = None
        for fa in features[left]:
            for fb in features[right]:
                if (fa["frame"], fb["frame"]) in duplicate_frames:
                    continue
                result = _similarity(fa, fb)
                if best is None or result["score"] > best["score"]:
                    best = dict(result,frame_a=fa["frame"],frame_b=fb["frame"])
        if best and (left, right) in requested:
            reviewed.append({"a": left, "b": right, **best})
        if best and (left, right) in candidate_pairs and best["score"] >= threshold:
            scored.append({"a": left, "b": right, **best})
    scored.sort(key=lambda item: (-item["score"], item["a"], item["b"]))
    clusters = _groups(scored)
    duplicate_pairs.sort(key=lambda item: (-item["score"], item["a"], item["b"]))
    extra = {"source_pairs": reviewed, "source_pair_count": len(requested)} if requested else {}
    return {**extra, "clusters": clusters, "pairs": scored[:top_pairs], "duplicate_pairs": duplicate_pairs[:top_pairs], "stats": {
        "input_rows": len(rows), "eligible_rows": len(accepted), "screened_out_rows": rejected,
        "rows_with_frames": sum(bool(features[i]) for i in features), "frame_variants": sum(map(len, features.values())),
        "candidate_pairs": len(candidate_pairs), "qualified_pairs": len(scored),
        "duplicate_pair_count": len(duplicate_pairs), "duplicate_pair_output_truncated": len(duplicate_pairs) > top_pairs,
        "threshold": threshold, "duplicate_threshold": 0.975,
        "vision": vision is not None,
        "candidate_generation": "64-bit dHash shards and coarse palette buckets; bucket cap 128; no all-pairs matrix",
        "cluster_rule": "complete-link threshold; human review required; no automatic profiles or ratings"
    }}


def _groups(scored):
    """完全链接分组，不能由同一个中间角色推断两端相同。"""
    # 完全链接式加入：新成员必须与簇内每个人都有高分边，抑制传递性误合并。
    clusters = []
    by_pair = {(p["a"], p["b"]): p["score"] for p in scored}
    for pair in scored:
        a, b = pair["a"], pair["b"]
        ca = next((c for c in clusters if a in c), None)
        cb = next((c for c in clusters if b in c), None)
        if ca is None and cb is None:
            clusters.append([a, b])
        elif ca is not None and cb is None:
            if all(tuple(sorted((b, member))) in by_pair for member in ca):
                ca.append(b)
        elif cb is not None and ca is None:
            if all(tuple(sorted((a, member))) in by_pair for member in cb):
                cb.append(a)
        elif ca is not cb and all(tuple(sorted((x, y))) in by_pair for x in ca for y in cb):
            ca.extend(cb)
            clusters.remove(cb)
    clusters = [{"members": sorted(c)} for c in clusters if len(c) > 1]
    clusters.sort(key=lambda c: c["members"])
    return clusters


def reviewed_groups(pairs, decisions):
    """只接受当前批次可复现的精确帧对。需要模型和复核者一致，禁止传递式升级。"""
    if not isinstance(decisions, list) or len(decisions) > len(pairs):
        raise ValueError("复核清单长度错误")
    keys = ("a", "b", "frame_a", "frame_b")
    indexed = {tuple(p[k] for k in keys): p for p in pairs}
    accepted = []
    for row in decisions:
        if not isinstance(row, dict):
            raise ValueError("复核行无效")
        key = tuple(row.get(k) for k in keys)
        if (not all(isinstance(v, str) for v in key[:2]) or not all(type(v) is int for v in key[2:])
                or key not in indexed or row.get("decision") not in ("SAME", "DIFF", "MEME", "UNKNOWN")):
            raise ValueError("重复或不存在的帧对，或结论无效")
        item = indexed.pop(key)
        if row["decision"] == "SAME" and row.get("reviewed_same") is True:
            accepted.append(item)
    return _groups(sorted(accepted, key=lambda p: (-p["score"], p["a"], p["b"])))


def source_groups(report, votes):
    """核对同一作品系列中的不同帖子。每条边需图像比对和角色出处双重支持。"""
    if not isinstance(votes, list) or any(not isinstance(v, dict) for v in votes):
        raise ValueError("跨帖核对结论必须是对象数组")
    verified = []
    for vote in votes:
        if vote.get("decision") == "SAME" and vote.get("reviewed_same") is True:
            if (vote.get("source_checked") is not True or vote.get("independent_art") is not True
                    or vote.get("model_checked") is not True):
                raise ValueError("跨帖核对缺少出处、独立图或图像复核")
        verified.append(vote)
    return reviewed_groups(report.get("source_pairs", []), verified)


def main(argv: list[str] | None = None) -> int:
    """运行独立 CLI 并把候选 JSON 写入指定文件。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="JSON 清单")
    parser.add_argument("--output", type=Path, required=True, help="输出 JSON")
    parser.add_argument("--threshold", type=float, default=0.78, help="候选最低分 (默认 0.78)")
    parser.add_argument("--top-pairs", type=int, default=500, help="输出最高分对数 (默认 500)")
    parser.add_argument("--decisions", type=Path, help="可选，输入复核员已确认的匿名对，单独生成确认簇")
    parser.add_argument("--vision-bin", type=Path, help="本机可信的 visual_features 可执行文件，由操作员指定")
    parser.add_argument("--compare", type=Path, help="跨帖角色局部核对清单，最多 500 对匿名编号")
    parser.add_argument("--source-decisions", type=Path, help="角色局部核对结果，不能混入整帧聚类")
    parser.add_argument("--seeds", type=Path, help="已锁定的自然发现原帖编号，从合格帧中生成同作者待查边")
    args = parser.parse_args(argv)
    if not 0 <= args.threshold <= 1 or not 1 <= args.top_pairs <= 100_000:
        parser.error("threshold 须在 0 到 1，top-pairs 须在 1 到 100000")
    try:
        compare = []
        if args.compare:
            if args.compare.stat().st_size > MAX_INPUT_BYTES:
                raise ValueError("跨帖核对清单过大")
            compare = json.loads(args.compare.read_text(encoding="utf-8"))
            if not isinstance(compare, list) or len(compare) > 500:
                raise ValueError("跨帖核对清单必须是最多 500 对的数组")
        rows = read_manifest(args.input)
        if args.seeds:
            if args.seeds.stat().st_size > MAX_INPUT_BYTES:
                raise ValueError("原始编号文件过大")
            compare.extend(author_pairs(rows, json.loads(args.seeds.read_text(encoding='utf-8'))))
        result = cluster_rows(rows, args.input.resolve().parent, args.threshold,
                              args.top_pairs, args.vision_bin, compare=compare)
        if args.source_decisions:
            if not compare or args.source_decisions.stat().st_size > MAX_INPUT_BYTES:
                raise ValueError("需提供对应的跨帖清单及大小受限的核对结果")
            votes = json.loads(args.source_decisions.read_text(encoding="utf-8"))
            result["source_clusters"] = source_groups(result, votes)
        if args.decisions:
            if args.decisions.stat().st_size > MAX_INPUT_BYTES:
                raise ValueError("复核文件过大")
            decisions = json.loads(args.decisions.read_text(encoding="utf-8"))
            result["reviewed_clusters"] = reviewed_groups(result["pairs"], decisions)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
