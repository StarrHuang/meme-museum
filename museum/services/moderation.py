"""通过 HTTP API 执行可配置的文本与图片初审。"""
from __future__ import annotations

import base64
from pathlib import Path
from urllib.parse import urlsplit

import requests


class HTTPModerationAdapter:
    """将投稿文本和可选图片送至配置的审核服务，异常时抛错供上层隔离。"""
    def __init__(self, endpoint: str, api_key: str, timeout: int = 20):
        parsed = urlsplit(endpoint)
        if parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("Moderation endpoint must use HTTPS")
        if parsed.scheme not in {"https", "http"} or not parsed.netloc:
            raise ValueError("Moderation endpoint must be an absolute HTTP URL")
        self.endpoint = endpoint.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    def moderate(self, *, payload: dict, image_path: str | list[str] | None) -> dict:
        body = {"text": payload, "images": []}
        paths = [image_path] if isinstance(image_path, str) else (image_path or [])
        for raw_path in paths:
            path = Path(raw_path)
            mime = {".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}.get(path.suffix.lower())
            body["images"].append({"filename": path.name, "mime_type": mime,
                                   "content_base64": base64.b64encode(path.read_bytes()).decode("ascii")})
        response = requests.post(
            self.endpoint,
            json=body,
            headers={"Authorization": f"Bearer {self.api_key}"},
            timeout=self.timeout,
        )
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict) or result.get("decision") not in {"low_risk", "flagged", "uncertain", "prohibited"}:
            raise ValueError("Moderation API returned an invalid decision")
        return result
