"""Offline, bilingual acting and wardrobe proposals for the Narcissuu preset."""
import re
import unicodedata
from collections import Counter


# Studio wardrobe thumbnails distinguish the actual uniforms from other Idol Road
# outfits. The number encodes the character, but the series itself is not a uniform.
IDOL_ROAD_SCHOOL = frozenset({1, 2, 3, 5, 6, 8, 10, 11, 14, 15, 17, 19, 20, 22, 23, 24})
IDOL_ROAD_CASUAL = frozenset({4, 7, 9, 13, 16, 18, 21, 25, 26, 27, 28})
ADULT_IDOLS = frozenset({'kogane', 'yuika', 'natsuha', 'chiyuki', 'fuyuko', 'mikoto', 'luca'})
# Hana has graduated, while Kaho is still in primary school. Neither uses a
# secondary-school uniform. Rinze's ordinary kimono takes priority over schoolwear.
SECONDARY_SCHOOL_IDOLS = IDOL_ROAD_SCHOOL | {12, 21, 28}
VISUAL_OUTFIT_KINDS = {
    'stand/1040110010': 'beach',  # Juri: sun visor and knotted crop top
    'stand/1030190040': 'beach',  # Mei: straw hat, crop top and denim shorts
    'stand/1030130010': 'statement',  # Natsuha: wide-brimmed hat and leopard scarf
    'stand/1030150010': 'home',  # Tenka: hooded character blanket
    'stand/1030230010': 'beach',
    'stand/1030240010': 'beach',
    'stand/3000090370': 'costume',  # Kaho: decorated sailor costume
    'stand/3000120280': 'costume',  # Rinze: cafe service uniform
    'stand/3000210170': 'costume',  # Madoka: Love Rabbits costume
    'stand/3000210370': 'costume',  # Madoka: lab coat and gloves
    'stand/3000280370': 'school',  # Haruki: navy sailor top and pleated skirt
    'stand/1030090010': 'casual',  # Kaho: varsity jacket and denim overalls
    'stand/1030110010': 'casual',  # Juri: denim jacket and patterned top
    'stand/1030190010': 'casual',  # Mei: denim jacket and leopard skirt
    'stand/3000150330': 'casual',  # Tenka: orange polo and jeans
}
DAYWEAR_OVERRIDES = {
    'kaho': 'stand/1030090010',
    'juri': 'stand/1030110010',
    'natsuha': 'stand/1940130010',
    'tenka': 'stand/3000150330',
    'mei': 'stand/1030190010',
}
DAYWEAR_EXCLUSIONS = {
    'beach': r'泳[装衣]|比基尼|沙[滩灘]|冲浪服|水着|ビキニ|ビーチ(?:ウェア|衣装)|'
             r'(?:遮[阳陽]帽|草帽).{0,24}露[脐臍]|露[脐臍].{0,24}(?:遮[阳陽]帽|草帽)|'
             r'(?:リフレッシュ|ファウンテン|ホッテスト|ディライト|フリスキー|リメンバー)サマー|'
             r'(?:swim|beach)wear|swimsuit|bikini',
    'holiday': r'万圣节|萬聖節|圣诞|聖誕|ハロウィン|クリスマス|サンタ(?:服|衣装|コス)|'
               r'ミ[ッツ]ド?ナイトモンスター|春、祀り子|halloween|christmas',
    'costume': r'兔女郎|女仆|女僕|婚[纱紗]|[礼禮]服|ライブ衣装|ステージ衣装|演出服|打歌服|'
               r'舞[台臺](?:服|装|裝|裙|套装)|stage costume|'
               r'花嫁|ウェディングドレス|メイド服|バニーガール|'
               r'喫茶くらいまっくす制服|ラブラフラビッツ|ファンシーフリーナーシング',
}
OUTFIT_PATTERNS = {
    'silhouette': r'silhouette|剪影|シルエット',
    'staff': r'事[务務][员員]制服|職員制服|スタッフ制服|staff uniform',
    'stage': r'演出服|舞[台臺]服|打歌服|ステージ衣装|ライブ衣装|stage costume',
    'home': r'睡衣|家居服|居家服|パジャマ|プライベートドレスダウン|ルームウェア|sleepwear',
    'kimono': r'和服|浴衣|振袖|着物|kimono|yukata',
    'school': r'校服|水手(?:领校服|服)|セーラー服|学生服|スクール(?:制服|ユニフォーム)|school uniform',
    'casual': r'私服|[常便]服|休[闲閒]|t恤|tシャツ|日常[连連]衣裙|casual',
}


