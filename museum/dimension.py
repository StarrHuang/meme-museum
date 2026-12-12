"""公开角色模型展厅。只展示可核验的原作资料，不由图像推造其他角色模型。"""

from __future__ import annotations

from flask import Blueprint, abort, current_app, render_template, url_for

from .exhibitions import depicts_real_people
from .models import Entry
from . import LOCALES

bp = Blueprint("dimension", __name__, template_folder="templates", static_folder="static")

SIGNAL_MOTH_SHEET = "/memes/static/exhibits/signal-moth-model-sheet.svg"
ANGLES = ("front", "side", "back")

COPY = {
    "en": {"title": "Signal Moth · Model room", "kicker": "MODEL ROOM / 001", "intro": "Rotate a schematic 3D study built from Signal Moth’s first-party turnaround. The official three-view sheet remains the source of record.", "viewer": "Interactive study", "drag": "Drag to rotate · scroll or use the slider to zoom", "front": "Front", "side": "Side", "back": "Back", "reset": "Reset view", "auto": "Auto rotate", "source": "Official model sheet", "evidence": "Three-view evidence", "official": "First-party character design · version 01", "reconstruction": "Interactive geometry is a museum-made interpretive reconstruction from the official sheet; it is not a separately approved production model.", "community": "Reviewed creator-supplied reference", "rights": "Rights and use", "display": "Display", "download": "Download", "remix": "Remix", "ai": "AI use", "permitted": "Permitted", "restricted": "Not granted", "display_only": "Display permission only", "download_source": "Download source image", "back_link": "Return to character record", "not_model": "This record has no approved model evidence."},
    "zh": {"title": "信号蛾 · 模型展厅", "kicker": "模型展厅 / 001", "intro": "交互式示意模型根据 Signal Moth 馆方原创三视图构建；正式三视图仍是本展厅的原始依据。", "viewer": "交互式示意", "drag": "拖动旋转 · 滚动或使用滑杆缩放", "front": "正面", "side": "侧面", "back": "背面", "reset": "重置视角", "auto": "自动旋转", "source": "馆方原创设定稿", "evidence": "三视图证据", "official": "馆方原创角色设计 · 版本 01", "reconstruction": "交互几何由博物馆依据官方设定稿制作，仅为解释性重建，并非另行核准的生产级 3D 原件。", "community": "创作者提交并经复核的参考图", "rights": "权利与使用", "display": "展出", "download": "下载", "remix": "改编", "ai": "AI 使用", "permitted": "已许可", "restricted": "未授予", "display_only": "仅获展示许可", "download_source": "下载来源图", "back_link": "返回角色档案", "not_model": "该档案尚无已批准的模型证据。"},
    "es": {"title": "Polilla Señal · Sala de modelos", "kicker": "SALA DE MODELOS / 001", "intro": "Estudio 3D esquemático e interactivo basado en las vistas originales de Signal Moth. La hoja oficial sigue siendo la fuente de referencia.", "viewer": "Estudio interactivo", "drag": "Arrastra para girar · desplaza o usa el control para acercar", "front": "Frente", "side": "Perfil", "back": "Espalda", "reset": "Restablecer vista", "auto": "Giro automático", "source": "Hoja oficial del personaje", "evidence": "Evidencia de tres vistas", "official": "Diseño original del museo · versión 01", "reconstruction": "La geometría interactiva es una reconstrucción interpretativa del museo basada en la hoja oficial; no es un modelo de producción aprobado por separado.", "community": "Referencia enviada por el creador y revisada", "rights": "Derechos y uso", "display": "Mostrar", "download": "Descargar", "remix": "Adaptar", "ai": "Uso de IA", "permitted": "Permitido", "restricted": "No concedido", "display_only": "Solo permiso de exhibición", "download_source": "Descargar imagen fuente", "back_link": "Volver al registro", "not_model": "Este registro no tiene evidencias de modelo aprobadas."},
    "pt": {"title": "Mariposa do Sinal · Sala de modelos", "kicker": "SALA DE MODELOS / 001", "intro": "Estudo 3D esquemático e interativo feito a partir das vistas originais de Signal Moth. A folha oficial continua sendo a referência.", "viewer": "Estudo interativo", "drag": "Arraste para girar · role ou use o controle para ampliar", "front": "Frente", "side": "Perfil", "back": "Costas", "reset": "Redefinir vista", "auto": "Giro automático", "source": "Folha oficial do personagem", "evidence": "Evidência em três vistas", "official": "Design original do museu · versão 01", "reconstruction": "A geometria interativa é uma reconstrução interpretativa do museu com base na folha oficial; não é um modelo de produção aprovado separadamente.", "community": "Referência enviada pelo criador e revisada", "rights": "Direitos e uso", "display": "Exibir", "download": "Baixar", "remix": "Remixar", "ai": "Uso de IA", "permitted": "Permitido", "restricted": "Não concedido", "display_only": "Permissão apenas para exibição", "download_source": "Baixar imagem fonte", "back_link": "Voltar ao registro", "not_model": "Este registro não tem evidências de modelo aprovadas."},
    "fr": {"title": "Papillon Signal · Salle des modèles", "kicker": "SALLE DES MODÈLES / 001", "intro": "Étude 3D schématique et interactive réalisée à partir des vues originales de Signal Moth. La planche officielle reste la référence.", "viewer": "Étude interactive", "drag": "Faites glisser pour tourner · faites défiler ou utilisez le curseur pour zoomer", "front": "Face", "side": "Profil", "back": "Dos", "reset": "Réinitialiser la vue", "auto": "Rotation auto", "source": "Planche officielle", "evidence": "Preuves en trois vues", "official": "Création originale du musée · version 01", "reconstruction": "La géométrie interactive est une reconstruction interprétative du musée à partir de la planche officielle ; ce n’est pas un modèle de production approuvé séparément.", "community": "Référence fournie par le créateur et vérifiée", "rights": "Droits et usages", "display": "Affichage", "download": "Téléchargement", "remix": "Remix", "ai": "Usage de l’IA", "permitted": "Autorisé", "restricted": "Non accordé", "display_only": "Affichage uniquement", "download_source": "Télécharger l’image source", "back_link": "Retour à la fiche", "not_model": "Cette fiche ne comporte pas de preuves de modèle approuvées."},
    "ja": {"title": "シグナルモス · モデルルーム", "kicker": "MODEL ROOM / 001", "intro": "Signal Moth の館公式三面図をもとにした、操作可能な模式的3Dスタディです。公式設定画を一次資料として表示します。", "viewer": "インタラクティブスタディ", "drag": "ドラッグで回転 · スクロールまたはスライダーで拡大", "front": "正面", "side": "側面", "back": "背面", "reset": "視点をリセット", "auto": "自動回転", "source": "公式設定画", "evidence": "三面図の証拠資料", "official": "館制作のオリジナルキャラクター · version 01", "reconstruction": "操作可能な形状は公式設定画から館が制作した解釈上の再構成で、別途承認された製作用3Dモデルではありません。", "community": "作者提供・審査済みの参考資料", "rights": "権利と利用", "display": "展示", "download": "ダウンロード", "remix": "改変", "ai": "AI利用", "permitted": "許可あり", "restricted": "許可なし", "display_only": "展示許可のみ", "download_source": "元画像をダウンロード", "back_link": "キャラクター記録へ戻る", "not_model": "承認済みモデル資料はありません。"},
    "ko": {"title": "시그널 모스 · 모델 전시실", "kicker": "모델 전시실 / 001", "intro": "Signal Moth의 공식 삼면도를 바탕으로 만든 인터랙티브 도식형 3D 스터디입니다. 공식 설정화가 근거 자료입니다.", "viewer": "인터랙티브 스터디", "drag": "드래그해 회전 · 스크롤 또는 슬라이더로 확대", "front": "정면", "side": "측면", "back": "후면", "reset": "시점 초기화", "auto": "자동 회전", "source": "공식 모델 시트", "evidence": "3면 증거 자료", "official": "박물관 오리지널 캐릭터 디자인 · 버전 01", "reconstruction": "인터랙티브 형상은 공식 설정화를 토대로 박물관이 해석해 재구성한 것으로, 별도 승인된 제작용 3D 원본이 아닙니다.", "community": "창작자 제출 후 검토된 참고 자료", "rights": "권리와 이용", "display": "전시", "download": "다운로드", "remix": "리믹스", "ai": "AI 이용", "permitted": "허용", "restricted": "허용되지 않음", "display_only": "전시 허가만 있음", "download_source": "원본 이미지 다운로드", "back_link": "캐릭터 기록으로 돌아가기", "not_model": "승인된 모델 증거가 없습니다."},
}

