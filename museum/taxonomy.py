"""跨文化使用场景、情绪与专题馆藏。标签仅用于发现，不表示角色之间存在衍生关系。"""
from . import LOCALES


def words(value):
    """严格校验英中西葡法日韩七语顺序。"""
    return dict(zip(LOCALES, value.split('|'), strict=True))


def group(label, tags, members):
    """用永久标识关联经编辑核对的作品，兼容多个情绪和场景。"""
    return dict(title=words(label), tags=tags.split(), members=members.split())


TOPICS = {
    "emotions": {
        "laughter": group("Can't stop laughing|笑到停不下来|Ataque de risa|Rindo sem parar|Fou rire|笑いが止まらない|빵 터졌을 때",
                          "开心 好笑 哈哈 笑死 狂笑 喜悦 搞笑 喜剧 lol lmao funny laugh rire 笑 ㅋㅋ",
                          "milk-frog-belly-laugh nai-wa-belly-laugh yoda-seagulls-stop-it-now milk-frog-open-palm"),
        "disbelief": group("In disbelief|难以置信|Incredulidad|Incredulidade|Incrédulité|信じられない|믿을 수 없어",
                            "惊讶 怀疑 无语 真的吗 不可能 不敢相信 震惊 反转 拒绝 no surprised shocked awkward what",
                            "milk-frog-side-eye vader-nooooo vader-i-am-your-father"),
        "sarcasm": group("Side-eye|阴阳怪气|De reojo|Olhar de lado|De travers|冷たい視線|곁눈질",
                          "怀疑 敷衍 冷笑 嘴硬 尴尬 嫌弃 无语 呵呵 好的 翻白眼 sarcastic irony sarcasm skeptical",
                          "milk-frog-side-eye vader-lack-of-faith yoda-speak"),
        "quiet": group("After midnight|深夜独处|Después de medianoche|Depois da meia-noite|Après minuit|真夜中に|자정이 지나면",
                       "安静 治愈 想念 睡不着 孤独 夜晚 晚安 梦 quiet miss night calm alone",
                       "signal-moth-night-post milk-frog-starry-night signal-moth-lost-frequency"),
    },
    "situations": {
        "work-chat": group("Work chat|打工人的群聊|Chat del trabajo|Grupo do trabalho|Au bureau|仕事のチャット|업무 단체 채팅",
                           "领导 老板 开会 加班 忙 工作 同事 群里 消息 周一 boss office meetings work overtime",
                           "milk-frog-side-eye distracted-boyfriend-recruitment vader-nooooo milk-frog-open-palm"),
        "hard-choices": group("A tough choice|又想换个选择|Una decisión difícil|Escolha difícil|Un choix difficile|迷ったとき|고민될 때",
                              "纠结 选择 分心 三心二意 诱惑 喜新厌旧 抉择 decide choice distraction",
                              "distracted-boyfriend-prog-pop distracted-boyfriend-capitalism-socialism yoda-there-is-another"),
        "awkward-reply": group("No words|不知道怎么回|Sin palabras|Sem palavras|Sans voix|返事に困る|할 말이 없을 때",
                               "回复 已读不回 不想回 尴尬 冷场 不知道说什么 沉默 无语 awkward reply silent",
                               "milk-frog-side-eye yoda-speak signal-moth-lost-frequency"),
        "breaking-news": group("Plot twist|剧情反转|Giro inesperado|Reviravolta|Coup de théâtre|まさかの展開|반전",
                               "真相 惊天 爆料 宣布 反转 八卦 plot twist reveal",
                               "vader-i-am-your-father yoda-there-is-another vader-nooooo")
    },
    "collections": {
        "milk-frog": group("The yellow family|奶蛙家族|La familia amarilla|A família amarela|La famille jaune|黄色い仲間|노란 가족",
                            "黄色抽象宇宙 奶蛙", "milky-frog milk-dragon milk-egg nai-wa-codex-pet"),
        "galaxy": group("A galaxy of quotes|银河金句|Una galaxia de frases|Uma galáxia de frases|Répliques galactiques|銀河の名言|은하계 명대사",
                        "星球大战 星战 star wars", "darth-vader yoda grogu"),
        "mascots": group("Games mascots|赛场吉祥物|Mascotas de los Juegos|Mascotes dos Jogos|Mascottes des Jeux|大会マスコット|대회 마스코트",
                         "全运会 吉祥物 大湾区 海豚", "da-wan-ji xiyangyang-games-mascot lerongrong-games-mascot"),
        "goat-village": group("Goat Village|羊村伙伴|Aldea de Cabras|Vila das Cabras|Village des chèvres|ヒツジ村|양 마을",
                              "喜羊羊与灰太狼 动画", "pleasant-goat wolffy paddi tibbie"),
        "screen": group("From the screen|从银幕到聊天框|De la pantalla al chat|Da tela ao chat|De l’écran au chat|スクリーンからチャットへ|스크린에서 채팅으로",
                        "电影 动画 影视", "q1750634 q429403 q719748 q430178 q2281"),
        "pixel": group("Pixel culture|像素文化|Cultura píxel|Cultura pixel|Culture pixel|ピクセル文化|픽셀 문화",
                       "像素 动图 gif", "party-parrot nai-wa-codex-pet"),
    }
}

