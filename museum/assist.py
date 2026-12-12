"""本地 AI 辅助示范素材与授权种子。"""

from __future__ import annotations

import secrets

from werkzeug.security import generate_password_hash


AI_DEMO_SLUG = "orbit-wisp-local-ai"
AI_DEMO_ENTRY = "orbit-wisp"
AI_DEMO_LICENSE = "CC0-1.0"
AI_PERMISSION_NOTICE = {
    "en": "The museum separately permits local AI-assisted caption and layout editing of this original artwork. This grant applies only to this work; CC0 status alone is not treated as AI permission.",
    "zh": "馆方另行明确授权对这件原创作品使用本地 AI 配字与排版辅助。此授权仅适用于本作品；CC0 状态本身不被视为 AI 授权。",
    "es": "El museo concede por separado permiso para editar localmente el texto y la composición de esta obra original con ayuda de IA. El permiso solo se aplica a esta obra; CC0 por sí solo no equivale a permiso de IA.",
    "pt": "O museu concede separadamente permissão para editar localmente o texto e a composição desta obra original com ajuda de IA. A permissão vale somente para esta obra; CC0, por si só, não é autorização de IA.",
    "fr": "Le musée accorde séparément l’autorisation d’utiliser l’assistance IA locale pour modifier le texte et la composition de cette œuvre originale. Cette autorisation concerne uniquement cette œuvre ; CC0 seul ne vaut pas autorisation IA.",
    "ja": "館はこのオリジナル作品に限り、ローカル AI による文字とレイアウトの編集支援を別途許可します。CC0 の表示だけで AI 利用が許可されたとは扱いません。",
    "ko": "박물관은 이 오리지널 작품에 한해 로컬 AI를 이용한 문구 및 레이아웃 편집을 별도로 허가합니다. CC0 표시만으로 AI 사용이 허가된 것으로 보지 않습니다.",
}

