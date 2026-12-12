"""按固定正、侧、背投影复核原创角色 GLB 的轮廓和登记关键点。"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

from PIL import Image, ImageChops, ImageDraw, ImageFilter


ROOT = Path(__file__).resolve().parent.parent
SHEET = ROOT / "museum/static/exhibits/signal-moth-model-sheet.svg"
CURRENT = ROOT / "museum/static/models/signal-moth-studio.glb"
REPORT = ROOT / "museum/static/models/signal-moth-geometry.json"
COMPARISON = ROOT / "museum/static/models/signal-moth-geometry.png"
VIEW_CROPS = {
    "front": (20, 185, 536, 580),
    "side": (595, 185, 940, 580),
    "back": (960, 185, 1480, 580),
}
VIEW_REGISTRATION = {"height_px": 320, "canvas_width_px": 500, "top_px": 20}
COMPONENT = {5126: ("f", 4), 5123: ("H", 2), 5121: ("B", 1)}
WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
LANDMARKS = {
    "front": {
        "antenna_left_tip": {"reference": (-158, -288), "mesh": "Left signal tip", "kind": "center"},
        "antenna_right_tip": {"reference": (158, -288), "mesh": "Right signal tip", "kind": "center"},
        "wing_left_tip": {"reference": (-330, -86), "mesh": "Left wing", "kind": "outer_x", "side": -1},
        "wing_right_tip": {"reference": (330, -86), "mesh": "Right wing", "kind": "outer_x", "side": 1},
        "eye_left": {"reference": (-24, -97), "mesh": "Left eye", "kind": "center"},
        "eye_right": {"reference": (24, -97), "mesh": "Right eye", "kind": "center"},
        "beacon": {"reference": (0, 0), "mesh": "Beacon", "kind": "center"},
    },
    "side": {
        "antenna_left_tip": {"reference": (-134, -273), "mesh": "Left signal tip", "kind": "center"},
        "antenna_right_tip": {"reference": (150, -283), "mesh": "Right signal tip", "kind": "center"},
        "wing_rear_tip": {"reference": (-211, -119), "mesh": "Left wing", "kind": "rear_tip"},
        "eye": {"reference": (91, -92), "mesh": "Right eye", "kind": "center"},
        "beacon": {"reference": (49, 5), "mesh": "Beacon", "kind": "center"},
    },
    "back": {
        "antenna_left_tip": {"reference": (-158, -288), "mesh": "Right signal tip", "kind": "center"},
        "antenna_right_tip": {"reference": (158, -288), "mesh": "Left signal tip", "kind": "center"},
        "wing_left_tip": {"reference": (-330, -86), "mesh": "Right wing", "kind": "outer_x", "side": -1},
        "wing_right_tip": {"reference": (330, -86), "mesh": "Left wing", "kind": "outer_x", "side": 1},
        "back_signal": {"reference": (0, 54), "mesh": "Back signal", "kind": "center"},
    },
}


def read_glb(path: Path) -> tuple[dict, bytes]:
    """读取 GLB 容器并返回 JSON 文档和二进制数据。"""
    data = path.read_bytes()
    magic, version, total = struct.unpack_from("<4sII", data)
    if magic != b"glTF" or version != 2 or total != len(data):
        raise ValueError(f"无效 GLB 文件：{path}")
    json_length, json_type = struct.unpack_from("<I4s", data, 12)
    if json_type != b"JSON":
        raise ValueError("GLB 首个区块不是 JSON")
    document = json.loads(data[20:20 + json_length].decode("utf-8"))
    bin_header = 20 + json_length
    bin_length, bin_type = struct.unpack_from("<I4s", data, bin_header)
    if bin_type != b"BIN\0" or bin_header + 8 + bin_length != len(data):
        raise ValueError("GLB 二进制区块长度不一致")
    return document, data[bin_header + 8:bin_header + 8 + bin_length]


def accessor_rows(document: dict, binary: bytes, index: int) -> list[tuple[float, ...]]:
    """按 GLB 访问器与字节步长解码顶点属性。"""
    accessor = document["accessors"][index]
    view = document["bufferViews"][accessor["bufferView"]]
    fmt, size = COMPONENT[accessor["componentType"]]
    width = WIDTH[accessor["type"]]
    stride = view.get("byteStride", size * width)
    start = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
    return [struct.unpack_from("<" + fmt * width, binary, start + row * stride)
            for row in range(accessor["count"])]


def mesh_parts(path: Path) -> dict[str, dict]:
    """解码各角色网格的静止姿态顶点和三角面索引。"""
    document, binary = read_glb(path)
    parts = {}
    for mesh in document["meshes"]:
        primitive = mesh["primitives"][0]
        positions = accessor_rows(document, binary, primitive["attributes"]["POSITION"])
        indices = [int(row[0]) for row in accessor_rows(document, binary, primitive["indices"])]
        parts[mesh["name"]] = {"positions": positions, "indices": indices,
                               "material": document["materials"][primitive["material"]].get("name", "")}
    return parts


def project(point: tuple[float, ...], view: str) -> tuple[float, float]:
    """将模型点投影到与设定稿一致的正面、侧面或背面正交相机。"""
    x, y, z = point[:3]
    horizontal = {"front": x, "side": z, "back": -x}[view]
    return horizontal, y


def model_mask(parts: dict[str, dict], view: str) -> tuple[Image.Image, tuple[float, float, float, float]]:
    """以全部静止姿态三角面生成指定视角的二值轮廓掩模。"""
    projected = [project(point, view) for part in parts.values() for point in part["positions"]]
    xmin, xmax = min(p[0] for p in projected), max(p[0] for p in projected)
    ymin, ymax = min(p[1] for p in projected), max(p[1] for p in projected)
    if ymax <= ymin or xmax <= xmin:
        raise ValueError(f"{view} 投影缺少有效面积")
    scale = VIEW_REGISTRATION["height_px"] / (ymax - ymin)
    image = Image.new("L", (VIEW_REGISTRATION["canvas_width_px"], VIEW_REGISTRATION["height_px"] + 40), 0)
    draw = ImageDraw.Draw(image)
    xcenter = (xmin + xmax) / 2
    top = VIEW_REGISTRATION["top_px"]
    for part in parts.values():
        points = part["positions"]
        indices = part["indices"]
        for offset in range(0, len(indices), 3):
            polygon = []
            for vertex_index in indices[offset:offset + 3]:
                x, y = project(points[vertex_index], view)
                polygon.append((round((x - xcenter) * scale + image.width / 2),
                                round(top + (ymax - y) * scale)))
            if len(polygon) == 3:
                draw.polygon(polygon, fill=255)
    bbox = (xmin, ymin, xmax, ymax)
    return image, bbox


def render_sheet(path: Path) -> Image.Image:
    """使用 macOS 静态 SVG 栅格器按原始尺寸渲染馆方设定稿。"""
    with tempfile.TemporaryDirectory(prefix="signal-moth-geometry-") as temporary:
        output = Path(temporary) / "sheet.png"
        subprocess.run(["sips", "-s", "format", "png", str(path), "--out", str(output)],
                       check=True, capture_output=True, text=True)
        return Image.open(output).convert("RGB")


def reference_mask(sheet: Image.Image, view: str) -> Image.Image:
    """从官方设定稿固定面板裁出角色颜色与轮廓，不包含地面阴影和标签。"""
    crop = sheet.crop(VIEW_CROPS[view])
    pixels = crop.load()
    mask = Image.new("L", crop.size, 0)
    target = mask.load()
    for y in range(crop.height):
        for x in range(crop.width):
            red, green, blue = pixels[x, y]
            # 低饱和背景及阴影不纳入；7 px 膨胀补回深色外描边。
            if max(red, green, blue) - min(red, green, blue) > 41:
                target[x, y] = 255
    mask = mask.filter(ImageFilter.MaxFilter(13))
    return mask


def registered(mask: Image.Image) -> tuple[Image.Image, tuple[int, int, int, int]]:
    """只按轮廓高度等比缩放并居中，不做扭曲、旋转或人工平移。"""
    bbox = mask.getbbox()
    if not bbox:
        raise ValueError("掩模没有有效轮廓")
    crop = mask.crop(bbox)
    target_height = VIEW_REGISTRATION["height_px"]
    width = round(crop.width * target_height / crop.height)
    resized = crop.resize((width, target_height), Image.Resampling.NEAREST)
    canvas = Image.new("L", (VIEW_REGISTRATION["canvas_width_px"], target_height + 40), 0)
    canvas.paste(resized, ((canvas.width - width) // 2, VIEW_REGISTRATION["top_px"]))
    return canvas, bbox


def iou(first: Image.Image, second: Image.Image) -> float:
    """计算固定登记后两张二值轮廓图的交并比。"""
    first_values, second_values = first.tobytes(), second.tobytes()
    intersection_pixels = sum(1 for left, right in zip(first_values, second_values) if left and right)
    union_pixels = sum(1 for left, right in zip(first_values, second_values) if left or right)
    return intersection_pixels / union_pixels if union_pixels else 0.0


def normalized_landmark(x: float, y: float, bbox: tuple[float, float, float, float]) -> tuple[float, float]:
    """将屏幕坐标转换为以轮廓高度为单位的中心化坐标。"""
    xmin, ymin, xmax, ymax = bbox
    height = ymax - ymin
    return ((x - (xmin + xmax) / 2) / height, (ymax - y) / height)


def part_point(parts: dict[str, dict], landmark: dict, view: str) -> tuple[float, float]:
    """依据固定网格部件规则提取一处模型关键点。"""
    mesh = landmark["mesh"]
    if mesh not in parts and mesh == "Back signal":
        mesh = "Beacon"
    points = parts[mesh]["positions"]
    projected = [project(point, view) for point in points]
    kind = landmark["kind"]
    if kind == "center":
        return (sum(point[0] for point in projected) / len(projected),
                sum(point[1] for point in projected) / len(projected))
    if kind == "outer_x":
        side = landmark["side"]
        candidates = [point for point in projected if point[0] * side > 0]
        return max(candidates, key=lambda point: point[0] * side)
    if kind == "rear_tip":
        candidates = [point for point in projected if point[0] < 0]
        return min(candidates, key=lambda point: point[0])
    raise ValueError(f"未知关键点规则：{kind}")


def target_landmark(point: tuple[float, float], view: str) -> tuple[float, float]:
    """按设定稿每个面板的固定缩放和平移还原人工登记坐标。"""
    center_x, center_y = {"front": (278, 420), "side": (770, 420), "back": (1222, 420)}[view]
    return center_x + point[0] * 0.76, center_y + point[1] * 0.76


def collect_metrics(path: Path, sheet_image: Image.Image) -> tuple[dict, dict]:
    """计算每个正交视角的 IoU、关键点误差和轮廓宽高比。"""
    parts = mesh_parts(path)
    results, pairs = {}, {}
    for view in ("front", "side", "back"):
        rendered, model_bounds = model_mask(parts, view)
        target = reference_mask(sheet_image, view)
        registered_model, _ = registered(rendered)
        registered_target, _ = registered(target)
        landmarks = {}
        for name, definition in LANDMARKS[view].items():
            model_xy = part_point(parts, definition, view)
            target_xy = target_landmark(definition["reference"], view)
            model_normalized = normalized_landmark(*model_xy, model_bounds)
            target_bbox = reference_mask(sheet_image, view).getbbox()
            target_height = target_bbox[3] - target_bbox[1]
            target_crop = VIEW_CROPS[view]
            target_center_x = target_crop[0] + (target_bbox[0] + target_bbox[2]) / 2
            target_top_y = target_crop[1] + target_bbox[1]
            target_normalized = ((target_xy[0] - target_center_x) / target_height,
                                 (target_xy[1] - target_top_y) / target_height)
            deviation = math.dist(model_normalized, target_normalized) * 100
            landmarks[name] = {"deviation_pct_height": round(deviation, 2),
                               "reference_xy_svg": list(definition["reference"]),
                               "model_normalized_xy": [round(v, 5) for v in model_normalized],
                               "reference_normalized_xy": [round(v, 5) for v in target_normalized]}
        avg_deviation = sum(row["deviation_pct_height"] for row in landmarks.values()) / len(landmarks)
        bbox = registered_target.getbbox()
        width_ratio = (bbox[2] - bbox[0]) / (bbox[3] - bbox[1]) if bbox else 0
        results[view] = {
            "silhouette_iou_pct": round(iou(registered_target, registered_model) * 100, 2),
            "mean_landmark_deviation_pct_height": round(avg_deviation, 2),
            "reference_width_to_height": round(width_ratio, 4),
            "landmarks": landmarks,
        }
        pairs[view] = (registered_target, registered_model)
    return results, pairs


def comparison_image(pairs_by_model: dict[str, dict[str, tuple[Image.Image, Image.Image]]]) -> Image.Image:
    """排版官方輪廓、改進前後模型與重疊結果以便審查。"""
    columns, rows = 3, len(pairs_by_model) + 1
    cell_w, cell_h = 300, 200
    image = Image.new("RGB", (columns * cell_w + 180, rows * cell_h + 70), "#f2f0e8")
    draw = ImageDraw.Draw(image)
    draw.text((22, 16), "SIGNAL MOTH · FIXED ORTHOGRAPHIC SILHOUETTE REVIEW", fill="#182334")
    views = ("front", "side", "back")
    for column, view in enumerate(views):
        draw.text((190 + column * cell_w, 50), view.upper(), fill="#42516a")
    row_data = [("Official reference", None)] + [(name, pairs) for name, pairs in pairs_by_model.items()]
    for row_index, (name, pairs) in enumerate(row_data):
        y0 = 72 + row_index * cell_h
        draw.text((16, y0 + 76), name, fill="#182334")
        for column, view in enumerate(views):
            x0 = 180 + column * cell_w
            if pairs is None:
                target = next(iter(pairs_by_model.values()))[view][0]
                panel = Image.new("RGB", target.size, "#172334")
                panel.paste("#87e7c8", mask=target)
            else:
                target, model = pairs[view]
                panel = Image.new("RGB", target.size, "#172334")
                both = ImageChops.logical_and(target.convert("1"), model.convert("1"))
                panel.paste("#ffe38a", mask=both)
                panel.paste("#55cbb3", mask=ImageChops.logical_xor(target.convert("1"), model.convert("1")))
            panel = panel.resize((cell_w - 8, 192), Image.Resampling.NEAREST)
            image.paste(panel, (x0, y0))
    return image


def sha256(path: Path) -> str:
    """计算输入文件的 SHA-256 以绑定每次几何复核结果。"""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def audit(current: Path, baseline: Path | None, evidence_dir: Path | None) -> dict:
    """运行三视角定量复核并导出页面数据和可审查图像。"""
    sheet_image = render_sheet(SHEET)
    final_metrics, final_pairs = collect_metrics(current, sheet_image)
    comparisons = {"current": final_pairs}
    report = {
        "title": "馆内几何对照指标",
        "status": "interpretive_reconstruction",
        "official_accuracy_claim": False,
        "registration": {
            "camera": "orthographic; front=(x,y), side=(z,y), back=(-x,y)",
            "scale": "uniform; align silhouette top and bottom to 320 px; center horizontal bounds",
            "reference_crop_px": {key: list(value) for key, value in VIEW_CROPS.items()},
            "model_pose": "bind/rest pose; GLB mesh positions before animation",
            "mask": "reference RGB channel range > 41, then 13 px max filter; model triangle union",
            "landmark_unit": "% of silhouette height; unweighted mean of named points",
        },
        "source": {"path": "/memes/static/exhibits/signal-moth-model-sheet.svg", "sha256": sha256(SHEET)},
        "model": {"path": "/memes/static/models/signal-moth-studio.glb", "sha256": sha256(current)},
        "views": final_metrics,
    }
    if baseline:
        baseline_metrics, baseline_pairs = collect_metrics(baseline, sheet_image)
        comparisons = {"baseline": baseline_pairs, "current": final_pairs}
        report["baseline"] = {"sha256": sha256(baseline), "views": baseline_metrics}
        report["change"] = {
            view: {
                "iou_delta_pp": round(final_metrics[view]["silhouette_iou_pct"] - baseline_metrics[view]["silhouette_iou_pct"], 2),
                "landmark_deviation_delta_pp": round(final_metrics[view]["mean_landmark_deviation_pct_height"] - baseline_metrics[view]["mean_landmark_deviation_pct_height"], 2),
            } for view in final_metrics
        }
    image = comparison_image(comparisons)
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    image.save(COMPARISON)
    if evidence_dir:
        evidence_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(current, evidence_dir / "signal-moth-current.glb")
        if baseline:
            baseline_target = evidence_dir / "signal-moth-baseline.glb"
            if baseline.resolve() != baseline_target.resolve():
                shutil.copy2(baseline, baseline_target)
        shutil.copy2(COMPARISON, evidence_dir / "geometry-comparison.png")
        (evidence_dir / "geometry-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (evidence_dir / "README.md").write_text(
            "# Signal Moth 几何复核证据\n\n"
            "固定相机、等高比例登记后的正面/侧面/背面投影指标。IoU 与关键点误差是馆内复核量，不是官方准确率，也未由官方签发。\n\n"
            "复跑：`python3 frontend-model/geometry_accuracy.py --baseline <baseline.glb> --evidence-dir <output-dir>`。\n\n"
            "原设定稿的各视角先按固定面板裁切；角色像素通过 RGB 通道范围阈值分割并以 13 px 最大值滤镜补入外描边。GLB 按静止姿态三角面投影。两者均等比缩放至 320 px 高、横向框居中，不做平移微调、旋转、非等比缩放或逐视角拟合。关键点按模型部件规则与设定稿手工登记坐标比较，误差单位为轮廓高度百分比。\n",
            encoding="utf-8")
    return report


def main() -> None:
    """解析离线复核参数并写出报告与对比图。"""
    parser = argparse.ArgumentParser(description="复核原创 Signal Moth GLB 正侧背轮廓")
    parser.add_argument("--current", type=Path, default=CURRENT)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--evidence-dir", type=Path)
    args = parser.parse_args()
    report = audit(args.current, args.baseline, args.evidence_dir)
    for view, metrics in report["views"].items():
        print(f"{view}: IoU {metrics['silhouette_iou_pct']:.2f}% · landmark deviation {metrics['mean_landmark_deviation_pct_height']:.2f}% H")


if __name__ == "__main__":
    main()
