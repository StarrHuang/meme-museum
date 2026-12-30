"""按真实馆藏构造可创作的模板、公开例句和逐日引用。"""
from collections import defaultdict
from datetime import date, timedelta

from . import translate as L
from .frog import PIXEL_WORK, PIXEL_ENTRY, pixel_replies

SIGNAL = "signal-moth-lost-frequency"
NIGHT = "signal-moth-night-post"
ORBIT = "orbit-wisp-local-ai"
PARENTS = {PIXEL_WORK: PIXEL_ENTRY, SIGNAL: "signal-moth", NIGHT: "signal-moth", ORBIT: "orbit-wisp"}
# 例句编号可公开分享。文字按落地页语言确定，不读取或存储用户输入。
STARTERS = {
    PIXEL_WORK: {
        "deadline": ("When they call it a quick edit", "听到「就改一个小地方」", "Cuando te dicen «un retoque»", "Quando dizem «é só um ajuste»", "Quand on me dit «une petite retouche»", "「ちょっと直すだけ」って言われた時", "“살짝만 고쳐 줘”라고 할 때"),
        "meeting": ("That meeting could’ve been a GIF", "这会一个表情包就能开完", "Esa reunión cabía en un GIF", "Essa reunião cabia num GIF", "Un GIF aurait suffi pour cette réunion", "この会議、スタンプ一個でよかった", "이 회의는 짤 하나면 충분했어"),
    },
    NIGHT: {
        "online": ("You up?", "睡了吗", "¿Sigues despierto?", "Ainda acordado?", "Tu dors ?", "起きてる？", "자니?"),
        "deliver": ("One last meme before bed", "睡前最后一张，真的", "Un último meme y a dormir", "Só mais um meme antes de dormir", "Un dernier mème et au lit", "寝る前にもう一枚だけ", "자기 전에 딱 한 장만"),
        "handoff": ("Leaving this for morning me", "留给明早的我处理", "Se lo dejo a mi yo de mañana", "Deixo pro meu eu de amanhã", "Je laisse ça au moi de demain", "明日の自分に任せた", "내일의 나에게 맡긴다"),
        "late": ("Scheduled for 9. Sent at 2 a.m.", "定时九点发，凌晨两点按错了", "Programado a las 9. Enviado a las 2", "Era pras 9h. Enviei às 2h", "Prévu à 9 h. Envoyé à 2 h", "9時に予約のつもりが深夜2時に送信", "9시 예약인데 새벽 2시에 보내 버림"),
    },
    SIGNAL: {
        "lost": ("Sorry, my brain just disconnected", "抱歉，脑子刚刚掉线了", "Perdón, se me desconectó el cerebro", "Foi mal, meu cérebro caiu", "Pardon, mon cerveau a décroché", "ごめん、脳の回線が切れた", "미안, 뇌 연결이 끊겼어"),
        "again": ("Say that again, but slower", "慢点，重说一遍", "Otra vez, más despacio", "De novo, mais devagar", "Encore une fois, plus lentement", "もう一回、ゆっくりお願い", "천천히 다시 말해 줘"),
        "monday": ("Monday. Still buffering.", "周一，加载中", "Lunes. Cargando…", "Segunda. Carregando…", "Lundi. Chargement en cours…", "月曜、まだ読み込み中", "월요일, 아직 로딩 중"),
        "mute": ("I’ve been on mute this whole time", "我刚才一直在静音？", "¿Todo este rato en silencio?", "Falei o tempo todo no mudo?", "J’étais en sourdine depuis le début ?", "ずっとミュートだった？", "나 계속 음소거였어?"),
    },
    ORBIT: {
        "incoming": ("A thought just flew by", "刚才有个想法飞过去了", "Acaba de pasar una idea", "Uma ideia acabou de passar", "Une idée vient de passer", "今、アイデアが通り過ぎた", "방금 아이디어가 스쳐 갔어"),
        "back": ("Back from another dimension", "刚从另一个次元回来", "De vuelta de otra dimensión", "Voltei de outra dimensão", "De retour d’une autre dimension", "異次元から帰還", "다른 차원에서 돌아왔어"),
        "tabs": ("47 tabs open. Which one is singing?", "开了47个网页，谁在放歌？", "47 pestañas. ¿Cuál está cantando?", "47 abas. Qual tá tocando música?", "47 onglets. Lequel chante ?", "タブ47個。どれが歌ってる？", "탭 47개 중 어디서 노래가 나지?"),
    },
}


