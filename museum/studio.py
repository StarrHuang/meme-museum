"""原创角色创作工厂与可复用展品。"""

from __future__ import annotations

from io import BytesIO
import base64
import json
import os
import re
import secrets
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from .exhibitions import depicts_real_people
from .frog import work_text, PIXEL_WORK, PIXEL_ROOT
from .play import suggestions
from flask import Blueprint, abort, current_app, jsonify, render_template, request, send_file
from werkzeug.security import generate_password_hash
from .models import Entry as MuseumEntry, Work as MuseumWork, User as MuseumUser
from .assist import AI_DEMO_NAMES, AI_DEMO_SLUG, ASSIST_UI, seed_ai_assist_exhibit

bp = Blueprint("studio", __name__, template_folder="templates", static_folder="static")

LANGS = ("en", "zh", "es", "pt", "fr", "ja", "ko")
WORKS = {
    "signal-moth-lost-frequency": {
        "title": {"en": "Lost Frequency", "zh": "失落频率", "es": "Frecuencia perdida", "pt": "Frequência perdida", "fr": "Fréquence perdue", "ja": "ロスト・フリークエンシー", "ko": "잃어버린 주파수"},
        "art": "exhibits/signal-moth-lost-frequency.svg",
        "entry_slug": "signal-moth", "license": "CC-BY-4.0", "allow_remix": True, "allow_ai": False, "allow_story": True,
    },
    "signal-moth-night-post": {
        "title": {"en": "Night Post", "zh": "夜邮", "es": "Correo nocturno", "pt": "Correio noturno", "fr": "Courrier de nuit", "ja": "夜の配達", "ko": "밤의 우편"},
        "art": "exhibits/signal-moth-night-post.svg",
        "entry_slug": "signal-moth", "license": "CC-BY-4.0", "allow_remix": True, "allow_ai": False, "allow_story": True,
    },
}

