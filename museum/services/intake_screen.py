"""把本地图片初筛接入社区复审队列，不给模型直接发布权限。"""
from pathlib import Path

from .local_screen import MAX_IMAGE_BYTES, screen_image


def moderate(payload, image_path):
    """逐图初检。纯文字稿继续等待文字审核，其他稿件带视觉判断交给复审员。"""
    if not image_path:
        return {"decision": "unavailable", "reason": "无图稿须由文字审核器核对"}
    paths = image_path if isinstance(image_path, (tuple, list)) else [image_path]
    labels = []
    for name in paths:
        with Path(name).open("rb") as stream:
            image = stream.read(MAX_IMAGE_BYTES + 1)
        if len(image) > MAX_IMAGE_BYTES:
            return {"decision": "uncertain", "reason": "图像超过本地模型的输入限制，需人工核验"}
        result = screen_image(image)
        label = result.get("matched_label") or "unknown"
        labels.append(label)
        if not result.get("approved"):
            return {"decision": "flagged", "reason": f"CLIP 图像初筛待查 ({label})。请核对全部附图和原文。"}
    return {"decision": "flagged", "reason": "CLIP 已初筛图片 (" + ", ".join(labels) +
            ")。请复核文字、署名、授权和真人限制。"}
