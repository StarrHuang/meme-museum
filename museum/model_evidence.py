"""按角色和版本核对三视图证据。只验证展示资料，不推断建模、改编或 AI 权限。"""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
from urllib.parse import urlsplit

from PIL import Image, ImageChops, ImageOps, ImageStat

from .collections import records
from .frog import gallery

ANGLES = ("front", "side", "back")
DISPLAY_RIGHTS = ("CC0-1.0", "CC-BY-4.0", "CC-BY-SA-4.0", "licensed-display")
STATIC = Path(__file__).with_name("static")
FIELDS = ("slug", "version", "kind", "subject", "angle", "path", "source", "credit",
          "rights", "permission_url", "sha256")


def _references(slug):
    """复用馆藏的原始出处，把已核实的画面顺序和缺口交给复审员。"""
    if slug == "capylulu":
        item = next((row for row in records().get(slug, {}).get("sections", [])
                     if row["url"].endswith("039912c6c00b370bed0d6ca0d0daef17.pdf#page=2")), None)
        if not item:
            return []
        return [dict(source=item["url"], credit="铁罐（北京）文化传媒有限公司",
                     note="甘作登字-2025-F-00030850。第 2 页正面网格，第 3 页斜侧网格，"
                          "第 4–6 页为渲染图。缺标准侧面和背面，未见转载授权，仅作核对。")]
    if slug == "milky-frog":
        item = gallery()["turnaround"]
        return [dict(source=item["source_url"], credit=item["credit"],
                     note="成熟体态原图从左至右为侧、正、背。图下前两项英文误标。"
                          "仅按署名转载原图展示，不推定改编、建模或 AI 使用权。")]
    return []


def _known(value):
    """拒绝空值、占位符和过长字段。"""
    return (isinstance(value, str) and 0 < len(value) <= 256 and
            value.strip().casefold() not in {"", "unknown", "none", "null", "n/a", "未知", "待定", "无", "?"})


def _link(value):
    """仅允许可回查的网页链接，不联网获取手填地址。"""
    if not isinstance(value, str) or len(value) > 2048 or re.search(r"[\s\\\x00-\x1f]", value):
        return False
    try:
        url = urlsplit(value)
        return (url.scheme == "https" and bool(url.hostname) and "." in url.hostname
                and url.username is None and url.port in (443, None))
    except ValueError:
        return False


def _preview(root, row):
    """在限定目录内核对原件哈希，生成仅在内存用于查重的缩略图。"""
    path = row.get("path")
    if not isinstance(path, str) or len(path) > 512 or not re.fullmatch(
            r"(?:/memes/static/)?[\w.-]+(?:/[\w.-]+)*\.(?:png|jpe?g|webp)", path, re.I):
        raise ValueError("图像路径无效")
    relative = Path(path.removeprefix("/memes/static/"))
    if ".." in relative.parts:
        raise ValueError("图像路径越界")
    target = (root / relative).resolve()
    if not target.is_relative_to(root) or not target.is_file() or target.stat().st_size > 12 * 1024 * 1024:
        raise ValueError("图像不可用或超过 12 MiB")
    raw = target.read_bytes()
    if sha256(raw).hexdigest() != row.get("sha256"):
        raise ValueError("原件 SHA-256 不符")
    with Image.open(BytesIO(raw), formats=["PNG", "JPEG", "WEBP"]) as im:
        if im.width * im.height > 16_000_000 or getattr(im, "is_animated", False):
            raise ValueError("图像须为 1600 万像素以内的静态图")
        # 比较时统一尺寸，避免不同留白和奇数像素居中产生的镜像偏移。原图始终按原比例展示。
        pixels = ImageOps.exif_transpose(im).convert("RGBA").resize((96, 96), Image.Resampling.LANCZOS)
        if not pixels.getbbox():
            raise ValueError("原件为空白透明图")
        preview = Image.new("RGB", (96, 96), "white")
        preview.paste(pixels, (0, 0), pixels)
        return preview