COPY = {
    "en": {"eyebrow": "MUSEUM ATELIER / 001", "title": "Make a little signal.", "dek": "Remix an original character, arrange a collage, write a caption, and export a still or animated loop.", "pick": "Choose a starting work", "upload": "Add your own permitted image", "caption": "Caption", "caption_hint": "Write a line for your image…", "add_text": "Add text", "add_image": "Add image", "remove": "Remove selected", "download": "Download PNG", "gif": "Export GIF", "submit": "Submit this work", "source": "I have permission to use the source image and it does not depict a real person.", "ai": "Allow AI-assisted remix of this work", "ai_note": "AI is optional and only runs when the server is configured.", "canvas": "Composition", "works": "Original works", "sheet": "Character model sheet", "model_sheet": "Three-view reference", "provenance": "Original art created for the Museum Atelier. The mascot is fictional and non-human. Remix and story permissions are granted; AI assistance is opt-in.", "layers": "Canvas tools", "instructions": "Drag items to arrange. Select an item to edit its text or scale. Use Add image for a collage.", "not_configured": "Internal image creation is not configured. Use the editor and your permitted images."},
    "zh": {"eyebrow": "博物馆创作工厂 / 001", "title": "做一枚小小信号。", "dek": "改编原创角色、拼贴画面、写上文案，并导出静图或动画循环。", "pick": "选择起始作品", "upload": "添加有权使用的图片", "caption": "文案", "caption_hint": "为画面写一句话……", "add_text": "添加文字", "add_image": "添加图片", "remove": "删除所选", "download": "下载 PNG", "gif": "导出 GIF", "submit": "提交这件作品", "source": "我有权使用来源图片，且图片不描绘真人。", "ai": "允许 AI 辅助改编本作品", "ai_note": "AI 为可选功能，仅在服务器已配置时运行。", "canvas": "画面编辑", "works": "原创作品", "sheet": "角色设定稿", "model_sheet": "三视图参考", "provenance": "为博物馆创作工厂绘制的原创美术。吉祥物为虚构非人角色。允许改编与故事创作；AI 辅助需单独选择。", "layers": "画布工具", "instructions": "拖动元素进行排版。选中元素后可编辑文字或缩放。点击“添加图片”进行拼贴。", "not_configured": "内部图像创作尚未配置。你仍可使用编辑器和有权使用的图片。"},
    "es": {"eyebrow": "TALLER DEL MUSEO / 001", "title": "Crea una pequeña señal.", "dek": "Reinterpreta un personaje original, compón un collage, añade un texto y exporta una imagen o un bucle animado.", "pick": "Elige una obra inicial", "upload": "Añade una imagen autorizada", "caption": "Texto", "caption_hint": "Escribe una frase para la imagen…", "add_text": "Añadir texto", "add_image": "Añadir imagen", "remove": "Quitar selección", "download": "Descargar PNG", "gif": "Exportar GIF", "submit": "Enviar esta obra", "source": "Tengo permiso para usar la imagen y no representa a una persona real.", "ai": "Permitir una reinterpretación con IA", "ai_note": "La IA es opcional y solo funciona si el servidor está configurado.", "canvas": "Composición", "works": "Obras originales", "sheet": "Ficha del personaje", "model_sheet": "Referencia de tres vistas", "provenance": "Ilustración original del taller. La mascota es ficticia y no humana. Se permiten reinterpretaciones e historias; la IA requiere autorización aparte.", "layers": "Herramientas", "instructions": "Arrastra los elementos para colocarlos. Selecciona uno para editar su texto o tamaño. Añade imágenes para crear un collage.", "not_configured": "La creación interna de imágenes no está configurada. Puedes usar el editor y tus imágenes autorizadas."},
    "pt": {"eyebrow": "ATELIÊ DO MUSEU / 001", "title": "Crie um pequeno sinal.", "dek": "Remixe um personagem original, monte uma colagem, escreva uma legenda e exporte uma imagem ou animação.", "pick": "Escolha uma obra inicial", "upload": "Adicione uma imagem autorizada", "caption": "Legenda", "caption_hint": "Escreva uma frase para a imagem…", "add_text": "Adicionar texto", "add_image": "Adicionar imagem", "remove": "Remover seleção", "download": "Baixar PNG", "gif": "Exportar GIF", "submit": "Enviar esta obra", "source": "Tenho permissão para usar a imagem e ela não retrata uma pessoa real.", "ai": "Permitir remix assistido por IA", "ai_note": "A IA é opcional e só funciona quando o servidor está configurado.", "canvas": "Composição", "works": "Obras originais", "sheet": "Ficha do personagem", "model_sheet": "Referência em três vistas", "provenance": "Arte original do ateliê. O mascote é fictício e não humano. Remixes e histórias são permitidos; IA exige autorização à parte.", "layers": "Ferramentas", "instructions": "Arraste os elementos para organizar. Selecione um para editar o texto ou o tamanho. Adicione imagens para criar uma colagem.", "not_configured": "A criação interna de imagens não está configurada. Use o editor e imagens autorizadas."},
    "fr": {"eyebrow": "ATELIER DU MUSÉE / 001", "title": "Fabriquez un petit signal.", "dek": "Remixez un personnage original, composez un collage, ajoutez une légende et exportez une image ou une boucle animée.", "pick": "Choisir une œuvre de départ", "upload": "Ajouter une image autorisée", "caption": "Légende", "caption_hint": "Écrivez une phrase pour l’image…", "add_text": "Ajouter du texte", "add_image": "Ajouter une image", "remove": "Supprimer la sélection", "download": "Télécharger PNG", "gif": "Exporter GIF", "submit": "Proposer cette œuvre", "source": "J’ai le droit d’utiliser cette image et elle ne représente pas une personne réelle.", "ai": "Autoriser le remix assisté par IA", "ai_note": "L’IA est facultative et fonctionne seulement si le serveur est configuré.", "canvas": "Composition", "works": "Œuvres originales", "sheet": "Fiche du personnage", "model_sheet": "Référence en trois vues", "provenance": "Illustration originale de l’atelier. La mascotte est fictive et non humaine. Remixes et récits autorisés ; l’IA demande un accord distinct.", "layers": "Outils", "instructions": "Déplacez les éléments pour les placer. Sélectionnez-en un pour modifier son texte ou sa taille. Ajoutez des images pour un collage.", "not_configured": "La création d’images interne n’est pas configurée. Utilisez l’éditeur et vos images autorisées."},
    "ja": {"eyebrow": "ミュージアム・アトリエ / 001", "title": "小さなシグナルを作ろう。", "dek": "オリジナルキャラクターをアレンジし、コラージュとキャプションを作って、静止画やアニメーションを書き出せます。", "pick": "ベース作品を選ぶ", "upload": "使用許可のある画像を追加", "caption": "キャプション", "caption_hint": "画像に添える言葉を書く…", "add_text": "文字を追加", "add_image": "画像を追加", "remove": "選択項目を削除", "download": "PNGを保存", "gif": "GIFを書き出す", "submit": "作品を投稿", "source": "画像を使う許可があり、実在の人物を描いていないことを確認しました。", "ai": "AIによるアレンジを許可", "ai_note": "AIは任意です。サーバー設定時のみ利用できます。", "canvas": "キャンバス", "works": "オリジナル作品", "sheet": "キャラクター設定", "model_sheet": "三面図", "provenance": "アトリエのオリジナルイラストです。マスコットは架空の非人間キャラクターです。改変と物語制作を許可。AI利用には別途許可が必要です。", "layers": "編集ツール", "instructions": "要素をドラッグして配置します。選択すると文字や大きさを編集できます。画像を追加してコラージュを作れます。", "not_configured": "内部画像生成は設定されていません。エディターと許可済み画像をお使いください。"},
    "ko": {"eyebrow": "뮤지엄 아틀리에 / 001", "title": "작은 신호를 만들어 보세요.", "dek": "오리지널 캐릭터를 리믹스하고 콜라주와 문구를 만든 뒤 이미지나 애니메이션으로 내보내세요.", "pick": "시작 작품 선택", "upload": "사용 허가된 이미지 추가", "caption": "문구", "caption_hint": "이미지에 들어갈 문구를 작성하세요…", "add_text": "텍스트 추가", "add_image": "이미지 추가", "remove": "선택 항목 삭제", "download": "PNG 다운로드", "gif": "GIF 내보내기", "submit": "작품 제출", "source": "이미지 사용 권한이 있고 실제 인물을 묘사하지 않음을 확인했습니다.", "ai": "AI 보조 리믹스 허용", "ai_note": "AI는 선택 기능이며 서버가 설정된 경우에만 작동합니다.", "canvas": "구성", "works": "오리지널 작품", "sheet": "캐릭터 설정", "model_sheet": "3면 모델 시트", "provenance": "아틀리에를 위해 만든 오리지널 그림입니다. 마스코트는 가상의 비인간 캐릭터입니다. 리믹스와 이야기는 허용되며 AI는 별도 동의가 필요합니다.", "layers": "편집 도구", "instructions": "요소를 드래그해 배치하세요. 선택하면 텍스트나 크기를 편집할 수 있습니다. 이미지를 추가해 콜라주를 만드세요.", "not_configured": "내부 이미지 생성 기능이 설정되지 않았습니다. 편집기와 권한이 있는 이미지를 사용하세요."},
}