def classify_outfit(value, names=()):
    """Use known outfit metadata first, then explicit garment descriptions."""
    outfit = unicodedata.normalize('NFKC', str(value or '')).strip().casefold()
    if outfit.startswith('stand_costume/'):
        return 'stage'
    if outfit == 'stand/2040910010':  # Hazuki's standard staff vest and jacket
        return 'staff'
    road = re.fullmatch(r'(?:stand/)?194(\d{3})0010', outfit)
    if road:
        idol = int(road[1])
        if idol in IDOL_ROAD_SCHOOL:
            return 'school'
        if idol in IDOL_ROAD_CASUAL:
            return 'casual'
        if idol == 12:
            return 'kimono'
    for name in (outfit, *names):
        text = unicodedata.normalize('NFKC', str(name or '')).strip().casefold()
        for category, pattern in OUTFIT_PATTERNS.items():
            if text == category or re.search(pattern, text):
                return category
        if 'エモーショナルユニフォーム' in text or '情感制服' in text:
            return 'school'
        if re.search(r'制服', text):
            return 'school'
    return None


def wardrobe_v2(character, options, office, context):
    """Return an available outfit ID using the local roster and reviewed defaults."""
    who, idol = character['id'], character['idolId']
    options = {item['id']: item for item in options
               if item.get('idolId') == idol and item.get('available')}
    default = character.get('defaultOutfit')
    normal = office.get(who, {}).get('office')
    road = f'stand/194{idol:03}0010'
    order = tuple(dict.fromkeys((DAYWEAR_OVERRIDES.get(who), normal, default, road, *sorted(options))))
    kinds = {key: _wardrobe_kind(item) for key, item in options.items()}
    if context in {'office', 'casual', 'school'}:
        student = idol in SECONDARY_SCHOOL_IDOLS
        preferred = []
        if who == 'hazuki':
            preferred.append('staff')
        if who == 'rinze':
            preferred.append('kimono')
        if student and context != 'casual':
            preferred.append('school')
        preferred.append('casual')
        if student and context == 'casual':
            preferred.append('school')
        # The local office list was visually reviewed. Known hazards above still
        # win when its metadata conflicts with the garment.
        if normal in options and kinds[normal] is None:
            kinds[normal] = 'casual'
        for kind in preferred:
            prefer_road = kind == 'school' or context == 'school' and kind == 'casual' and who != 'kaho'
            candidates = (road, *order) if prefer_road else order
            if match := next((key for key in candidates if kinds.get(key) == kind), None):
                return match
        return None
    order = (road, normal, default, *sorted(options)) if who == 'natsuha' else (normal, default, *sorted(options))
    if context in OUTFIT_PATTERNS:
        if match := next((key for key in (road, *order) if kinds.get(key) == context), None):
            return match
    return next((key for key in order if key in options), default)


def _wardrobe_kind(item):
    key = item['id']
    if key in VISUAL_OUTFIT_KINDS:
        return VISUAL_OUTFIT_KINDS[key]
    if key.startswith('stand_costume/') or item.get('category') == 'stand_costume':
        return 'stage'
    names = tuple(item.get(field) for field in ('name', 'nameZh', 'description', 'descriptionZh'))
    text = ' '.join(unicodedata.normalize('NFKC', str(value or '')).casefold() for value in names)
    for category, pattern in DAYWEAR_EXCLUSIONS.items():
        if re.search(pattern, text):
            return category
    # Reviewed Idol Road categories take precedence over machine descriptions.
    if kind := classify_outfit(key):
        return kind
    kind = classify_outfit(key, names)
    if kind == 'school' and not re.search(OUTFIT_PATTERNS['school'], text):
        return 'costume'  # generic/event uniforms are insufficient for schoolwear
    return kind