def suggestions(slug, parent):
    """例句只跟随原作品及原角色的组合，防止同名投稿误用。"""
    if slug not in PARENTS or PARENTS[slug] != parent:
        return {}
    lines = pixel_replies() if slug == PIXEL_WORK else {}
    lines.update({key: L(*versions) for key, versions in STARTERS[slug].items()})
    return lines


def title():
    """站内可操作的模板总入口。"""
    return L("Meme Templates", "表情包模板", "Plantillas de memes", "Modelos de memes",
             "Modèles de mèmes", "ミームテンプレート", "밈 템플릿")


def collections():
    """根据使用时刻编排不同作品及配字，GIF 页仅选有帧序列的作品。"""
    return {
        "reaction": (
            L("Reaction meme templates", "聊天回复", "Memes de reacción", "Memes de reação",
              "Mèmes de réaction", "リアクション素材", "리액션 짤"),
            L("Pick the reply that fits the last message.", "根据对方最后一句话，选一个反应。",
              "Elige una respuesta para el último mensaje.", "Escolha uma resposta à última mensagem.",
              "Réagissez au dernier message reçu.", "相手の最後のひと言にどう返す？", "마지막 메시지에 어울리는 반응을 골라 보세요."),
            ((PIXEL_WORK, ("serious", "go-on")), (SIGNAL, ("lost", "again")), (ORBIT, ("incoming", "back")), (NIGHT, ("online", "deliver")))),
        "work": (
            L("Work meme templates", "上班群聊模板", "Memes para el trabajo", "Memes de trabalho",
              "Mèmes au travail", "仕事のミーム", "직장인 밈"),
            L("For muted calls, tiny edits and late-night messages.", "开会没开麦，改稿到半夜，或者周一还没醒。",
              "Para videollamadas en silencio y cambios de última hora.", "Para o microfone no mudo e ajustes de última hora.",
              "Micro coupé ou retouche de dernière minute ?", "会議のミュートや深夜の修正に。", "음소거 회의부터 야근까지."),
            ((SIGNAL, ("mute", "monday")), (NIGHT, ("handoff", "late")), (PIXEL_WORK, ("meeting", "deadline")), (ORBIT, ("tabs",)))),
        "animated": (
            L("Animated meme templates", "动图模板", "Plantillas de memes animados", "Modelos de memes animados",
              "Modèles de mèmes animés", "動くミーム素材", "움짤 템플릿"),
            L("Start with a caption, edit all six frames together or one at a time, then export a GIF.",
              "选一句开场，六帧可以一起换字，也能逐帧修改，再导出 GIF。",
              "Edita los seis fotogramas juntos o por separado y guarda el GIF.",
              "Edite os seis quadros juntos ou um por vez e salve o GIF.",
              "Modifiez les six images ensemble ou séparément et exportez le GIF.",
              "6コマをまとめて、または1コマずつ編集してGIFで保存。", "여섯 프레임을 함께 또는 하나씩 편집하고 GIF로 저장하세요."),
            ((PIXEL_WORK, ("laugh", "serious", "go-on")),)),
    }


def day_rows(issue, rows):
    """从完整公开周刊按日期拆分，保持跨频道去重和同分并列。"""
    if issue["kind"] != "weekly":
        return []
    events = defaultdict(list)
    for row in rows:
        for event in row["events"]:
            events[event["day"], row["slug"]].append(event)
    series = []
    for offset in range(7):
        stamp = (date.fromisoformat(issue["end"]) - timedelta(days=offset)).isoformat()
        entries = [{"slug": slug, "events": values, "count": len(values)}
                   for (day, slug), values in events.items() if day == stamp]
        entries.sort(key=lambda item: (-item["count"], item["slug"]))
        for i, item in enumerate(entries):
            prior = entries[i-1] if i else None
            item["rank"] = prior["rank"] if prior and prior["count"] == item["count"] else i+1
        lists = sum(key.endswith("/"+stamp) for key in issue["pages"])
        series.append(dict(date=stamp, observed=lists, rows=entries))
    return series