COPY["en"].update(title="Meme studio", provenance="Browse reviewed works with remix permission. Uploaded images are screened before they reach the canvas; source and AI permissions follow each license.")
COPY["zh"].update(title="迷因创作工厂", provenance="浏览已审核且允许改编的作品。上传图片通过预审后才会进入画布；来源与 AI 权限以作品许可为准。")
COPY["es"].update(title="Estudio de memes", provenance="Explora obras revisadas que permiten adaptaciones. Las imágenes subidas se revisan antes de llegar al lienzo; los permisos siguen cada licencia.")
COPY["pt"].update(title="Estúdio de memes", provenance="Explore obras revisadas que permitem remix. Imagens enviadas são verificadas antes de chegar à tela; as permissões seguem cada licença.")
COPY["fr"].update(title="Atelier de mèmes", provenance="Parcourez les œuvres vérifiées qui autorisent les remixes. Les images envoyées sont contrôlées avant d’apparaître ; les droits suivent chaque licence.")
COPY["ja"].update(title="ミームスタジオ", provenance="改変が許可された審査済み作品を閲覧できます。アップロード画像は確認後にキャンバスへ追加されます。利用権限は各ライセンスに従います。")
COPY["ko"].update(title="밈 스튜디오", provenance="리믹스가 허용된 검토 완료 작품을 둘러보세요. 업로드 이미지는 검토 후 캔버스에 추가되며 권한은 각 라이선스를 따릅니다.")
COPY["en"]["ai"] = "Use AI to create this remix"
COPY["zh"]["ai"] = "使用 AI 创作这次改编"
COPY["es"]["ai"] = "Usar IA para crear esta adaptación"
COPY["pt"]["ai"] = "Usar IA para criar este remix"
COPY["fr"]["ai"] = "Utiliser l’IA pour créer ce remix"
COPY["ja"]["ai"] = "AIを使ってリミックスを作成"
COPY["ko"]["ai"] = "AI로 이 리믹스 만들기"
for language, message in {
    "en": "Image generation is not configured. Local AI caption and layout assistance is available for separately licensed works.",
    "zh": "图像生成模型尚未配置。获单独授权的作品仍可使用本地 AI 配字与排版。",
    "es": "La generación de imágenes no está configurada. Hay asistencia local de texto y composición para obras con permiso independiente.",
    "pt": "A geração de imagens não está configurada. Há assistência local de texto e composição para obras com permissão separada.",
    "fr": "La génération d’images n’est pas configurée. L’assistance locale au texte et à la composition reste disponible pour les œuvres autorisées séparément.",
    "ja": "画像生成は設定されていません。個別に許可された作品では、ローカル AI の文字とレイアウト支援を利用できます。",
    "ko": "이미지 생성은 설정되지 않았습니다. 별도 허가된 작품에서는 로컬 AI 문구와 레이아웃 지원을 이용할 수 있습니다.",
}.items():
    COPY[language]["not_configured"] = message

