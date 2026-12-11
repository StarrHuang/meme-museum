"""使用自托管 Stable Diffusion WebUI 进行参考图改编。"""
import requests

class ImageToImage:
    """调用部署者配置的内部图生图服务。"""
    def __init__(self,origin):
        """连接指定的 WebUI 实例。"""
        self.url=origin.rstrip("/")+"/sdapi/v1/img2img"

    def __call__(self,*,image_data_url,prompt):
        """只返回第一张模型输出，外层继续执行多模态内容复审。"""
        response=requests.post(self.url,json={"init_images":[image_data_url],"prompt":prompt,"negative_prompt":"real person, celebrity likeness, gore, hate symbols","steps":18,"denoising_strength":0.5,"batch_size":1,"n_iter":1,"width":512,"height":512},timeout=(4,75))
        response.raise_for_status()
        return "data:image/png;base64,"+response.json()["images"][0]
