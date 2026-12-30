"""馆编用法示例。档案的出处与编辑撰写的例句分别展示。"""
from functools import lru_cache
import json
from pathlib import Path
from urllib.parse import urlsplit

from flask import g
from . import translate as L


@lru_cache(maxsize=1)
def definitions():
    """只读取版本内的公开释义，不触碰待审内容。"""
    return json.loads((Path(__file__).parent / "data/meaning-guide.json").read_text("utf-8"))


def label():
    """图鉴、模板列表及词条共用的导航。"""
    return L("Meme meanings", "这个梗什么意思", "Significado de los memes", "Significado dos memes",
             "Sens des mèmes", "ミームの意味", "밈 뜻풀이")


def title(name):
    """使用检索用语描述本页实际回答的问题。"""
    return L(f"{name} Meme Meaning & How to Use It", f"{name}是什么梗？含义与用法",
             f"Qué significa el meme {name} y cómo se usa", f"O que significa o meme {name} e como usar",
             f"Que signifie le mème {name} ?", f"{name}のミームの意味と使い方", f"{name} 밈 뜻과 사용법")


def guide(entry):
    """固定出处绑定至已有档案，禁止把同名用户投稿当作原始档案。"""
    data = definitions().get(entry.slug)
    if not data or entry.status not in ("published", "basic") or entry.owner_id is not None:
        return
    src = data["source"]
    if entry.slug in ("milky-frog", "distracted-boyfriend") and entry.status != "published":
        return
    if not any(isinstance(r, dict) and r.get("url") == src for r in entry.sources or []):
        if entry.slug != "distracted-boyfriend":
            return
        from .exhibitions import citations, exhibition
        if src not in citations(exhibition(entry.slug)):
            return
    return dict(meaning=data["meaning"][g.lang], example=data["example"][g.lang],
                source=src, host=urlsplit(src).hostname.removeprefix("www."))


def definition():
    """解释通用概念，用例由访问时仍公开的档案提供。"""
    return L("A meme is an idea, image, phrase or action that people pass along and change. The part that stays familiar helps the next person get the joke.",
             "梗可以是一张图、一句话，甚至一个动作。大家反复转发、换掉其中一部分，留下熟悉的线索，让下一个人也能接上笑点。",
             "Un meme es una idea, imagen, frase o gesto que la gente comparte y transforma. Lo que se repite ayuda a entender el chiste.",
             "Um meme é uma ideia, imagem, frase ou gesto que as pessoas compartilham e transformam. O que se repete ajuda a entender a piada.",
             "Un mème est une idée, une image, une phrase ou un geste que l’on partage et transforme. Ce qui reste reconnaissable aide à saisir la blague.",
             "ミームとは、人から人へ伝わるうちに形を変えていく画像や言葉、しぐさなどのこと。おなじみの部分が笑いの手掛かりになります。",
             "밈은 사람들이 공유하고 변형하는 아이디어나 이미지, 말, 행동을 뜻해요. 익숙한 요소가 남아 있어 다음 사람도 농담을 이해할 수 있어요.")