_COPY_FALLBACK = COPY["en"]
AUX = {
    "en": {"size": "Size", "make_ai": "Create AI variation", "work_title": "Work title", "work_title_hint": "Give your remix a title", "prompt_label": "AI prompt", "prompt_hint": "Describe a variation of the selected approved artwork…", "ai_restricted": "AI is available only for published works whose licenses explicitly allow it.", "gif_wait": "Rendering six animation frames…", "gif_saved": "GIF saved.", "image_size": "Image dimensions exceed the 20-megapixel limit.", "image_type": "Choose a PNG, JPEG, WebP, or SVG image under 5 MB.", "confirm_source": "Confirm source permission first."},
    "zh": {"size": "大小", "make_ai": "生成 AI 变体", "work_title": "作品标题", "work_title_hint": "为改编作品命名", "prompt_label": "AI 提示词", "prompt_hint": "描述已获准作品的改编方向……", "ai_restricted": "仅已公开且许可明确允许 AI 改编的作品可使用此功能。", "gif_wait": "正在渲染 6 帧动画……", "gif_saved": "GIF 已保存。", "image_size": "图片尺寸超过 2000 万像素。", "image_type": "请选择 5 MB 以内的 PNG、JPEG、WebP 或 SVG 图片。", "confirm_source": "请先确认来源图片的使用权限。"},
    "es": {"size": "Tamaño", "make_ai": "Crear variación con IA", "work_title": "Título de la obra", "work_title_hint": "Pon un título a tu remix", "prompt_label": "Instrucción para IA", "prompt_hint": "Describe una variación de la obra autorizada…", "ai_restricted": "La IA solo está disponible para obras públicas con permiso explícito.", "gif_wait": "Renderizando seis fotogramas…", "gif_saved": "GIF guardado.", "image_size": "La imagen supera los 20 megapíxeles.", "image_type": "Elige una imagen PNG, JPEG, WebP o SVG de menos de 5 MB.", "confirm_source": "Confirma primero el permiso de la imagen."},
    "pt": {"size": "Tamanho", "make_ai": "Criar variação com IA", "work_title": "Título da obra", "work_title_hint": "Dê um título ao seu remix", "prompt_label": "Prompt de IA", "prompt_hint": "Descreva uma variação da obra autorizada…", "ai_restricted": "A IA só está disponível para obras públicas com permissão explícita.", "gif_wait": "Renderizando seis quadros…", "gif_saved": "GIF salvo.", "image_size": "A imagem excede 20 megapixels.", "image_type": "Escolha PNG, JPEG, WebP ou SVG com menos de 5 MB.", "confirm_source": "Confirme primeiro a permissão da imagem."},
    "fr": {"size": "Taille", "make_ai": "Créer une variation IA", "work_title": "Titre de l’œuvre", "work_title_hint": "Donnez un titre à votre remix", "prompt_label": "Consigne IA", "prompt_hint": "Décrivez une variation de l’œuvre autorisée…", "ai_restricted": "L’IA est réservée aux œuvres publiques dont la licence l’autorise explicitement.", "gif_wait": "Rendu de six images…", "gif_saved": "GIF enregistré.", "image_size": "L’image dépasse 20 mégapixels.", "image_type": "Choisissez un PNG, JPEG, WebP ou SVG de moins de 5 Mo.", "confirm_source": "Confirmez d’abord l’autorisation de l’image."},
    "ja": {"size": "サイズ", "make_ai": "AIバリエーションを作成", "work_title": "作品タイトル", "work_title_hint": "リミックスに名前を付ける", "prompt_label": "AIへの指示", "prompt_hint": "許可済み作品のアレンジを説明してください…", "ai_restricted": "AI利用は、明示的に許可された公開作品に限られます。", "gif_wait": "6コマのアニメーションを生成中…", "gif_saved": "GIFを保存しました。", "image_size": "画像が2,000万画素を超えています。", "image_type": "5 MB未満のPNG、JPEG、WebP、SVGを選択してください。", "confirm_source": "先に画像の使用許可を確認してください。"},
    "ko": {"size": "크기", "make_ai": "AI 변형 만들기", "work_title": "작품 제목", "work_title_hint": "리믹스 제목을 입력하세요", "prompt_label": "AI 프롬프트", "prompt_hint": "허가된 작품의 변형을 설명하세요…", "ai_restricted": "AI는 명시적으로 허용된 공개 작품에만 사용할 수 있습니다.", "gif_wait": "애니메이션 6프레임 렌더링 중…", "gif_saved": "GIF를 저장했습니다.", "image_size": "이미지가 2천만 픽셀을 초과합니다.", "image_type": "5MB 미만의 PNG, JPEG, WebP 또는 SVG를 선택하세요.", "confirm_source": "먼저 이미지 사용 권한을 확인하세요."},
}
UPLOAD_STATUS = {
    "en": {"preflight_wait": "Checking the image before adding it…", "preflight_failed": "The image was not cleared for the editor. Send it through community review instead.", "image_added": "Image reviewed and added."},
    "zh": {"preflight_wait": "正在审核图片，审核通过后才会加入画布……", "preflight_failed": "图片未能通过工厂预审。请改由社区投稿流程审核。", "image_added": "图片已通过审核并加入画布。"},
    "es": {"preflight_wait": "Revisando la imagen antes de añadirla…", "preflight_failed": "La imagen no se aprobó para el taller. Envíala a revisión comunitaria.", "image_added": "Imagen revisada y añadida."},
    "pt": {"preflight_wait": "Verificando a imagem antes de adicioná-la…", "preflight_failed": "A imagem não foi aprovada para o ateliê. Envie-a para revisão comunitária.", "image_added": "Imagem revisada e adicionada."},
    "fr": {"preflight_wait": "Vérification de l’image avant son ajout…", "preflight_failed": "L’image n’a pas été autorisée dans l’atelier. Envoyez-la pour modération communautaire.", "image_added": "Image vérifiée et ajoutée."},
    "ja": {"preflight_wait": "画像を確認しています。承認後に追加します…", "preflight_failed": "工房への追加は承認されませんでした。コミュニティ審査に提出してください。", "image_added": "画像を確認して追加しました。"},
    "ko": {"preflight_wait": "이미지 추가 전 사전 검토 중…", "preflight_failed": "아틀리에 사용 승인을 받지 못했습니다. 커뮤니티 검토로 제출하세요.", "image_added": "이미지를 검토하고 추가했습니다."},
}
for language, messages in UPLOAD_STATUS.items():
    AUX[language].update(messages)