COPY["en"].update(review="Museum review", evidence_note="These approved reference images do not establish a 3D model or grant remix or AI rights beyond the permissions listed here.")
COPY["zh"].update(review="馆方复核", evidence_note="已批准的参考图不代表存在 3D 模型；改编或 AI 权限以此处单独列明的许可为准。")
COPY["es"].update(review="Revisión del museo", evidence_note="Estas referencias aprobadas no acreditan un modelo 3D ni conceden derechos de adaptación o IA más allá de los indicados.")
COPY["pt"].update(review="Revisão do museu", evidence_note="Estas referências aprovadas não comprovam um modelo 3D nem concedem direitos de remix ou IA além dos indicados.")
COPY["fr"].update(review="Vérification du musée", evidence_note="Ces références approuvées ne prouvent pas l’existence d’un modèle 3D et n’accordent pas d’autres droits de remix ou d’IA.")
COPY["ja"].update(review="館による審査", evidence_note="承認済みの参考画像は3Dモデルの存在を示すものではなく、ここに記載した範囲を超える改変・AI利用の許可でもありません。")
COPY["ko"].update(review="박물관 검토", evidence_note="승인된 참고 이미지는 3D 모델을 입증하지 않으며, 여기에 명시된 범위를 넘어서는 리믹스나 AI 권리를 부여하지 않습니다.")
COPY["en"].update(play="Play wing loop", pause="Pause motion", download_model="Download 3D study · CC BY 4.0", model_review_note="This museum-made interpretation is reviewed as a page feature; it is not the official production model.")
COPY["zh"].update(play="播放翼拍动作", pause="暂停动作", download_model="下载 3D 示意 · CC BY 4.0", model_review_note="本示意模型由博物馆制作并作为展厅功能复核，不是官方生产级 3D 原件。")
COPY["es"].update(play="Reproducir aleteo", pause="Pausar movimiento", download_model="Descargar estudio 3D · CC BY 4.0", model_review_note="Esta interpretación del museo se revisa como elemento de la exposición; no es el modelo oficial de producción.")
COPY["pt"].update(play="Reproduzir o bater das asas", pause="Pausar movimento", download_model="Baixar estudo 3D · CC BY 4.0", model_review_note="Esta interpretação do museu é revisada como parte da exposição; não é o modelo oficial de produção.")
COPY["fr"].update(play="Lire le battement des ailes", pause="Mettre en pause", download_model="Télécharger l’étude 3D · CC BY 4.0", model_review_note="Cette interprétation du musée est vérifiée comme élément d’exposition ; ce n’est pas le modèle de production officiel.")
COPY["ja"].update(play="羽ばたきを再生", pause="動きを一時停止", download_model="3Dスタディをダウンロード · CC BY 4.0", model_review_note="この館制作の解釈モデルは展示機能として確認済みであり、公式製作用3Dモデルではありません。")
COPY["ko"].update(play="날갯짓 재생", pause="동작 일시 정지", download_model="3D 스터디 다운로드 · CC BY 4.0", model_review_note="박물관이 만든 해석 모델은 전시 기능으로 검토되었으며 공식 제작용 3D 원본은 아닙니다.")
COPY["en"].update(model_download_scope="3D study and source sheet", view_display_scope="under the rights listed per view", view_download_scope="each source image follows its own license")
COPY["zh"].update(model_download_scope="3D 示意模型与来源设定稿", view_display_scope="遵循每张图片单独标示的许可", view_download_scope="原始图片按各自许可使用")
COPY["es"].update(model_download_scope="estudio 3D y hoja de origen", view_display_scope="según los derechos indicados en cada vista", view_download_scope="cada imagen fuente conserva su propia licencia")
COPY["pt"].update(model_download_scope="estudo 3D e folha de origem", view_display_scope="conforme os direitos de cada vista", view_download_scope="cada imagem fonte segue sua própria licença")
COPY["fr"].update(model_download_scope="étude 3D et planche source", view_display_scope="selon les droits indiqués pour chaque vue", view_download_scope="chaque image source garde sa propre licence")
COPY["ja"].update(model_download_scope="3Dスタディと元の設定画", view_display_scope="各画像に示された権利に従います", view_download_scope="元画像はそれぞれのライセンスに従います")
COPY["ko"].update(model_download_scope="3D 스터디와 원본 모델 시트", view_display_scope="각 이미지에 표시된 권리를 따릅니다", view_download_scope="원본 이미지는 각각의 라이선스를 따릅니다")
COPY["en"]["fallback"] = "Interactive model unavailable. Showing the 2D study."
COPY["zh"]["fallback"] = "交互模型暂不可用，正在显示 2D 示意图。"
COPY["es"]["fallback"] = "El modelo interactivo no está disponible. Se muestra el estudio 2D."
COPY["pt"]["fallback"] = "O modelo interativo não está disponível. Exibindo o estudo 2D."
COPY["fr"]["fallback"] = "Le modèle interactif est indisponible. L’étude 2D est affichée."
COPY["ja"]["fallback"] = "操作可能なモデルを読み込めません。2Dスタディを表示します。"
COPY["ko"]["fallback"] = "인터랙티브 모델을 사용할 수 없습니다. 2D 스터디를 표시합니다."


