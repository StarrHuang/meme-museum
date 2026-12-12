#!/usr/bin/env python3
"""下载并逐文件校验固定版本的本地 CLIP ONNX 模型。"""

from __future__ import annotations

import argparse
from hashlib import sha256
import os
from pathlib import Path
import sys
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from museum.services.local_screen import MODEL_FILES, MODEL_REPOSITORY, MODEL_REVISION


def digest_file(path: Path) -> str:
    """流式计算 SHA-256，避免将大权重读入内存。"""
    digest = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_file(relative_path: str, expected_hash: str, model_dir: Path) -> None:
    """下载一个模型文件，只有 SHA-256 匹配后才原子发布到缓存目录。"""
    destination = model_dir / relative_path
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_file() and digest_file(destination) == expected_hash:
        print(f"verified {relative_path}")
        return
    url = f"https://huggingface.co/{MODEL_REPOSITORY}/resolve/{MODEL_REVISION}/{relative_path}"
    temporary = destination.with_name(destination.name + ".download")
    request = Request(url, headers={"User-Agent": "MemeMuseumLocalScreen/1.0"})
    digest = sha256()
    try:
        with urlopen(request, timeout=90) as response, temporary.open("wb") as output:
            while chunk := response.read(1024 * 1024):
                digest.update(chunk)
                output.write(chunk)
            output.flush()
            os.fsync(output.fileno())
    except Exception as exc:
        raise RuntimeError(f"Download failed for {relative_path}: {exc}") from exc
    actual_hash = digest.hexdigest()
    if actual_hash != expected_hash:
        raise RuntimeError(f"SHA-256 mismatch for {relative_path}: expected {expected_hash}, got {actual_hash}; kept {temporary}")
    os.replace(temporary, destination)
    print(f"downloaded and verified {relative_path}")


def main() -> int:
    """下载固定 commit 的模型到独立缓存目录。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", type=Path,
                        default=Path.home() / ".cache" / "museum-ai-screen" / "clip-vit-base-patch32",
                        help="model cache directory outside the Git checkout")
    args = parser.parse_args()
    args.model_dir.mkdir(parents=True, exist_ok=True)
    for relative_path, expected_hash in MODEL_FILES.items():
        download_file(relative_path, expected_hash, args.model_dir)
    print(f"ready: {args.model_dir} ({MODEL_REVISION})")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
