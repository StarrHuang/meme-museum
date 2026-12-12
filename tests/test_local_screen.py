"""验证本地多模态预审的风险门控、失败关闭与无发布权限。"""

import base64
from hashlib import sha256
import io
from pathlib import Path
from types import SimpleNamespace

import pytest

from museum.services import local_screen


def _png_data_url():
    """建立仅用于模型接口测试的无人物合成图。"""
    pytest.importorskip("PIL")
    from PIL import Image
    output = io.BytesIO()
    Image.new("RGB", (80, 64), "#d7f164").save(output, format="PNG")
    return "data:image/png;base64," + base64.b64encode(output.getvalue()).decode("ascii")


class _FakeTokenizer:
    """提供固定 CLIP token 形状，不依赖外部 tokenizer。"""

    def token_to_id(self, _token):
        """返回测试用 padding token。"""
        return 0

    def encode(self, _text, add_special_tokens=True):
        """返回两个确定 token。"""
        assert add_special_tokens is True
        return SimpleNamespace(ids=[1, 2])


class _FakeSession:
    """模拟独立 text_model 与 vision_model 的 ONNX 张量接口。"""

    def __init__(self, path, vectors, image_vector):
        """按模型文件路径返回对应的固定输出。"""
        self.is_text = path.endswith("text_model_int8.onnx")
        self.vectors = vectors
        self.image_vector = image_vector

    def get_inputs(self):
        """声明两个模型的输入名。"""
        return [SimpleNamespace(name="input_ids" if self.is_text else "pixel_values")]

    def get_outputs(self):
        """声明兼容的 pooled embedding 输出。"""
        return [SimpleNamespace(name="text_embeds" if self.is_text else "image_embeds")]

    def run(self, _outputs, _feed):
        """返回已归一化的 text 或 image embedding。"""
        return [self.vectors if self.is_text else self.image_vector]


def _screen_with_scene(tmp_path, monkeypatch, scene):
    """建立无权重的可重复预审器，验证决定逻辑与清洁 PNG 输出。"""
    np = pytest.importorskip("numpy")
    files = {}
    for relative in (
        "config.json", "preprocessor_config.json", "tokenizer.json", "tokenizer_config.json",
        "onnx/vision_model_int8.onnx", "onnx/text_model_int8.onnx",
    ):
        value = relative.encode("utf-8")
        path = tmp_path / "model" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value)
        files[relative] = sha256(value).hexdigest()
    monkeypatch.setattr(local_screen, "MODEL_FILES", files)

    vectors = np.tile(np.asarray([[1.0, 0.0]], dtype=np.float32), (len(local_screen.LABELS), 1))
    for index, (label, _text) in enumerate(local_screen.LABELS):
        if label in local_screen.RISK_LABELS:
            vectors[index] = [0.0, 1.0]
    image_vectors = {
        "safe": np.asarray([[1.0, 0.0]], dtype=np.float32),
        "risk": np.asarray([[0.0, 1.0]], dtype=np.float32),
        "uncertain": np.asarray([[1.0, 1.0]], dtype=np.float32),
    }
    screen = local_screen.LocalImageSafetyScreen(
        model_dir=tmp_path / "model", cache_dir=tmp_path / "cache",
        runtime_factory=lambda path: _FakeSession(path, vectors, image_vectors[scene]),
        tokenizer_factory=lambda _path: _FakeTokenizer(),
    )
    return screen


@pytest.mark.parametrize("scene,expected", [("safe", "clear_to_preview"), ("risk", "flagged"), ("uncertain", "uncertain")])
def test_local_screen_separates_clear_risk_and_uncertain(tmp_path, monkeypatch, scene, expected):
    """只有明显安全的合成输入可到编辑预览，风险和不确定均阻断。"""
    screen = _screen_with_scene(tmp_path, monkeypatch, scene)
    result = screen.screen_image(_png_data_url())
    assert result["state"] == expected
    assert result["approved"] is (expected == "clear_to_preview")
    assert result["publish_allowed"] is False
    if expected == "clear_to_preview":
        assert result["image"].startswith("data:image/png;base64,")
        assert result["requires_human"] is False
    else:
        assert result["image"] is None
        assert result["requires_human"] is True


def test_model_asset_hash_mismatch_fails_closed(tmp_path, monkeypatch):
    """模型文件被改动时预审器不创建 ONNX session，也不放行图片。"""
    path = tmp_path / "model" / "config.json"
    path.parent.mkdir(parents=True)
    path.write_text("wrong")
    monkeypatch.setattr(local_screen, "MODEL_FILES", {"config.json": "0" * 64})
    screen = local_screen.LocalImageSafetyScreen(model_dir=tmp_path / "model")
    with pytest.raises(local_screen.ScreenUnavailable, match="hash mismatch"):
        screen.screen_image(_png_data_url())


def test_model_folder_is_not_bundled_in_repository():
    """模型权重仅通过外部缓存下载，不包含在仓库静态资源里。"""
    root = Path(__file__).resolve().parents[1]
    assert not list(root.glob("museum/**/vision_model_int8.onnx"))
    assert local_screen.MODEL_REVISION == "d15189d7028b43f1d3e65039190477f6af591c2a"


def test_text_gate_only_allows_exact_museum_captions_and_never_publishes():
    """文字安全门只放行固定馆方文案，风险词或不确定自由文本转人工。"""
    curated = local_screen.screen_canvas(b"", "You did the thing!", phase="screen_prompt")
    freeform = local_screen.screen_canvas(b"", "A nice message for my friend", phase="screen_prompt")
    risky = local_screen.screen_canvas(b"", "kill someone", phase="screen_prompt")
    assert curated["approved"] is True
    assert curated["publish_allowed"] is False
    assert freeform["state"] == "unreviewed_text"
    assert freeform["requires_human"] is True
    assert risky["state"] == "flagged"
    assert risky["requires_human"] is True


def test_workshop_adapter_uses_local_image_screen(monkeypatch):
    """工作室审核钩子保留现有关键字参数并转发图片本身。"""
    calls = []
    expected = {"approved": False, "state": "uncertain", "publish_allowed": False}
    monkeypatch.setattr(local_screen, "screen_image", lambda image: calls.append(image) or expected)
    result = local_screen.screen_canvas(image_data_url="data:image/png;base64,AA==", prompt="private text", phase="preflight_user_image")
    assert result is expected
    assert calls == ["data:image/png;base64,AA=="]