def _similar(image, other):
    """拦截缩放、重编码和水平翻转后仍近乎相同的图，角度和身份由人工核实。"""
    for sample in (image, ImageOps.mirror(image)):
        difference = ImageChops.difference(sample, other)
        if max(ImageStat.Stat(difference).mean) < 4:
            return True
    return False


def _check_view(slug, version, row):
    """验证每个角度独立的角色、版本、原作身份和展示依据。"""
    if row.get("slug") != slug or row.get("version") != version:
        raise ValueError("角色或版本不一致")
    if (row.get("subject") != "character" or row.get("kind") not in ("creator", "official")
            or row.get("depicts_real_people") or row.get("fan_art")):
        raise ValueError("仅接受原创作者或官方的虚拟角色设定图")
    if not _known(row.get("credit")) or not _link(row.get("source")):
        raise ValueError("来源或署名无效")
    if row.get("rights") not in DISPLAY_RIGHTS or not _link(row.get("permission_url")):
        raise ValueError("展示许可或许可凭据无效")


def model_checklist(slug, packet=None, *, static_root=None, approved=False):
    """生成只读审核清单。approved 仅由审核端传入，包内自报状态始终无效。"""
    root = Path(static_root or STATIC).resolve()
    report = dict(slug=slug, state="missing", version=None, views=[], sheet=None, missing=list(ANGLES),
                  references=_references(slug), issues=[])
    if packet is None and slug == "milky-frog":
        # 经馆方核定的单张原图保留原顺序，避免将同一文件当作三张独立角度。
        item = gallery()["turnaround"]
        sheet = dict(path=item["src"], sha256=item["sha256"], source=item["source_url"],
                     credit=item["credit"], rights=item["license"], permission_url=item["permission_url"],
                     order=["side", "front", "back"])
        try:
            _preview(root, sheet)
        except (ValueError, OSError, RuntimeError, Image.DecompressionBombError):
            report.update(state="rejected", issues=["馆藏三视图已缺失或变更，须重新核定"])
        else:
            report.update(state="approved", version="mature", sheet=sheet, missing=[])
        return report
    if packet is None:
        return report
    if (not isinstance(packet, dict) or packet.get("slug") != slug or not _known(packet.get("version"))
            or slug in ("distracted-boyfriend", "distracted-girlfriend") or packet.get("depicts_real_people")
            or packet.get("fan_art") or packet.get("subject", "character") != "character"
            or not isinstance(packet.get("views"), list) or len(packet["views"]) > len(ANGLES)):
        report.update(state="rejected", issues=["请提交同一虚拟角色、同一版本的原作三视图证据"])
        return report
    report["version"] = packet["version"]
    images = {}
    for row in packet["views"]:
        angle = row.get("angle") if isinstance(row, dict) else None
        if angle not in ANGLES or angle in images:
            report["issues"].append("角度未知或重复")
            continue
        try:
            _check_view(slug, packet["version"], row)
            image = _preview(root, row)
            for other, preview in images.items():
                if _similar(image, preview):
                    raise ValueError(f"与 {other} 重复或近似，请逐张核对")
        except ValueError as exc:
            report["issues"].append(f"{angle} · {exc}")
        except (OSError, RuntimeError, Image.DecompressionBombError):
            report["issues"].append(f"{angle} · 无法读取原件")
        else:
            images[angle] = image
            view = {key: row[key] for key in FIELDS}
            view["path"] = "/memes/static/" + row["path"].removeprefix("/memes/static/")
            report["views"].append(view)
            report["missing"].remove(angle)
    report["views"].sort(key=lambda row: ANGLES.index(row["angle"]))
    if report["issues"]:
        report["state"] = "rejected"
    elif report["missing"]:
        report["state"] = "incomplete"
    else:
        report["state"] = "approved" if approved is True else "needs_review"
    return report