STUDIO_UI = {
    "en": {"save": "Save project", "restore": "Restore", "export_project": "Download project", "import_project": "Open project", "undo": "Undo", "redo": "Redo", "layers": "Layers", "timeline": "Timeline", "keyframe": "Save pose", "empty_layer": "No layers yet", "model_3d": "Open the 3D studio", "move_up": "Move layer up", "move_down": "Move layer down", "toggle_layer": "Show or hide layer", "right_remix": "Remix", "right_story": "Story", "right_ai": "AI", "text_layer": "Text layer", "image_layer": "Image", "default_text": "Your message", "save_error": "Could not save locally. Download the project file instead.", "no_project": "No saved project on this device.", "project_size": "Project file exceeds 15 MB.", "source_mismatch": "This project does not match the selected source."},
    "zh": {"save": "保存工程", "restore": "恢复工程", "export_project": "下载工程", "import_project": "打开工程", "undo": "撤销", "redo": "重做", "layers": "图层", "timeline": "时间轴", "keyframe": "保存姿势", "empty_layer": "还没有图层", "model_3d": "打开 3D 展厅", "move_up": "图层上移", "move_down": "图层下移", "toggle_layer": "显示或隐藏图层", "right_remix": "改编", "right_story": "故事", "right_ai": "AI", "text_layer": "文字图层", "image_layer": "图片", "default_text": "输入文字", "save_error": "无法在本机保存，请下载工程文件。", "no_project": "此设备还没有保存的工程。", "project_size": "工程文件超过 15 MB。", "source_mismatch": "工程文件与当前起始作品不匹配。"},
    "es": {"save": "Guardar proyecto", "restore": "Restaurar", "export_project": "Descargar proyecto", "import_project": "Abrir proyecto", "undo": "Deshacer", "redo": "Rehacer", "layers": "Capas", "timeline": "Línea de tiempo", "keyframe": "Guardar pose", "empty_layer": "Aún no hay capas", "model_3d": "Abrir estudio 3D", "move_up": "Subir capa", "move_down": "Bajar capa", "toggle_layer": "Mostrar u ocultar capa", "right_remix": "Adaptación", "right_story": "Historia", "right_ai": "IA", "text_layer": "Capa de texto", "image_layer": "Imagen", "default_text": "Tu mensaje", "save_error": "No se pudo guardar. Descarga el archivo del proyecto.", "no_project": "No hay proyectos guardados en este dispositivo.", "project_size": "El proyecto supera 15 MB.", "source_mismatch": "El proyecto no corresponde a la obra seleccionada."},
    "pt": {"save": "Salvar projeto", "restore": "Restaurar", "export_project": "Baixar projeto", "import_project": "Abrir projeto", "undo": "Desfazer", "redo": "Refazer", "layers": "Camadas", "timeline": "Linha do tempo", "keyframe": "Salvar pose", "empty_layer": "Ainda não há camadas", "model_3d": "Abrir estúdio 3D", "move_up": "Mover camada para cima", "move_down": "Mover camada para baixo", "toggle_layer": "Mostrar ou ocultar camada", "right_remix": "Remix", "right_story": "História", "right_ai": "IA", "text_layer": "Camada de texto", "image_layer": "Imagem", "default_text": "Sua mensagem", "save_error": "Não foi possível salvar. Baixe o arquivo do projeto.", "no_project": "Não há projetos salvos neste dispositivo.", "project_size": "O projeto excede 15 MB.", "source_mismatch": "O projeto não corresponde à obra selecionada."},
    "fr": {"save": "Enregistrer le projet", "restore": "Restaurer", "export_project": "Télécharger le projet", "import_project": "Ouvrir un projet", "undo": "Annuler", "redo": "Rétablir", "layers": "Calques", "timeline": "Chronologie", "keyframe": "Enregistrer la pose", "empty_layer": "Aucun calque", "model_3d": "Ouvrir l’atelier 3D", "move_up": "Monter le calque", "move_down": "Descendre le calque", "toggle_layer": "Afficher ou masquer le calque", "right_remix": "Remix", "right_story": "Récit", "right_ai": "IA", "text_layer": "Calque de texte", "image_layer": "Image", "default_text": "Votre texte", "save_error": "Enregistrement impossible. Téléchargez le fichier du projet.", "no_project": "Aucun projet enregistré sur cet appareil.", "project_size": "Le projet dépasse 15 Mo.", "source_mismatch": "Ce projet ne correspond pas à l’œuvre sélectionnée."},
    "ja": {"save": "プロジェクトを保存", "restore": "復元", "export_project": "プロジェクトをダウンロード", "import_project": "プロジェクトを開く", "undo": "元に戻す", "redo": "やり直す", "layers": "レイヤー", "timeline": "タイムライン", "keyframe": "ポーズを保存", "empty_layer": "レイヤーはありません", "model_3d": "3Dスタジオを開く", "move_up": "レイヤーを上へ", "move_down": "レイヤーを下へ", "toggle_layer": "レイヤーの表示切替", "right_remix": "改変", "right_story": "ストーリー", "right_ai": "AI", "text_layer": "テキストレイヤー", "image_layer": "画像", "default_text": "ここにテキスト", "save_error": "保存できません。プロジェクトファイルをダウンロードしてください。", "no_project": "この端末には保存済みプロジェクトがありません。", "project_size": "プロジェクトが15 MBを超えています。", "source_mismatch": "選択中の作品とプロジェクトが一致しません。"},
    "ko": {"save": "프로젝트 저장", "restore": "복원", "export_project": "프로젝트 다운로드", "import_project": "프로젝트 열기", "undo": "실행 취소", "redo": "다시 실행", "layers": "레이어", "timeline": "타임라인", "keyframe": "포즈 저장", "empty_layer": "레이어가 없습니다", "model_3d": "3D 스튜디오 열기", "move_up": "레이어 위로", "move_down": "레이어 아래로", "toggle_layer": "레이어 표시 전환", "right_remix": "리믹스", "right_story": "스토리", "right_ai": "AI", "text_layer": "텍스트 레이어", "image_layer": "이미지", "default_text": "메시지를 입력하세요", "save_error": "저장할 수 없습니다. 프로젝트 파일을 다운로드하세요.", "no_project": "이 기기에 저장된 프로젝트가 없습니다.", "project_size": "프로젝트가 15MB를 초과했습니다.", "source_mismatch": "선택한 작업과 프로젝트가 일치하지 않습니다."},
}