# N1a/N1b: embarrassment and reaction spikes can interrupt apparent affect.
# N2a/N2b: carry sustained affect over short beats, including silent answers.
SIGNALS = (
    ('shy', 4, r'恥ずかし|照れくさ|顔が赤|赤面|害羞|难为情|脸红|红着脸'),
    ('crying', 4, r'泣いちゃ|涙が止ま|泣きそう|うわあ+ん|泣かないで|哭出来|止不住.*眼泪|想哭|抽泣'),
    ('angry', 4, r'ふざけんな|ざけんな|許さない|黙れ|うるさい|バカ野郎|混蛋|闭嘴|不许|开什么玩笑|气死|可恶'),
    ('sad', 3, r'ごめん|すみません|申し訳|寂し[いく]|悲し[いく]|辛い|つらい|さよなら|失恋|諦め|会えなく|'
                r'对不起|抱歉|难过|寂寞|舍不得|遗憾|后悔|心碎|伤心|再见|放弃|没办法了|再也见不到'),
    ('surprised', 3, r'まさか|なんだって|そんな[！？!?]|うそ[！？!?]|嘘[！？!?]|'
                      r'(?:^|[。…\s])(?:えっ|ええっ|はっ|なっ|ぴゃっ)[！!？?…\s]*|不会吧|居然|怎么会|天哪|什么[！？!?]{2}'),
    ('happy', 3, r'ふふ[っふ]?|あはは|えへへ|やった|嬉し[いく]|楽し[いく]|よかった|幸せ|'
                  r'哈哈|嘿嘿|呵呵|嘻嘻|好开心|真开心|太好了|幸福|♪|♫'),
    ('thinking', 2, r'どうしよう|心配|不安|なるほど|わからない|そういうこと|(?:^|\s)(?:うーん|んー)|'
                     r'担心|怎么办|怎么回事|不明白|原来如此|究竟|到底|认真想'),
    ('warm', 2, r'ありがとう|おめでとう|大切|大好き|よく頑張|安心して|お疲れ|'
                 r'谢谢|恭喜|辛苦了|别担心|喜欢你|最喜欢|没事的|放心|祝福|温柔'),
)
THEMES = (
    ('sad', r'告白被拒|告白.*拒絶|失恋|心碎|催泪|分手|告别|さよなら|悲伤|[忧憂]伤'),
    ('thinking', r'吃醋|嫉妬|ヤキモチ|悬疑|紧张|修罗场'),
    ('warm', r'新婚|释然|重逢|温馨|和解|治愈'),
    ('happy', r'闹剧|吐槽|喜剧|乌龙|搞笑'),
)
TURN = re.compile(r'^(?:[\s.…。、，,「（(]*)(?:でも|だけど|けれど|ところが|実は|しかし|'
                  r'可是|不过|但是|然而|其实|话说回来|等一下)')
ELLIPSIS = re.compile(r'…|\.{3,}')
SILENT = re.compile(r'^[…\.\s　。―—]*$')
STUTTER = re.compile(r'(?:^|[。…\s「])([^\W\d_])\s*[、,，…]+\s*\1')
SEPARATION = re.compile(r'さよなら|もう会え|お別れ|会えなく|失恋|諦め|いなくな|'
                        r'告别|离开|分手|再也见不到|不再见|失恋|舍不得|放弃')
