"""验证多幅参照图的实际序列化以及动画复审。"""
from PIL import Image
from museum.services.ollama import OllamaReviewer

def test_review_all_files_and_escalate_animation(tmp_path,monkeypatch):
    """同一角色的主图和三视图必须在一次决定中都被覆盖。"""
    first=tmp_path/"front.png"
    second=tmp_path/"turn.gif"
    image=Image.new("RGB",(16,16),"green")
    image.save(first)
    image.save(second,save_all=True,append_images=[Image.new("RGB",(16,16),"blue")])
    sent=[]
    class Response:
        """提供推理服务的成功响应形状。"""
        def raise_for_status(self):
            """模拟成功。"""
        def json(self):
            """返回模型的受约束结论。"""
            return {"message":{"content":'{"decision":"low_risk","risk_categories":[],"reason":"benign"}'}}
    def infer(url,json,timeout):
        """接收图片并记录请求中的图像数量。"""
        sent.extend(json["messages"][1]["images"])
        return Response()
    monkeypatch.setattr("museum.services.ollama.requests.post",infer)
    result=OllamaReviewer("http://model","vision").moderate(payload={"title":"moth"},image_path=[first,second])
    assert len(sent)==2 and result["decision"]=="flagged"