@bp.get("/<lang>/studio/")
def studio(lang: str):
    """呈现多语言创作工厂和选定的可改编展品。"""
    if lang not in LANGS:
        abort(404)
    selected = request.args.get("work", "signal-moth-lost-frequency")
    copy = COPY.get(lang, _COPY_FALLBACK)
    works = {}
    sources = (MuseumWork.query.with_entities(MuseumWork, MuseumEntry)
               .join(MuseumEntry, MuseumEntry.slug == MuseumWork.entry_slug)
               .filter(MuseumWork.status == "published", MuseumWork.allow_remix.is_(True),
                       MuseumWork.media_path.isnot(None), MuseumEntry.status == "published")
               .order_by(MuseumWork.created_at.desc(), MuseumWork.slug))
    for work, entry in sources:
        if not _eligible_source(work, entry):
            continue
        spec=WORKS.get(work.slug,{})
        title=spec.get("title") if spec.get("entry_slug")==work.entry_slug else (AI_DEMO_NAMES if work.slug == AI_DEMO_SLUG else None)
        works[work.slug] = {"title": title or {lang: work_text(work,"title",lang), "en": work_text(work,"title","en")},
                            "art":spec.get("art"), "image_url": work.media_path, "entry_slug": work.entry_slug,
                            "license": work.license, "allow_remix": work.allow_remix,
                            "allow_ai": work.allow_ai and entry.details.get("allow_ai") is True,
                            "allow_story": work.allow_story and entry.details.get("allow_story") is True,
                            "ai_notice": (entry.details or {}).get("ai_assistance_notice", {}) if entry and work.allow_ai else {}}
    if selected not in works:
        if "work" in request.args or not works:
            abort(404)
        selected=next(iter(works))
    if PIXEL_WORK in works:
        works[PIXEL_WORK].update(export_credit="Maple498 · Naiwa Codex Pet · CC BY 4.0 · Remix", frames=[f"{PIXEL_ROOT}frame-{i}.png" for i in range(5)])
    if selected != PIXEL_WORK:
        work = MuseumWork.query.filter_by(slug=selected).one()
        author = MuseumUser.query.filter_by(id=work.author_id).first()
        if author:
            works[selected]['export_credit'] = f"{author.handle} · {work.license} · Remix"
    http_ai_ready = bool((current_app.config.get("STUDIO_AI_URL") or os.getenv("STUDIO_AI_URL")) and (current_app.config.get("STUDIO_AI_TOKEN") or os.getenv("STUDIO_AI_TOKEN")))
    provider_ready = callable(current_app.config.get("STUDIO_AI_CREATOR")) or http_ai_ready
    reviewer_ready = callable(current_app.config.get("STUDIO_AI_PREFLIGHT")) or http_ai_ready
    ai_configured = provider_ready and reviewer_ready
    selected_source = works[selected]
    replies = suggestions(selected, selected_source["entry_slug"])
    example = request.args.get('reply', '')
    if example not in replies:
        example = ''
    ai_allowed = bool(selected_source.get("allow_ai"))
    domain = urlsplit(current_app.config["PUBLIC_ORIGIN"]).hostname
    meta={"title":copy["title"], "replies":replies, "example":example,
          "credit_url":domain+"/memes" if domain else ""}
    if not request.args:
        origin=current_app.config["PUBLIC_ORIGIN"].rstrip("/")
        canonical=origin+request.path
        meta.update(description=copy["dek"],canonical=canonical,indexable=True,
                    alternates={code:f"{origin}/memes/{code}/studio/" for code in LANGS},
                    schema={"@context":"https://schema.org","@type":"WebApplication","@id":canonical,
                            "url":canonical,"name":copy["title"],"description":copy["dek"],"inLanguage":lang,
                            "applicationCategory":"MultimediaApplication","operatingSystem":"Web"})
        if selected_source["image_url"].startswith("/memes/static/exhibits/"):
            meta["social_image"]=origin+selected_source["image_url"].removesuffix(".svg")+".png"
            meta["schema"]["image"]=meta["social_image"]
    return render_template("studio/index.html", lang=lang, copy=copy, **meta, aux=AUX.get(lang, AUX["en"]), ui=STUDIO_UI.get(lang, STUDIO_UI["en"]), assist_ui=ASSIST_UI.get(lang, ASSIST_UI["en"]), works=works, selected=selected, source=selected_source, languages=LANGS, ai_configured=ai_configured, ai_allowed=ai_allowed, assist_demo_available=AI_DEMO_SLUG in works and bool(works[AI_DEMO_SLUG].get("allow_ai")))


def _entry_permission(entry_slug: str, permission: str) -> bool:
    """只允许公开角色档案明确授予的权利进入创作工具。"""
    entry = MuseumEntry.query.filter_by(slug=entry_slug, status="published").first()
    return bool(entry and not depicts_real_people(entry) and isinstance(entry.details, dict) and entry.details.get(permission) is True)


def _eligible_source(work, entry=None) -> bool:
    """筛选已公开且获准改编的非真人角色或模板作品。"""
    if not work or work.status != "published" or not work.media_path or not work.allow_remix:
        return False
    if entry is None:
        entry = MuseumEntry.query.filter_by(slug=work.entry_slug, status="published").first()
    return bool(entry and entry.slug == work.entry_slug and entry.status == "published"
                and not depicts_real_people(entry) and entry.kind in {"character", "template"} and isinstance(entry.details, dict)
                and entry.details.get("allow_remix") is True)


@bp.post("/api/studio/assist-authorize")
def authorize_ai_assist():
    """实时核验本地 AI 辅助所选作品的独立授权与用户同意。"""
    payload = request.get_json(silent=True) or {}
    if payload.get("source_permission") is not True or payload.get("allow_ai") is not True or payload.get("consent") is not True:
        return jsonify(error="Source permission, AI permission, and explicit consent are required."), 403
    source_slug = payload.get("source_slug")
    source_work = MuseumWork.query.filter_by(slug=source_slug, status="published", allow_remix=True, allow_ai=True).first() if isinstance(source_slug, str) else None
    if not _eligible_source(source_work) or not _entry_permission(source_work.entry_slug, "allow_ai"):
        return jsonify(error="Choose a published work with a separate AI-assistance grant."), 403
    entry = MuseumEntry.query.filter_by(slug=source_work.entry_slug, status="published").first()
    details = entry.details if entry and isinstance(entry.details, dict) else {}
    if details.get("ai_assistance_license") != "Museum Atelier Local AI Assistance Grant v1":
        return jsonify(error="The current source has no recognized local AI-assistance grant."), 403
    return jsonify(allowed=True, engine="browser-local-tfidf-v1", image_generation=False)