COURTESY = re.compile(r'お幸せに|幸せになって|おめでとう|祝福|祝你.*幸福|恭喜')
# F11: 关切询问、轻度嗔怪数落与克制礼貌问候三类细化信号（带开关 refinedActingSignals）
CONCERN_INQUIRY = re.compile(
    r'どうした(?:んですか|の|んだ|んです)|大丈夫(?:ですか|か|？|\?)|具合(?:が|悪)|顔色が|'
    r'怎么(?:了|啦)|没事吧|不要紧吧|还好吗|不舒服'
)
STRONG_SURPRISE_ONLY = re.compile(
    r'まさか|なんだって|そんな[！？!?]|うそ[！？!?]|嘘[！？!?]|'
    r'不会吧|居然|怎么会|天哪|什么[！？!?]{2}|!\?|\?!|!{2,}|\?{2,}'
)
REPROACH_CARE = re.compile(
    r'(?:何時まで|いつまで).{0,8}(?:起き|働|残業|やっ)|'
    r'(?:朝飯|飯|ごはん|ご飯).{0,6}(?:食ってない|食べてない|抜い)|目が赤いぞ|'
    r'熬夜|熬到几点|早饭.{0,6}没吃|没吃.{0,6}早饭|(?:怎么|肯定)又(?:没吃|熬|忘|迟到)|'
    r'(?:^|[…\s])おい[、,\s]|(?:^|[…\s])(?:あんた|お前)[、,\s](?!.*(?:好き|大切|ありがとう|おめでとう))|'
    r'ぼさっと立って|别傻站着'
)
RESTRAINED_GREETING = re.compile(
    r'(?:おはよう(?:ございます)?|こんにちは|こんばんは|早安|早上好|午安|晚安|どうぞ[。．]?$|请用[。．]?$)'
)
GREETING_WARM_EXEMPT = re.compile(r'ありがとう|おめでとう|大切|大好き|祝福|恭喜|谢谢|喜欢你')
DELIVERY = {
    'calm': ('calm', 'calm', 'face_wait'),
    'thinking': ('thinking', 'worried', 'face_serious'),
    'sad': ('sad', 'sad', 'face_sad'),
    'crying': ('sad', 'crying', 'face_cry'),
    'shy': ('shy', 'embarrassed', 'face_shy'),
    'angry': ('angry', 'angry', 'face_anger'),
    'surprised': ('surprised', 'surprised', 'face_surp'),
    'happy': ('happy', 'happy', 'face_smile1'),
    'warm': ('happy', 'relaxed', 'face_smile'),
}


def line_texts(line):
    return tuple(unicodedata.normalize('NFKC', str(line.get(key) or '')).strip()
                 for key in ('text', 'translation'))


def _is_restrained_greeting(texts, weights):
    if not any(RESTRAINED_GREETING.search(t) for t in texts):
        return False
    if any(weights[k] for k in ('happy', 'shy', 'crying', 'angry', 'sad', 'surprised')):
        return False
    if any(GREETING_WARM_EXEMPT.search(t) for t in texts):
        return False
    return True


def _signals(texts, *, refined=True):
    weights = Counter()
    reasons = {}
    for mood, strength, pattern in SIGNALS:
        if match := next((m for text in texts if (m := re.search(pattern, text))), None):
            weights[mood] = strength
            reasons[mood] = match[0]
    if any(re.search(r'!\?|\?!|!{2,}|\?{2,}|っ!|ッ!', t) for t in texts):
        weights['surprised'] += 1
        reasons.setdefault('surprised', '惊叹标点')
    if any(re.search(r'[~〜♪♫]', t) for t in texts):
        weights['happy'] += 1
        reasons.setdefault('happy', '轻快拖音')
    if any(STUTTER.search(t) for t in texts):
        weights['shy'] += 2
        reasons.setdefault('shy', '结巴')
    if any(ELLIPSIS.search(t) for t in texts):
        if weights['sad']:
            weights['sad'] += 1
        else:
            weights['thinking'] += 1
            reasons.setdefault('thinking', '犹豫留白')
    if refined:
        if any(CONCERN_INQUIRY.search(t) for t in texts):
            if weights['surprised'] and not any(STRONG_SURPRISE_ONLY.search(t) for t in texts):
                weights.pop('surprised', None)
                reasons.pop('surprised', None)
                weights['sad'] = max(weights['sad'], 3)
                reasons['sad'] = '关切询问'
            elif not any(weights[k] >= 3 for k in ('shy', 'crying', 'angry', 'sad', 'surprised', 'happy')):
                weights['thinking'] = max(weights['thinking'], 2)
                reasons['thinking'] = '关切询问'
        if any(REPROACH_CARE.search(t) for t in texts) and not any(
                weights[k] for k in ('shy', 'crying', 'happy')):
            weights['angry'] = max(weights['angry'], 3)
            reasons['angry'] = '嗔怪数落'
        if _is_restrained_greeting(texts, weights):
            weights.pop('warm', None)
            reasons.pop('warm', None)
            if reasons.get('thinking') == '犹豫留白':
                weights.pop('thinking', None)
                reasons.pop('thinking', None)
    return weights, reasons