def _approved_views(entry):
    """只接收已发布、非真人档案中完整且已经批准的三视图。"""
    details = entry.details if isinstance(entry.details, dict) else {}
    model = details.get("approved_model")
    if (entry.status != "published" or entry.kind != "character" or depicts_real_people(entry)
            or not isinstance(model, dict) or model.get("state") != "approved"):
        return []
    views = model.get("views")
    if (not isinstance(views, list) or len(views) != len(ANGLES)
            or not all(isinstance(row, dict) for row in views)
            or {row.get("angle") for row in views} != set(ANGLES)
            or any(not row.get("sha256") or not row.get("source") or not row.get("credit") or not row.get("rights")
                   for row in views)):
        return []
    return sorted(views, key=lambda row: ANGLES.index(row["angle"]))


def has_model(entry):
    """判断角色档案是否有馆方原创三视图或经过复核的完整证据。"""
    if not entry or entry.status != "published" or entry.kind != "character" or depicts_real_people(entry):
        return False
    details = entry.details if isinstance(entry.details, dict) else {}
    if entry.slug == "signal-moth" and details.get("model_sheet") == SIGNAL_MOTH_SHEET:
        return True
    return bool(_approved_views(entry))


def install(app):
    """向应用模板公开模型资料可用性判断。"""
    if app.extensions.get("museum_dimension_installed"):
        return
    app.add_template_global(has_model, name="has_model")
    app.extensions["museum_dimension_installed"] = True