ASSIST_UI = {
    "en": {"title": "Local AI caption & layout", "dek": "The prompt stays in this browser. A small TF-IDF intent model picks museum-written caption ideas and a text-layer layout; it does not generate an image.", "prompt": "What is the moment?", "prompt_hint": "For example: cheer up a friend after a hard day", "run": "Suggest captions", "apply": "Apply this caption and layout", "clear": "Clear", "ready": "Local model ready · prompt stays on this device", "checking": "Checking this work’s separate AI permission…", "denied": "This work has no separate AI-assistance grant. A general reuse license alone is not enough.", "blocked": "This request cannot be used for the built-in caption model.", "no_match": "Try describing the feeling or moment in a short sentence.", "pick": "Choose a caption", "layout": "Recommended text placement", "confidence": "Intent match", "caption_only": "Text suggestions and layout only. No image generation."},
    "zh": {"title": "本地 AI 配字与排版", "dek": "提示词只留在此浏览器。轻量 TF-IDF 意图模型会选择馆方撰写的文案并推荐文字图层位置；它不会生成图片。", "prompt": "描述这个时刻", "prompt_hint": "例如：朋友今天很辛苦，想给他打气", "run": "推荐文案", "apply": "应用文案和排版", "clear": "清空", "ready": "本地模型已就绪 · 提示词留在本机", "checking": "正在核验这件作品的独立 AI 授权……", "denied": "这件作品没有单独的 AI 辅助授权。一般再利用许可不等于 AI 授权。", "blocked": "此请求不能用于内置文案模型。", "no_match": "试着用一句短话描述情绪或场景。", "pick": "选择一句文案", "layout": "推荐文字位置", "confidence": "意图匹配度", "caption_only": "仅提供文字建议与排版，不生成图片。"},
    "es": {"title": "Texto y composición con IA local", "dek": "La instrucción permanece en este navegador. Un pequeño modelo TF-IDF selecciona textos del museo y sugiere una posición; no genera imágenes.", "prompt": "¿Qué momento quieres expresar?", "prompt_hint": "Por ejemplo: animar a una amiga tras un día difícil", "run": "Sugerir textos", "apply": "Aplicar texto y composición", "clear": "Borrar", "ready": "Modelo local listo · la instrucción queda en este dispositivo", "checking": "Comprobando el permiso de IA independiente…", "denied": "Esta obra no tiene permiso independiente de IA. Una licencia general no basta.", "blocked": "Esta solicitud no puede usarse con el modelo de textos integrado.", "no_match": "Describe la emoción o el momento con una frase corta.", "pick": "Elige un texto", "layout": "Posición recomendada", "confidence": "Coincidencia de intención", "caption_only": "Solo sugiere textos y composición. No genera imágenes."},
    "pt": {"title": "Texto e composição com IA local", "dek": "A instrução fica neste navegador. Um pequeno modelo TF-IDF escolhe textos do museu e sugere uma posição; não gera imagens.", "prompt": "Que momento você quer expressar?", "prompt_hint": "Por exemplo: animar uma amiga depois de um dia difícil", "run": "Sugerir textos", "apply": "Aplicar texto e composição", "clear": "Limpar", "ready": "Modelo local pronto · a instrução fica neste dispositivo", "checking": "Verificando a permissão de IA separada…", "denied": "Esta obra não tem permissão de IA separada. Uma licença geral não basta.", "blocked": "Este pedido não pode ser usado no modelo de texto integrado.", "no_match": "Descreva o sentimento ou momento em uma frase curta.", "pick": "Escolha um texto", "layout": "Posição recomendada", "confidence": "Correspondência de intenção", "caption_only": "Sugere somente texto e composição. Não gera imagens."},
    "fr": {"title": "Texte et composition par IA locale", "dek": "La consigne reste dans ce navigateur. Un petit modèle TF-IDF choisit des textes du musée et propose leur placement ; il ne génère pas d’image.", "prompt": "Quel moment voulez-vous exprimer ?", "prompt_hint": "Par exemple : réconforter une amie après une journée difficile", "run": "Proposer des textes", "apply": "Appliquer le texte et la composition", "clear": "Effacer", "ready": "Modèle local prêt · la consigne reste sur cet appareil", "checking": "Vérification de l’autorisation IA distincte…", "denied": "Cette œuvre n’a pas d’autorisation IA distincte. Une licence générale ne suffit pas.", "blocked": "Cette demande ne peut pas être utilisée par le modèle de texte intégré.", "no_match": "Décrivez l’émotion ou le moment en une phrase courte.", "pick": "Choisissez un texte", "layout": "Placement recommandé", "confidence": "Correspondance d’intention", "caption_only": "Propose uniquement du texte et une composition. Aucune image n’est générée."},
    "ja": {"title": "ローカル AI の文字とレイアウト", "dek": "入力はこのブラウザー内に留まります。小さな TF-IDF モデルが館の文案を選び、文字の配置を提案します。画像は生成しません。", "prompt": "どんな場面を表したいですか？", "prompt_hint": "例：大変な一日を過ごした友達を励ましたい", "run": "文案を提案", "apply": "文案とレイアウトを適用", "clear": "消去", "ready": "ローカルモデル準備完了 · 入力は端末内に保存", "checking": "作品ごとの AI 許可を確認しています…", "denied": "この作品には個別の AI 許可がありません。一般的な再利用ライセンスだけでは不十分です。", "blocked": "この依頼は内蔵テキストモデルでは扱えません。", "no_match": "気持ちや場面を短い文で説明してください。", "pick": "文案を選択", "layout": "おすすめの配置", "confidence": "意図の一致度", "caption_only": "文字と配置のみを提案します。画像は生成しません。"},
    "ko": {"title": "로컬 AI 문구 및 레이아웃", "dek": "입력은 이 브라우저에만 남습니다. 작은 TF-IDF 모델이 박물관 작성 문구와 텍스트 위치를 제안하며 이미지를 생성하지 않습니다.", "prompt": "어떤 순간을 표현하고 싶나요?", "prompt_hint": "예: 힘든 하루를 보낸 친구를 응원하고 싶어요", "run": "문구 제안", "apply": "문구와 레이아웃 적용", "clear": "지우기", "ready": "로컬 모델 준비 완료 · 입력은 이 기기에 보관", "checking": "작품별 별도 AI 허가 확인 중…", "denied": "이 작품에는 별도 AI 허가가 없습니다. 일반적인 재사용 라이선스만으로는 충분하지 않습니다.", "blocked": "내장 문구 모델에서 이 요청을 사용할 수 없습니다.", "no_match": "감정이나 순간을 짧은 문장으로 설명해 보세요.", "pick": "문구 선택", "layout": "추천 텍스트 위치", "confidence": "의도 일치도", "caption_only": "문구와 레이아웃만 제안합니다. 이미지는 생성하지 않습니다."},
}
ASSIST_UI["en"].update(layout_top="Upper area", layout_lower="Lower area")
ASSIST_UI["zh"].update(layout_top="画面上方", layout_lower="画面下方")
ASSIST_UI["es"].update(layout_top="Zona superior", layout_lower="Zona inferior")
ASSIST_UI["pt"].update(layout_top="Área superior", layout_lower="Área inferior")
ASSIST_UI["fr"].update(layout_top="Zone supérieure", layout_lower="Zone inférieure")
ASSIST_UI["ja"].update(layout_top="画面上部", layout_lower="画面下部")
ASSIST_UI["ko"].update(layout_top="화면 위쪽", layout_lower="화면 아래쪽")

