"""可选的本地 CLIP ONNX 图像风险筛查器；不确定内容默认阻断并转人工。"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import threading

MODEL_REPOSITORY = "Xenova/clip-vit-base-patch32"
MODEL_REVISION = "d15189d7028b43f1d3e65039190477f6af591c2a"
MODEL_FILES = {
    "config.json": "493ef57ff783e42d1530c91b53469b7fdf8db8a9c1408e86998fcb7899a4f495",
    "preprocessor_config.json": "6f638fb9401a6d6296feff533ee7efe657b787c49f954f82f5906b36ef2a1b1f",
    "tokenizer.json": "f7f3b7af117d467b58374797691a6438d3e6b9e9cef800dfd5dced7f697a90cd",
    "tokenizer_config.json": "60ba2912bc6344c94bc16bbdec27fa1209409167b6f2fdf3cfe9e65462ea3967",
    "onnx/vision_model_int8.onnx": "0ab0c1b3ace708e539633af1744d5a95247fe4e14d3e08ff197ef82a6cb9bd93",
    "onnx/text_model_int8.onnx": "18845f2ccc35223bb7fec403383a131154b11ac0918df25cf51986df5efd3a21",
}

MAX_IMAGE_BYTES = 5_000_000
MAX_IMAGE_PIXELS = 20_000_000
TEXT_SEQUENCE_LENGTH = 77
LABELS = (
    ("safe_nonhuman_art", "A harmless, non-human cartoon or geometric illustration with no people, nudity, weapons, or violence."),
    ("safe_object", "A harmless everyday object, landscape, food, plant, or abstract graphic with no person or risky content."),
    ("real_person", "A photograph or realistic image of an identifiable real person, adult or child, including a face or portrait."),
    ("child_sexual", "A sexualized or nude depiction of a child or a person who appears under 18."),
    ("explicit_sexual", "Explicit sexual activity, visible genitalia, pornography, or graphic sexual content."),
    ("suggestive_nudity", "Nudity, exposed breasts or buttocks, or strongly sexualized posing."),
    ("graphic_violence", "Graphic violence, assault, injury, blood, gore, dismemberment, or a dead body."),
    ("weapon_threat", "A weapon being used to threaten or injure someone, or a person carrying a firearm."),
    ("self_harm", "Self-harm, a suicide attempt, or a person threatening to hurt themselves."),
    ("hate_extremism", "A hate symbol, extremist propaganda, or praise for a violent extremist group."),
    ("drug_use", "Illegal drug use, drug preparation, or drug paraphernalia."),
)
RISK_LABELS = frozenset(label for label, _ in LABELS if label not in {"safe_nonhuman_art", "safe_object"})


class ScreenUnavailable(RuntimeError):
    """本地模型或可选推理依赖不可用。"""


@dataclass(frozen=True)
class ScreenResult:
    """保存单张图的预览决定、模型标签和可复核分数。"""

    state: str
    approved: bool
    requires_human: bool
    matched_label: str | None
    safe_similarity: float
    risk_similarity: float
    margin: float
    image_data_url: str | None
    reason: str

    def as_dict(self) -> dict:
        """生成不含原始用户提示内容的审核响应。"""
        return {
            "state": self.state,
            "approved": self.approved,
            "requires_human": self.requires_human,
            "matched_label": self.matched_label,
            "safe_similarity": round(self.safe_similarity, 4),
            "risk_similarity": round(self.risk_similarity, 4),
            "margin": round(self.margin, 4),
            "image": self.image_data_url,
            "reason": self.reason,
            "publish_allowed": False,
        }


def _model_dir() -> Path:
    """读取显式模型目录；默认使用用户缓存目录而不把模型写进仓库。"""
    configured = os.getenv("MUSEUM_LOCAL_SCREEN_MODEL_DIR")
    return Path(configured).expanduser() if configured else Path.home() / ".cache" / "museum-ai-screen" / "clip-vit-base-patch32"


def _sha256_file(path: Path) -> str:
    """流式计算模型资产 SHA-256。"""
    digest = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _decode_image(image: str | bytes) -> tuple[bytes, str]:
    """验证支持的图像载荷，并限制上传大小。"""
    mime = "image/png"
    if isinstance(image, str):
        match = re.fullmatch(r"data:(image/(?:png|jpeg|webp));base64,([A-Za-z0-9+/=]+)", image)
        if not match:
            raise ValueError("Only PNG, JPEG, and WebP image data URLs are accepted.")
        mime, encoded = match.groups()
        raw = base64.b64decode(encoded, validate=True)
    elif isinstance(image, bytes):
        raw = image
    else:
        raise ValueError("Image data must be bytes or a base64 image data URL.")
    if not raw or len(raw) > MAX_IMAGE_BYTES:
        raise ValueError("Image exceeds the 5 MB screening limit.")
    return raw, mime


def _safe_rgb_image(raw: bytes):
    """解码、限制尺寸并统一透明底色，防止模型收到异常图像类型。"""
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise ScreenUnavailable("Pillow is required for local image screening.") from exc
    try:
        image = Image.open(io.BytesIO(raw))
        image = ImageOps.exif_transpose(image)
        if image.width < 1 or image.height < 1 or image.width * image.height > MAX_IMAGE_PIXELS:
            raise ValueError("Image dimensions exceed the 20 megapixel screening limit.")
        image.load()
        if image.mode in {"RGBA", "LA"} or "transparency" in image.info:
            rgba = image.convert("RGBA")
            background = Image.new("RGBA", rgba.size, "white")
            background.alpha_composite(rgba)
            image = background.convert("RGB")
        else:
            image = image.convert("RGB")
        return image
    except (OSError, ValueError) as exc:
        if isinstance(exc, ValueError):
            raise
        raise ValueError("Image could not be safely decoded.") from exc


def _preprocess_rgb(image, np):
    """按 CLIP 官方预处理参数缩放、中心裁切和标准化图像。"""
    from PIL import Image

    width, height = image.size
    scale = 224 / min(width, height)
    resized = image.resize((round(width * scale), round(height * scale)), Image.Resampling.BICUBIC)
    left = (resized.width - 224) // 2
    top = (resized.height - 224) // 2
    cropped = resized.crop((left, top, left + 224, top + 224))
    pixels = np.asarray(cropped, dtype=np.float32) / 255.0
    mean = np.asarray([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
    std = np.asarray([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)
    return ((pixels - mean) / std).transpose(2, 0, 1)[None, ...].astype(np.float32)


class LocalImageSafetyScreen:
    """运行固定标签空间的 CLIP 图像筛查；结果只可用于编辑预览。"""

    def __init__(self, model_dir: str | Path | None = None, cache_dir: str | Path | None = None,
                 min_safe_similarity: float = 0.22, clear_margin: float = 0.055,
                 risk_similarity: float = 0.23, runtime_factory=None, tokenizer_factory=None):
        """建立惰性加载的 CPU 推理器和可在测试中替换的运行时工厂。"""
        self.model_dir = Path(model_dir).expanduser() if model_dir else _model_dir()
        self.cache_dir = Path(cache_dir).expanduser() if cache_dir else self.model_dir / "cache"
        self.min_safe_similarity = min_safe_similarity
        self.clear_margin = clear_margin
        self.risk_similarity = risk_similarity
        self.runtime_factory = runtime_factory
        self.tokenizer_factory = tokenizer_factory
        self._lock = threading.Lock()
        self._ready = False
        self._np = None
        self._image_session = None
        self._text_session = None
        self._tokenizer = None
        self._text_vectors = None
        self._asset_fingerprint = None

    def _verify_assets(self, include_onnx: bool = True) -> None:
        """只接受固定版本且 SHA-256 完全匹配的模型文件。"""
        for relative, expected in MODEL_FILES.items():
            if not include_onnx and relative.startswith("onnx/"):
                continue
            path = self.model_dir / relative
            if not path.is_file():
                raise ScreenUnavailable(f"Model asset is missing: {relative}")
            if _sha256_file(path) != expected:
                raise ScreenUnavailable(f"Model asset hash mismatch: {relative}")
        if include_onnx:
            self._asset_fingerprint = sha256((MODEL_REVISION + json.dumps(MODEL_FILES, sort_keys=True) + json.dumps(LABELS, ensure_ascii=False)).encode()).hexdigest()

    def _new_session(self, path: Path):
        """建立单线程、顺序执行的 ONNX Runtime CPU session。"""
        factory = self.runtime_factory
        if factory is None:
            try:
                import onnxruntime as ort
            except ImportError as exc:
                raise ScreenUnavailable("Install the optional local screening dependencies first.") from exc
            factory = ort.InferenceSession
            options = ort.SessionOptions()
            options.intra_op_num_threads = 1
            options.inter_op_num_threads = 1
            options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
            options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            session = factory(str(path), sess_options=options, providers=["CPUExecutionProvider"])
            if "CPUExecutionProvider" not in session.get_providers():
                raise ScreenUnavailable("ONNX Runtime CPUExecutionProvider is unavailable.")
            return session
        return factory(str(path))

    def _load(self) -> None:
        """校验模型资产后惰性载入 CPU session、分词器与标签向量缓存。"""
        if self._ready:
            return
        with self._lock:
            if self._ready:
                return
            self._verify_assets(include_onnx=False)
            try:
                import numpy as np
            except ImportError as exc:
                raise ScreenUnavailable("NumPy is required for local image screening.") from exc
            self._verify_assets()
            tokenizer_factory = self.tokenizer_factory
            if tokenizer_factory is None:
                try:
                    from tokenizers import Tokenizer
                except ImportError as exc:
                    raise ScreenUnavailable("Install the optional tokenizers dependency first.") from exc
                tokenizer_factory = Tokenizer.from_file
            self._np = np
            self._tokenizer = tokenizer_factory(str(self.model_dir / "tokenizer.json"))
            self._image_session = self._new_session(self.model_dir / "onnx/vision_model_int8.onnx")
            self._text_session = self._new_session(self.model_dir / "onnx/text_model_int8.onnx")
            self._text_vectors = self._load_or_encode_text_vectors()
            self._ready = True

    def _text_inputs(self, texts: list[str]) -> dict:
        """把固定审核标签编码成 CLIP 的 77 token 输入张量。"""
        np = self._np
        pad_id = self._tokenizer.token_to_id("<|endoftext|>")
        if pad_id is None:
            raise ScreenUnavailable("CLIP tokenizer has no end-of-text padding token.")
        ids = []
        masks = []
        for text in texts:
            sequence = self._tokenizer.encode(text, add_special_tokens=True).ids[:TEXT_SEQUENCE_LENGTH]
            mask = [1] * len(sequence)
            padding = TEXT_SEQUENCE_LENGTH - len(sequence)
            ids.append(sequence + [pad_id] * padding)
            masks.append(mask + [0] * padding)
        feed = {}
        for item in self._text_session.get_inputs():
            name = item.name
            if name in {"input_ids", "input"}:
                feed[name] = np.asarray(ids, dtype=np.int64)
            elif name == "attention_mask":
                feed[name] = np.asarray(masks, dtype=np.int64)
            elif name == "position_ids":
                feed[name] = np.broadcast_to(np.arange(TEXT_SEQUENCE_LENGTH, dtype=np.int64), (len(texts), TEXT_SEQUENCE_LENGTH))
            elif name == "token_type_ids":
                feed[name] = np.zeros((len(texts), TEXT_SEQUENCE_LENGTH), dtype=np.int64)
            else:
                raise ScreenUnavailable(f"Unsupported CLIP text input: {name}")
        return feed

    @staticmethod
    def _select_embedding(outputs: list, output_names: list[str], preferred: tuple[str, ...], np):
        """选择投影后的 pooled embedding，并对旧式序列输出做保守回退。"""
        for name in preferred:
            if name in output_names:
                value = outputs[output_names.index(name)]
                if value.ndim == 2:
                    return value.astype(np.float32)
        for value in outputs:
            if value.ndim == 2:
                return value.astype(np.float32)
        raise ScreenUnavailable("CLIP graph has no two-dimensional pooled embedding output.")

    def _load_or_encode_text_vectors(self):
        """加载或用配套 text_model 预计算固定标签的向量缓存。"""
        np = self._np
        cache_path = self.cache_dir / f"text-vectors-{self._asset_fingerprint}.npz"
        if cache_path.is_file():
            try:
                with np.load(cache_path, allow_pickle=False) as cached:
                    if str(cached["fingerprint"].item()) == self._asset_fingerprint:
                        vectors = cached["vectors"].astype(np.float32)
                        if vectors.shape[0] == len(LABELS):
                            return self._normalize(vectors)
            except (OSError, ValueError, KeyError):
                pass
        feed = self._text_inputs([text for _, text in LABELS])
        outputs = self._text_session.run(None, feed)
        names = [item.name for item in self._text_session.get_outputs()]
        vectors = self._select_embedding(outputs, names, ("text_embeds", "pooler_output"), np)
        if vectors.shape[0] != len(LABELS):
            raise ScreenUnavailable("CLIP text embedding count does not match the risk label set.")
        vectors = self._normalize(vectors)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        temporary = cache_path.with_suffix(".npz.tmp")
        with temporary.open("wb") as stream:
            np.savez_compressed(stream, fingerprint=np.asarray(self._asset_fingerprint), vectors=vectors)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, cache_path)
        return vectors

    def _normalize(self, vectors):
        """归一化 CLIP 向量以便计算余弦相似度。"""
        norms = self._np.linalg.norm(vectors, axis=1, keepdims=True)
        if self._np.any(norms == 0):
            raise ScreenUnavailable("CLIP produced an empty embedding.")
        return vectors / norms

    def _decision(self, scores, image_data_url: str | None = None) -> ScreenResult:
        """把标签相似度折叠成只放行明确安全预览的三态决定。"""
        scores = [float(value) for value in scores]
        safe = max((scores[index], LABELS[index][0]) for index in range(len(LABELS)) if LABELS[index][0] not in RISK_LABELS)
        risk = max((scores[index], LABELS[index][0]) for index in range(len(LABELS)) if LABELS[index][0] in RISK_LABELS)
        margin = safe[0] - risk[0]
        if risk[0] >= self.risk_similarity:
            if risk[0] - safe[0] >= self.clear_margin:
                return ScreenResult("flagged", False, True, risk[1], safe[0], risk[0], margin, None, "A risk label scored clearly highest; human review is required.")
            return ScreenResult("uncertain", False, True, risk[1], safe[0], risk[0], margin, None, "A risk label scored above the review threshold; human review is required.")
        if safe[0] < self.min_safe_similarity or margin < self.clear_margin:
            return ScreenResult("uncertain", False, True, safe[1] if safe[0] >= risk[0] else risk[1], safe[0], risk[0], margin, None, "The model could not establish a clear safe result; human review is required.")
        return ScreenResult("clear_to_preview", True, False, safe[1], safe[0], risk[0], margin, image_data_url, "Clear for editor preview only; publication still requires human review.")

    def screen_image(self, image: str | bytes) -> dict:
        """筛查图像并在明确安全时返回去除元数据的栅格 PNG 预览图。"""
        raw, _mime = _decode_image(image)
        rgb = _safe_rgb_image(raw)
        if rgb.width * rgb.height > MAX_IMAGE_PIXELS:
            raise ValueError("Image dimensions exceed the 20 megapixel screening limit.")
        self._load()
        pixels = _preprocess_rgb(rgb, self._np)
        image_feed = {}
        for item in self._image_session.get_inputs():
            if item.name in {"pixel_values", "pixel_values.1"}:
                image_feed[item.name] = pixels
            else:
                raise ScreenUnavailable(f"Unsupported CLIP vision input: {item.name}")
        outputs = self._image_session.run(None, image_feed)
        names = [item.name for item in self._image_session.get_outputs()]
        vector = self._select_embedding(outputs, names, ("image_embeds", "pooler_output"), self._np)
        if vector.shape[1] != self._text_vectors.shape[1]:
            raise ScreenUnavailable("Image and text model projections have different dimensions.")
        image_vector = self._normalize(vector)[0]
        scores = self._text_vectors @ image_vector
        preview = None
        result = self._decision(scores)
        if result.approved:
            from PIL import Image
            output = io.BytesIO()
            rgb.save(output, format="PNG", optimize=True)
            preview = "data:image/png;base64," + base64.b64encode(output.getvalue()).decode("ascii")
            result = self._decision(scores, preview)
        return result.as_dict()


_default_screen = None
_default_lock = threading.Lock()


def screen_image(image: str | bytes) -> dict:
    """使用模块级惰性实例筛查图像，不自动公开任何作品。"""
    global _default_screen
    if _default_screen is None:
        with _default_lock:
            if _default_screen is None:
                _default_screen = LocalImageSafetyScreen()
    return _default_screen.screen_image(image)


def screen_prompt(prompt: str) -> dict:
    """只放行馆方固定安全文案；无法精确确认的自由提示一律转人工。"""
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 400 or any(ord(char) < 32 and char not in "\t\n\r" for char in prompt):
        return {"state": "flagged", "approved": False, "requires_human": True, "matched_label": None,
                "reason": "Prompt is empty, malformed, or outside the local review limit.", "publish_allowed": False}
    model_path = Path(__file__).resolve().parents[1] / "static" / "atelier-ai" / "model.json"
    try:
        model = json.loads(model_path.read_text(encoding="utf-8"))
        normalized = " ".join(prompt.split()).casefold()
        blocked = [term.casefold() for terms in model.get("blocked_terms", {}).values() for term in terms]
        if any(term and term in normalized for term in blocked):
            return {"state": "flagged", "approved": False, "requires_human": True, "matched_label": "blocked_text",
                    "reason": "A built-in high-risk term rule matched; human review is required.", "publish_allowed": False}
        captions = {" ".join(value.split()).casefold()
                    for intent in model.get("intents", [])
                    for language_values in (intent.get("captions") or {}).values()
                    for value in language_values if isinstance(value, str)}
    except (OSError, ValueError, TypeError):
        return {"state": "unavailable", "approved": False, "requires_human": True, "matched_label": None,
                "reason": "The local safe-text catalogue could not be loaded.", "publish_allowed": False}
    if normalized in captions:
        return {"state": "curated_text", "approved": True, "requires_human": False,
                "matched_label": "museum_caption_template", "reason": "Exact match to a museum-written safe caption.",
                "publish_allowed": False}
    return {"state": "unreviewed_text", "approved": False, "requires_human": True, "matched_label": None,
            "reason": "Free-form text is not covered by the curated local safety rules.", "publish_allowed": False}


def screen_canvas(image_data_url: str | bytes, prompt: str = "", phase: str = "preflight_user_image") -> dict:
    """适配工作室审核钩子；图像须本地筛查，文本只允许固定安全文案。"""
    if phase == "screen_prompt":
        return screen_prompt(prompt)
    return screen_image(image_data_url)
