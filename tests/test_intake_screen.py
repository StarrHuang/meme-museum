"""确保图像初筛不会自动发布，文字和超限内容走独立复审。"""
from museum import create_app
from museum.services import intake_screen


def test_private_intake(monkeypatch, tmp_path):
    """只对非空图像进行模型评分，不回传图像内容或用户文本。"""
    monkeypatch.setenv("MUSEUM_LOCAL_SCREEN_MODEL_DIR",str(tmp_path))
    for name in ("OLLAMA_URL", "AI_MODERATION_URL"):
        monkeypatch.delenv(name, raising=False)
    app = create_app({"TESTING":True, "SECRET_KEY":"test", "DATA_DIR":str(tmp_path)})
    check = app.config["AI_MODERATION_ADAPTER"]
    assert app.config["STUDIO_AI_PREFLIGHT"].__name__ == "screen_canvas"
    assert check({},None)["decision"] == "unavailable"
    pic = tmp_path / "dummy.png"
    pic.write_bytes(b"unit-test")
    for approve in (True,False):
        monkeypatch.setattr(intake_screen,"screen_image",lambda raw: {
            "approved":approve, "matched_label":"test-label", "image":"private"})
        result = check({"prompt":"private"},[pic])
        assert "test-label" in result["reason"] and "private" not in str(result)
        assert result["decision"] == "flagged"