LABELS = {key: words(value) for key, value in {
    "explore":"Explore|探索|Explorar|Explorar|Explorer|発見|탐색",
    "emotions":"Mood|心情|Ánimo|Humor|Humeur|気分|기분",
    "situations":"Occasions|聊天场景|Situaciones|Situações|Situations|シーン|상황",
    "collections":"Exhibitions|专题馆|Exposiciones|Exposições|Expositions|特集展|기획전",
    "universe":"Connections|图谱|Conexiones|Conexões|Liens|相関図|관계도",
    "creators":"Creators|创作者|Creadores|Criadores|Créateurs|作者|창작자",
    "developers":"Developers|开发者|Desarrolladores|Desenvolvedores|Développeurs|開発者|개발자",
    "saved":"Saved|收藏|Guardados|Salvos|Favoris|保存済み|저장됨",
    "works":"Memes|表情与作品|Memes|Memes|Mèmes|ミーム|밈",
    "wiki":"Characters|角色图鉴|Personajes|Personagens|Personnages|キャラクター|캐릭터",
    "templates":"Templates|表情包模板|Plantillas|Modelos|Modèles|テンプレート|템플릿",
    "local":"Saved on this device|收藏保存在这台设备上|Guardado en este dispositivo|Salvo neste dispositivo|Enregistré sur cet appareil|この端末に保存|이 기기에 저장",
    "image":"Find by image|以图搜图|Buscar por imagen|Buscar por imagem|Recherche par image|画像検索|이미지 검색",
    "similar":"Visually similar · processed on your device|相似画面 · 搜索图片仅在本机处理|Similares · búsqueda local|Semelhantes · busca local|Similaires · recherche locale|似た画像 · 端末内で処理|비슷한 이미지 · 기기에서 처리",
    "search":"Character, mood or quote|搜角色、心情或台词|Personaje, emoción o frase|Personagem, emoção ou frase|Personnage, humeur ou phrase|キャラクター・気分・セリフ|캐릭터, 기분, 대사",
    "remix":"Remix|做同款|Remezclar|Remixar|Remixer|リミックス|리믹스",
    "share":"Share|分享|Compartir|Compartilhar|Partager|共有|공유",
    "copied":"Copied|已复制|Copiado|Copiado|Copié|コピーしました|복사됨",
    "more":"All|全部|Todo|Tudo|Tout|すべて|전체",
    "gallery":"Gallery|图集|Galería|Galeria|Galerie|ギャラリー|갤러리",
    "design":"Design|设计档案|Diseño|Design|Design|デザイン|디자인",
    "versions":"Editions|版本|Versiones|Versões|Versions|バージョン|버전",
    "history":"Timeline|时间线|Cronología|Cronologia|Chronologie|年表|연표",
    "related":"Related|关联|Relacionado|Relacionado|Liens|関連|연관",
    "sources":"Sources|出处|Fuentes|Fontes|Sources|出典|출처",
    "profile":"View record|角色主页|Ver ficha|Ver ficha|Voir la fiche|詳細|상세 정보",
    "manual":"Browse|浏览|Explorar|Explorar|Parcourir|見る|둘러보기",
    "zoom":"Zoom|缩放|Zoom|Zoom|Zoom|ズーム|확대",
    "model":"Model room|模型展厅|Modelos|Modelos|Modèles|モデル展示|모델 전시",
    "reset":"Reset|重置|Restablecer|Redefinir|Réinitialiser|リセット|초기화",
    "next":"Next|下一页|Siguiente|Seguinte|Suivant|次へ|다음",
    "empty":"No match yet|暂未找到匹配内容|Sin coincidencias|Sem resultados|Aucun résultat|見つかりません|결과 없음",
    "open":"Open|展开|Abrir|Abrir|Ouvrir|開く|열기",
    "all":"All|全部|Todo|Tudo|Tout|すべて|전체",
    "visualerror":"Try a JPEG, PNG or WebP image under 8 MB|请选 8 MB 以内的 JPG、PNG 或 WebP 图片|Usa JPG, PNG o WebP de menos de 8 MB|Use JPG, PNG ou WebP até 8 MB|JPG, PNG ou WebP de moins de 8 Mo|8 MB 以内の JPG・PNG・WebP|8 MB 이하 JPG, PNG, WebP"
}.items()}