@bp.post("/api/studio/gif")
def export_gif():
    """将浏览器生成的帧合成为可下载 GIF。"""
    payload = request.get_json(silent=True) or {}
    frames = payload.get("frames", [])
    if not isinstance(frames, list) or not 2 <= len(frames) <= 12:
        return jsonify(error="Provide between 2 and 12 frames."), 400
    if any(not isinstance(frame, str) or len(frame) > 2_800_000 for frame in frames) or sum(map(len, frames)) > 8_000_000:
        return jsonify(error="Animation frames exceed the 8 MB export limit."), 413
    try:
        from PIL import Image
        images = []
        for data in frames:
            raw = base64.b64decode(data.split(",", 1)[-1], validate=True)
            image = Image.open(BytesIO(raw))
            if image.width > 10000 or image.height > 10000 or image.width * image.height > 20_000_000:
                return jsonify(error="Animation frame dimensions exceed 20 megapixels."), 413
            image = image.convert("RGBA").resize((640, 640))
            images.append(image.convert("P", palette=Image.Palette.ADAPTIVE))
        output = BytesIO()
        images[0].save(output, format="GIF", save_all=True, append_images=images[1:], duration=180, loop=0, optimize=True)
        if output.tell() > 12_000_000:
            return jsonify(error="The GIF exceeds the 12 MB download limit."), 413
        output.seek(0)
        return send_file(output, mimetype="image/gif", as_attachment=True, download_name="meme-studio-remix.gif")
    except ImportError:
        return jsonify(error="GIF export requires Pillow on the server."), 503
    except (ValueError, OSError) as exc:
        return jsonify(error=f"Could not read animation frames: {exc}"), 400


@bp.post("/api/studio/preflight-image")
def preflight_image():
    """审核用户图片并仅将模型返回的安全栅格图交给编辑器。"""
    payload = request.get_json(silent=True) or {}
    if payload.get("source_permission") is not True:
        return jsonify(error="Confirm permission to use this source image."), 403
    source = payload.get("image", "")
    try:
        source = _validate_image_data_url(source, limit=5_000_000)
        clean_image = _review_with_internal_model(source, "", "preflight_user_image", require_clean_image=True)
        return jsonify(image=clean_image)
    except RuntimeError:
        return jsonify(error="Image screening is not configured. Submit the image through community review."), 503
    except ValueError as exc:
        return jsonify(error=str(exc)), 422
    except Exception:
        current_app.logger.exception("Studio image preflight failed")
        return jsonify(error="Image screening could not confirm this image. Submit it through community review."), 503


@bp.post("/api/studio/ai")
def create_ai_variation():
    """用已审核并明确授权的站内作品调用内部图像生成适配器。"""
    payload = request.get_json(silent=True) or {}
    creator = current_app.config.get("STUDIO_AI_CREATOR")
    endpoint = current_app.config.get("STUDIO_AI_URL") or os.getenv("STUDIO_AI_URL")
    if not callable(creator) and not endpoint:
        return jsonify(error="Internal image creation is not configured."), 503
    if payload.get("source_permission") is not True or payload.get("allow_ai") is not True:
        return jsonify(error="Source permission and AI permission are required."), 403
    source_slug = payload.get("source_slug")
    source_work = MuseumWork.query.filter_by(slug=source_slug, status="published", allow_remix=True, allow_ai=True).first() if isinstance(source_slug, str) else None
    if not _eligible_source(source_work) or not _entry_permission(source_work.entry_slug, "allow_ai"):
        return jsonify(error="Choose a published work whose character explicitly permits AI remixing."), 403
    try:
        source = _approved_source_image(source_work)
        prompt = str(payload.get("prompt", ""))[:400]
        if not prompt.strip():
            return jsonify(error="Write a variation prompt first."), 400
        _review_with_internal_model(source, prompt, "screen_prompt", require_clean_image=False)
        provider_result = creator(image_data_url=source, prompt=prompt) if callable(creator) else _request_internal_image_provider("generate", source, prompt)
        generated = provider_result.get("image") if isinstance(provider_result, dict) else provider_result
        generated = _validate_image_data_url(generated, limit=6_000_000)
        clean_image = _review_with_internal_model(generated, prompt, "screen_generated_image", require_clean_image=True)
        return jsonify(image=clean_image)
    except RuntimeError:
        return jsonify(error="Prompt and image screening is not configured."), 503
    except ValueError as exc:
        return jsonify(error=str(exc)), 422
    except Exception:
        current_app.logger.exception("Studio image creator failed")
        return jsonify(error="Internal image creation failed."), 502


def _approved_source_image(work) -> str:
    """从已批准作品的馆藏或隔离媒体记录加载并校验源图。"""
    media_path = work.media_path or ""
    data = None
    mime = None
    if media_path.startswith("/memes/static/"):
        static_root = (Path(current_app.root_path) / "static").resolve()
        path = (static_root / media_path.removeprefix("/memes/static/")).resolve()
        if not path.is_relative_to(static_root):
            raise ValueError("Invalid museum media path")
        data = path.read_bytes()
        mime = "image/svg+xml" if path.suffix.lower() == ".svg" else "image/png"
    else:
        match = re.fullmatch(r"/memes/[a-z]{2}/media/([a-f0-9-]{36})/", media_path)
        if not match:
            raise ValueError("Only approved museum media can be used for AI creation")
        from .community import CommunityAsset, _hydrate_asset
        asset = CommunityAsset.query.filter_by(id=match.group(1), approved=True, role="media").first()
        if not asset:
            raise ValueError("The source media is not approved")
        path = _hydrate_asset(asset)
        data, mime = path.read_bytes(), asset.mime_type
    if not data or len(data) > 8_000_000:
        raise ValueError("The approved source image exceeds 8 MB")
    from PIL import Image
    if mime == "image/svg+xml":
        raise ValueError("SVG assets must be rasterized before AI creation")
    with Image.open(BytesIO(data)) as source:
        if source.width > 10000 or source.height > 10000 or source.width * source.height > 20_000_000:
            raise ValueError("Source image dimensions exceed 20 megapixels")
        source.verify()
    return f"data:{mime};base64," + base64.b64encode(data).decode("ascii")