_NAMES = {
    "en": "Orbit Wisp", "zh": "轨环微光", "es": "Brillo orbital", "pt": "Brilho orbital",
    "fr": "Lueur orbitale", "ja": "軌道の灯", "ko": "궤도의 불빛",
}
AI_DEMO_NAMES = _NAMES
_BIOS = {
    "en": "A small, non-human geometric signal that keeps a quiet orbit around the museum’s night sky. Its rings and facets are original program-drawn shapes, made to carry a short message without borrowing from an existing character.",
    "zh": "一枚在博物馆夜空中安静运行的非人几何信号体。轨环与切面均为馆方原创程序图形，用来承载短句，不借用任何既有角色。",
    "es": "Una pequeña señal geométrica no humana que recorre en silencio el cielo nocturno del museo. Sus anillos y facetas son formas originales dibujadas por código, creadas para acompañar mensajes breves sin tomar elementos de personajes existentes.",
    "pt": "Um pequeno sinal geométrico não humano que percorre em silêncio o céu noturno do museu. Seus anéis e facetas são formas originais desenhadas por código, feitas para acompanhar mensagens curtas sem tomar elementos de personagens existentes.",
    "fr": "Un petit signal géométrique non humain qui suit tranquillement son orbite dans le ciel nocturne du musée. Ses anneaux et facettes sont des formes originales dessinées par programme, conçues pour porter un court message sans emprunter à un personnage existant.",
    "ja": "ミュージアムの夜空を静かに巡る、小さな非人間の幾何学的な信号体です。輪と面はコードで描いた館独自の図形で、既存キャラクターを借りずに短いメッセージを添えます。",
    "ko": "박물관의 밤하늘을 조용히 도는 작은 비인간 기하학 신호체입니다. 고리와 면은 코드로 그린 박물관 고유의 도형이며, 기존 캐릭터를 빌리지 않고 짧은 메시지를 담도록 만들었습니다.",
}
AI_DEMO_BIOS = _BIOS


def seed_ai_assist_exhibit(db, Entry, Work, User):
    """发布原创几何演示素材，并保留其他记录上的既有授权状态。"""
    owner = User.query.filter_by(handle="museum-ateliers").first()
    if owner is None:
        owner = User(handle="museum-ateliers", password_hash=generate_password_hash(secrets.token_urlsafe(64)), role="museum")
        db.session.add(owner)
        db.session.flush()

    entry = Entry.query.filter_by(slug=AI_DEMO_ENTRY).first()
    if entry is None:
        entry = Entry(
            slug=AI_DEMO_ENTRY,
            kind="character",
            names=_NAMES,
            summaries=_BIOS,
            details={
                "media_path": "/memes/static/atelier-ai/orbit-wisp.svg",
                "license": AI_DEMO_LICENSE,
                "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
                "allow_remix": True,
                "allow_ai": True,
                "allow_story": True,
                "depicts_real_people": False,
                "ai_assistance_license": "Museum Atelier Local AI Assistance Grant v1",
                "ai_assistance_notice": AI_PERMISSION_NOTICE,
                "description": _BIOS,
            },
            sources=[{
                "title": "Museum-created geometric artwork and explicit AI assistance grant",
                "url": "/memes/static/atelier-ai/orbit-wisp.svg",
                "permission": "Original non-human program-drawn artwork; CC0-1.0; the museum separately grants local AI caption/layout assistance for this source only.",
            }],
            status="published",
            owner_id=owner.id,
        )
        db.session.add(entry)
        db.session.flush()

    if Work.query.filter_by(slug=AI_DEMO_SLUG).first() is None:
        db.session.add(Work(
            slug=AI_DEMO_SLUG,
            entry_slug=AI_DEMO_ENTRY,
            title=_NAMES["en"],
            body="Original geometric artwork drawn with SVG primitives. CC0-1.0 applies to the artwork; the museum separately grants local AI-assisted caption and layout editing for this work.",
            language="en",
            author_id=owner.id,
            media_path="/memes/static/atelier-ai/orbit-wisp.svg",
            license=AI_DEMO_LICENSE,
            allow_remix=True,
            allow_ai=True,
            allow_story=True,
            status="published",
            kind="artwork",
        ))
    db.session.commit()
    return AI_DEMO_SLUG