@bp.get("/<lang>/wiki/<slug>/model/")
def model_room(lang, slug):
    """展示交互式原创模型或经批准的三视图证据。"""
    if lang not in LOCALES:
        abort(404)
    entry = Entry.query.filter_by(slug=slug, status="published").first_or_404()
    if not has_model(entry):
        abort(404)
    details = entry.details if isinstance(entry.details, dict) else {}
    localized = COPY.get(lang, COPY["en"])
    interactive = entry.slug == "signal-moth" and details.get("model_sheet") == SIGNAL_MOTH_SHEET
    views = []
    if not interactive:
        for view in _approved_views(entry):
            views.append({**view, "plate_url": url_for("community.weekly_plate", lang=lang, slug=entry.slug,
                                                       angle=view["angle"], digest=view["sha256"]),
                          "provenance": localized["official"] if view.get("kind") == "official" else localized["community"],
                          "download_allowed": view.get("rights") in {"CC0-1.0", "CC-BY-4.0", "CC-BY-SA-4.0"}})
    origin = current_app.config.get("PUBLIC_ORIGIN", "").rstrip("/")
    canonical = f"{origin}/memes/{lang}/wiki/{slug}/model/"
    title = localized["title"] if interactive else f"{(entry.names or {}).get(lang) or (entry.names or {}).get('en') or slug} · {localized['evidence']}"
    social_image = f"{origin}/memes/static/exhibits/signal-moth-lost-frequency.png" if interactive else None
    return render_template("dimension/model.html", lang=lang, entry=entry, details=details, copy=localized,
                           interactive=interactive, views=views, sheet_url=SIGNAL_MOTH_SHEET,
                           model_url=url_for("static", filename="models/signal-moth-studio.glb"),
                           fallback_label=localized["fallback"],
                           title=title, description=localized["intro"] if interactive else localized["community"],
                           canonical=canonical, alternates={code: f"{origin}/memes/{code}/wiki/{slug}/model/" for code in LOCALES},
                           indexable=interactive, social_image=social_image,
                           schema={"@context": "https://schema.org", "@type": "WebPage", "name": title,
                                    "url": canonical, "inLanguage": lang})