def _request_internal_image_provider(mode: str, source: str, prompt: str):
    """通过管理员配置的已认证 HTTP 服务调用模型。"""
    endpoint = current_app.config.get("STUDIO_AI_URL") or os.getenv("STUDIO_AI_URL")
    if not isinstance(endpoint, str) or not endpoint.startswith(("https://", "http://")):
        raise ValueError("STUDIO_AI_URL must be an HTTP(S) endpoint")
    token = current_app.config.get("STUDIO_AI_TOKEN") or os.getenv("STUDIO_AI_TOKEN")
    if not token:
        raise RuntimeError("STUDIO_AI_TOKEN is required for the internal AI service")
    body = json.dumps({"mode": mode, "image": source, "prompt": prompt, "model": current_app.config.get("STUDIO_AI_MODEL") or os.getenv("STUDIO_AI_MODEL", "")}).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = Request(endpoint, data=body, headers=headers, method="POST")
    with urlopen(req, timeout=90) as response:
        raw = response.read(8_100_000)
    result = json.loads(raw.decode("utf-8"))
    return result if isinstance(result, dict) else None


def _review_with_internal_model(image: str, prompt: str, phase: str, require_clean_image: bool) -> str | None:
    """拒绝未通过内部多模态预审的图像与提示词，并校验返回栅格图。"""
    reviewer = current_app.config.get("STUDIO_AI_PREFLIGHT")
    if callable(reviewer):
        result = reviewer(image_data_url=image, prompt=prompt, phase=phase)
    elif current_app.config.get("STUDIO_AI_URL") or os.getenv("STUDIO_AI_URL"):
        result = _request_internal_image_provider(phase, image, prompt)
    else:
        raise RuntimeError("No internal AI review provider is configured")
    if not isinstance(result, dict) or result.get("approved") is not True:
        raise ValueError("Screening could not confirm that the image and prompt are safe to remix.")
    if not require_clean_image:
        return None
    return _validate_image_data_url(result.get("image"), limit=6_000_000)


def _validate_image_data_url(image, limit: int = 6_000_000):
    """限制模型输出为可嵌入编辑器的 PNG/JPEG/WebP 图片。"""
    if isinstance(image, bytes):
        image = "data:image/png;base64," + base64.b64encode(image).decode("ascii")
    if isinstance(image, str) and "," not in image and len(image) <= limit * 1.4:
        image = "data:image/png;base64," + image
    if not isinstance(image, str) or not re.match(r"^data:image/(png|jpeg|webp);base64,", image):
        raise ValueError("The configured image creator returned an unsupported image")
    raw = base64.b64decode(image.split(",", 1)[1], validate=True)
    if not raw or len(raw) > limit:
        raise ValueError(f"The image exceeds {limit // 1_000_000} MB")
    from PIL import Image
    expected_format = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}[image.split(";", 1)[0][5:]]
    with Image.open(BytesIO(raw)) as output:
        if output.format != expected_format:
            raise ValueError("Image data does not match its declared image type")
        if output.width > 10000 or output.height > 10000 or output.width * output.height > 20_000_000:
            raise ValueError("Generated image dimensions exceed 20 megapixels")
        output.verify()
    return image


def seed_exhibit(db, Entry, Work, User):
    """向空库写入原创 Signal Moth 角色及两件可改编的示范作品。"""
    owner = User.query.filter_by(handle="museum-ateliers").first()
    if owner is None:
        owner = User(handle="museum-ateliers", password_hash=generate_password_hash(secrets.token_urlsafe(64)), role="museum")
        db.session.add(owner)
        db.session.flush()
    entry = Entry.query.filter_by(slug="signal-moth").first()
    if entry is None:
        entry = Entry(
            slug="signal-moth", kind="character", names={"en": "Signal Moth", "zh": "信号蛾"},
            summaries={"en": "A small night moth who carries lost signals home.", "zh": "一只把迷失信号带回家的夜蛾。"},
            details={"en": "Signal Moth is an original fictional, non-human mascot. Three-view model sheet: /memes/static/exhibits/signal-moth-model-sheet.svg. The character welcomes remixes and story continuations.", "zh": "Signal Moth 是原创虚构非人吉祥物。三视图设定稿：/memes/static/exhibits/signal-moth-model-sheet.svg。欢迎改编和续写故事。", "model_sheet": "/memes/static/exhibits/signal-moth-model-sheet.svg", "license": "CC-BY-4.0", "allow_remix": True, "allow_ai": False, "allow_story": True},
            sources=[{"label": "Museum Atelier original artwork", "url": "/memes/en/studio/?work=signal-moth-lost-frequency", "permission": "Created for this project; CC-BY-4.0; remix/story permitted; AI disabled."}],
            status="published", owner_id=owner.id,
        )
        db.session.add(entry)
    db.session.flush()
    for slug, spec in WORKS.items():
        if Work.query.filter_by(slug=slug).first():
            continue
        work = Work(slug=slug, entry_slug="signal-moth", title=spec["title"]["en"],
             body="An original, remixable Signal Moth illustration. Designed for collage, captions, and story continuations.", language="en",
             author_id=owner.id, parent_slug=None, media_path=f"/memes/static/{spec['art']}",
             license="CC-BY-4.0", allow_remix=True, allow_ai=False, allow_story=True,
             status="published", kind="artwork")
        db.session.add(work)
    db.session.commit()