def _theme(source, keys):
    text = ' '.join(str(source.get(k) or '') for k in keys)
    return next((mood for mood, pattern in THEMES if re.search(pattern, text)), None)


def ensemble_theme(project):
    """Detect an explicit theme or a repeated bittersweet premise across solo blocks."""
    explicit = _theme(project, ('title', 'theme', 'stagingNotes'))
    if explicit or project.get('format') != 'ensemble28':
        return explicit
    blocks = [scene['lines'] for scene in project.get('scenes', ()) if scene.get('lines')]
    bittersweet = 0
    for block in blocks:
        texts = [line_texts(line) for line in block]
        if (any(SEPARATION.search(t) for pair in texts for t in pair) or
                sum(any(COURTESY.search(t) and ELLIPSIS.search(t) for t in pair) for pair in texts) >= 2):
            bittersweet += 1
    return 'sad' if bittersweet >= 2 and bittersweet * 2 >= len(blocks) else None


def infer_project_acting(project, *, refined_signals=None):
    """Propose per-line emotion, voice style and standard Spine face without mutation."""
    project_theme = ensemble_theme(project)
    ensemble = project.get('format') == 'ensemble28'
    refined = (project.get('performancePlugin', {}).get('refinedActingSignals', True)
               if refined_signals is None else bool(refined_signals))
    output = {}
    for scene in project.get('scenes', ()):
        theme = _theme(scene, ('name', 'theme', 'mood', 'stagingNotes')) or project_theme
        lines = scene.get('lines', ())
        texts = [line_texts(line) for line in lines]
        cues = [_signals(pair, refined=refined) for pair in texts]
        last = {}
        for i, line in enumerate(lines):
            words = texts[i]
            who = line.get('speaker')
            evidence, reasons = cues[i]
            weights = evidence.copy()
            if scene.get('titleLine') or line.get('titleLine') or who in {'narrator', '旁白'}:
                mood, reason, confidence = 'calm', '片头或叙述', .95
            elif refined and not evidence and _is_restrained_greeting(words, evidence):
                mood, reason, confidence = 'calm', '克制问候', .72
            else:
                turn = any(TURN.search(t) for t in words)
                silent = all(SILENT.fullmatch(t) for t in words)
                previous = last.get(who)
                if turn:
                    last.clear()
                elif previous and i - previous[0] <= 2:
                    previous_mood = previous[1]
                    weights[previous_mood] += 1 if evidence else 2
                    reasons = {previous_mood: '同一说话人的近邻情绪', **reasons}
                if theme and not turn:
                    weights[theme] += 2 if ensemble and theme == 'sad' else 1
                    reasons = {theme: '场景或篇章基调', **reasons}
                # A quiet reply can preview the following turn by the same idol.
                if silent and i + 1 < len(lines) and lines[i + 1].get('speaker') == who:
                    following = cues[i + 1][0].most_common(1)
                    if following and following[0][1] >= 3 and following[0][0] != 'warm':
                        mood = following[0][0]
                        weights[mood] += 2
                        reasons[mood] = '沉默后的同人反应'
                # A soft, punctuated courtesy in a farewell can carry sorrow.
                if theme == 'sad' and any(ELLIPSIS.search(t) for t in words) and weights['warm']:
                    weights['sad'] += 2
                    reasons.setdefault('sad', '告别基调下的留白')
                ranked = weights.most_common(2)
                if not ranked or ranked[0][1] < 2:
                    mood, reason, confidence = 'calm', '平叙或线索不足', .5
                else:
                    mood, points = ranked[0]
                    margin = points - (ranked[1][1] if len(ranked) > 1 else 0)
                    reason = reasons[mood]
                    confidence = round(min(.97, .46 + .08 * points + .035 * margin), 2)
                if evidence[mood] >= 2 and mood not in {'surprised', 'crying'}:
                    last[who] = i, mood
            emotion, style, face = DELIVERY[mood]
            output[line['id']] = dict(emotion=emotion, voiceStyle=style, face=face,
                                      reason=reason, confidence=confidence)
    return output
