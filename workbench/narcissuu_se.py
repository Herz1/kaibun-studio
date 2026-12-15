"""基于 N3 §4 实证语法的 Narcissuu 轻量合规音效（SE）规划器。

核心原则（全部源自学习集 N3 §4 听辨实证，严禁针对特定样本硬编码）：
1. 极度克制、物理动线优先：剧情篇默认上限 1.5 次/分（N3 §4.3 实听常规 0.6–1.5 次/分；
   `reference-sound-analysis.md` 证实自动瞬态检测误检率高达 46.7%–96.7%，宁缺毋滥）；
2. 剧情篇专属转场提示：大场次切换气泡音锚在标题后静音隙与转场起点，绝不锚新场首句起音；
3. 28 人合集默认零转场音：严守 N3 §4.2 铁律，除非显式开启 allow_ensemble_finale 且处于末场爆点，否则返回空；
4. 全部音效必须来自本机 `studio/library/sounds.json` 且本地文件真实存在，绝不发起网络请求。
"""
from __future__ import annotations

import copy
import re
from pathlib import Path

import core
import music

# 参考统计上限（N3 §4.3 剧情篇常规 0.6–1.5 次/分；F11 放宽至 1.8 次/分防后段物理动线被裁，硬上限 2.0 且冲击音 ≤3 次/片）
REFERENCE_SE_PER_MINUTE_CAP = 1.8
REFERENCE_SE_PER_MINUTE_HARD_CAP = 2.0
MAX_IMPACT_PER_PROJECT = 3

# 语义触发规则：(category, 首选 soundId 列表, 正则, offset, volume, maxSeconds, 说明)
# 优先级按列表顺序匹配，同一句最多触发 1 条，避免杂音叠打。
PHYSICAL_RULES: tuple[tuple[str, tuple[str, ...], re.Pattern[str], float, float, float, str], ...] = (
    (
        'door_slam',
        ('ks-doorslam', 'game-se-0113'),
        re.compile(r'バンッ|ガラッ|勢いよく.{0,4}開|ドアを.{0,4}(?:閉め|蹴|叩きつけ)|猛推门|摔门|冲进门'),
        0.0, 0.34, 1.4, '剧烈推门/摔门物理动线',
    ),
    (
        'door_knock',
        ('game-se-0108', 'ks-doorknock', 'ks-doorknock2'),
        re.compile(r'コンコン|トントン|ノック|敲门'),
        -0.45, 0.30, 1.4, '敲门提示',
    ),
    (
        'door_open',
        ('game-se-0113', 'ks-dooropen', 'ks-doorclose'),
        re.compile(r'(?:ドア|扉|戸)を(?:開け|閉め|閉じ)|推门|开门|关门'),
        0.0, 0.26, 1.5, '常规开关门动线',
    ),
    (
        'phone_ring',
        ('ks-cellphone', 'ks-phone'),
        re.compile(r'着信|電話が鳴|プルル|来电|电话铃'),
        0.0, 0.28, 1.6, '来电铃声/接听提示',
    ),
    (
        'run_steps',
        ('game-se-0118', 'game-se-0247', 'game-se-0329', 'ks-emirunning'),
        re.compile(r'走って|駆け込|走り出|ダッシュ|逃げる|狂奔|跑过来|跑出去|逃跑'),
        0.0, 0.28, 1.8, '急促跑动脚步',
    ),
    (
        'paper',
        ('game-se-0100', 'ks-paper', 'ks-paperruffling'),
        re.compile(
            r'(?:書類|紙|メモ|封筒|台本|説明書|手紙|チラシ|資料)を.{0,6}(?:開|めく|渡|広)|'
            r'(?:目安表|アンケート用紙|説明書|仕様書|パンフレット).{0,10}(?:書かれ|見|読|渡)|'
            r'翻页|展开.{0,5}(?:说明|文件|纸|信|表)|'
            r'(?:说明书|对照表|反馈表|问卷|表格|清单).{0,8}(?:写着|看看|递|拿)|'
            r'递出.{0,5}(?:信|资料|文件|表|纸)'
        ),
        -0.50, 0.25, 1.2, '纸张/文件/说明表翻动',
    ),
    (
        'drop_fall',
        ('ks-dropstuff', 'ks-wumph', 'lab-drum-japanese1'),
        re.compile(r'ドスン|ガタン|落とし|転ん|倒れ|滑落|摔倒|跌倒|掉在地上'),
        0.0, 0.34, 1.5, '物品掉落或摔倒冲击',
    ),
    (
        'idea_pop',
        ('lab-levelup1', 'oto-question'),
        re.compile(r'ピコーン|ひらめい|閃い|全明白了|霊感|灵光一闪|全部分かった'),
        0.0, 0.28, 1.2, '灵光一闪/顿悟提示',
    ),
    (
        'door_open',
        ('game-se-0113', 'ks-dooropen'),
        re.compile(r'(?:どうぞ.{0,3}入|入って(?:くれ|ください|いい)|入れ[。!！]?$|进来吧)'),
        0.08, 0.26, 1.2, '应声后开门',
    ),
    (
        'device',
        ('ks-hollowclick', 'game-se-0220'),
        re.compile(r'先戴.{0,6}试试|(?:メガネ|眼鏡)を.{0,7}かけてみ|(?:取下|摘下).{0,4}眼镜'),
        0.06, 0.22, 0.55, '小道具动作落在说完后',
    ),
    (
        'other',
        ('ks-teacup',),
        re.compile(r'(?:茶|お茶).{0,22}(?:请用|どうぞ)|(?:端起|放下).{0,4}茶杯'),
        0.06, 0.23, 0.85, '奉茶落杯',
    ),
    (
        'other',
        ('ks-rustling', 'game-se-0220', 'game-se-0100'),
        re.compile(
            r'これ(?:食っとけ|食べて|どうぞ|あげる|持って|受け取)|'
            r'(?:朝飯|弁当|お弁当|お菓子|袋|差し入れ|飲み物|ペットボトル).{0,14}(?:渡|食っとけ|どうぞ|取ってお|買ってきた|作ってきた)|'
            r'(?:递给|塞给|拿给|留给).{0,8}(?:早饭|便当|点心|零食|袋子|包裹|饮料|东西)|'
            r'(?:早饭|便当|点心|零食).{0,10}(?:先吃了|吃了吧|拿去吃)'
        ),
        0.06, 0.22, 0.95, '递物/放置袋装物件',
    ),
)

TRANSITION_CANDIDATES: tuple[str, ...] = ('oto-soft-motion', 'game-se-0327')
LIGHT_DOOR_CANDIDATES: tuple[str, ...] = ('game-se-0113', 'ks-dooropen')
SHOCK_IMPACT_CANDIDATES: tuple[str, ...] = ('lab-drum-japanese1', 'lab-jean1', 'ks-wumph')
MAJOR_TRANSITIONS = {'rainbow_wipe', 'slide_push', 'clock_interlude', 'fade_black', 'blackout'}
DOOR_APPROACH = re.compile(r'[？?]\s*$')
DOOR_INVITE = re.compile(r'(?:どうぞ.{0,3}入|入って(?:くれ|ください|いい)|入れ[。!！]?$|进来吧)')

# 新角色首次进场轻开门声：仅在室内场景且台词含明确进门/报到/入室招呼语义时触发
INDOOR_SCENE = re.compile(r'事务所|事務所|社长室|会议|会議|大厅|客厅|房间|部屋|教室|办公|オフィス|店|咖啡|カフェ|練習室|レッスン室|室内')
OUTDOOR_SCENE = re.compile(r'室外|屋外|公园|公園|街道|駅前|车站|駅|天台|屋顶|屋上|海边|海辺|沙滩|操场|广场|森林|夜空|夕阳|路上')
ENTRY_EXPLICIT = re.compile(
    r'お邪魔します|失礼します|ただいま|打扰了|我回来了|'
    r'遅れて(?:すま|すみま|ごめん)|遅くなっ(?:て|た)|'
    r'(?:抱歉|不好意思|对不起).{0,6}(?:来晚了|迟到了)|来晚了|迟到了'
)
ENTRY_MORNING = re.compile(r'おはよう(?:ございます)?|早上好|早安')
# F11 收紧：句首/称呼后早安问候才视为入室，排除对在场同伴接茬寒暄（如「早上好，你来得好早呀」）
ENTRY_MORNING_LEAD = re.compile(
    r'^(?:[…\.\s　「（(]*)(?:(?:プロデューサー(?:さん|様)?|制作人(?:先生)?|社長|社长|みんな|皆さん|大家)[、，,\s]*)?'
    r'(?:おはよう(?:ございます)?|早上好|早安)'
)
MORNING_FORMAL_TARGET = re.compile(
    r'プロデューサー|制作人|社長|社长|みんな|皆さん|みなさん|大家|各位|'
    r'(?:おはようございます|早上好|早安)[！!~～。．…\s]*$'
)
MORNING_PEER_CHAT = re.compile(r'早いね|早呀|もう来てる|来得.{0,4}早|也在呀|在这儿呀|来てたんだ')
ENTRY_EXCLUDE = re.compile(r'もしもし|電話|着信|电话|来电|バイバイ|じゃあね|先走了|再见|おやすみ|晚安')

# 停乐后强震惊短冲击判定（严格排除普通反问句）
SHOCK_PUNCT = re.compile(r'[!?！？]{2,}|!\?|\?!')
SHOCK_EXCLAIM = re.compile(r'え[、,\s]*え+っ|えっ|はぁ|なっ|まさか|なんだって|うそ|嘘|啊[!?！？]|诶[!?！？]|啥[!?！？]|什么[!?！？]|不会吧|天哪')
SPEAKERLESS = {'', None, 'narrator', '旁白'}
DOOR_CATEGORIES = {'door_open', 'door_knock', 'door_slam'}
IMPACT_CATEGORIES = {'impact', 'idea_pop'}


def load_available_se(sounds: list[dict] | None = None) -> dict[str, dict]:
    """返回本机磁盘上真实存在音频文件的 sound-effects 映射 {id: row}。"""
    rows = sounds if sounds is not None else core.read_json(core.LIBRARY / 'sounds.json', [])
    available: dict[str, dict] = {}
    for row in rows:
        if row.get('category') != 'sound-effects':
            continue
        sid = row.get('id')
        url = row.get('url') or ''
        if not sid or not url:
            continue
        try:
            if core.asset_path(url).is_file():
                available[sid] = row
        except Exception:
            continue
    return available


def _pick_id(candidates: tuple[str, ...], available: dict[str, dict]) -> str | None:
    for cid in candidates:
        if cid in available:
            return cid
    return None


def _normalized_project(project: dict) -> dict:
    scenes = project.get('scenes', ())
    return {
        **project,
        'scenes': [
            dict(scene, transition={'type': scene['transition']})
            if isinstance(scene.get('transition'), str) else scene
            for scene in scenes
        ],
    }


def _estimate_minutes(project: dict) -> float:
    return core.timeline(_normalized_project(project))[1] / 60


def _line_post_gap(line: dict, entry_dur: float) -> float:
    speech = float(line.get('audioDuration') or max(0.0, entry_dur - float(line.get('postGap', 0) or 0)))
    return max(0.0, entry_dur - min(entry_dur, speech))


def _is_indoor_scene(scene: dict) -> bool:
    meta = ' '.join(
        str(scene.get(k) or '')
        for k in ('backgroundName', 'background', 'name', 'stagingNotes')
    )
    if not meta or OUTDOOR_SCENE.search(meta):
        return False
    return bool(INDOOR_SCENE.search(meta))


def _collect_stop_windows(project: dict, bgm_plan: dict | None = None) -> list[tuple[float, float]]:
    """提取全片非片头的显式停乐窗口 [(start, end), ...]，用于判定停乐后的强震惊短冲击。"""
    norm = _normalized_project(project)
    if bgm_plan and bgm_plan.get('scenes'):
        merged = copy.deepcopy(norm)
        for scene, patch in zip(merged['scenes'], bgm_plan['scenes']):
            for key in ('bgm', 'bgmId', 'musicMuted', 'musicCues', 'musicDrops'):
                if key in patch:
                    scene[key] = copy.deepcopy(patch[key])
        norm = merged
    windows: list[tuple[float, float]] = []
    has_bgm = any(
        s.get('bgm') or s.get('musicCues') or s.get('musicDrops')
        for s in norm.get('scenes', ())
    )
    if has_bgm:
        try:
            for ev in music.music_events(norm):
                if not ev.get('url') and ev['start'] > 0.5 and (ev['end'] - ev['start']) >= 1.5:
                    windows.append((float(ev['start']), float(ev['end'])))
        except Exception:
            pass
    if not windows:
        # 兜底：若工程仅有局部 musicDrops / stopBefore 而未设场景 bgm，直接从标注中提取停乐段
        entries, total = core.timeline(norm)
        by_id = {e['data']['id']: e for e in entries}
        for sp in core.scene_times(norm):
            sc = norm['scenes'][sp['scene']]
            for drop in sc.get('musicDrops', ()):
                ent = by_id.get(drop.get('lineId'))
                dur = float(drop.get('duration', drop.get('seconds', 0)) or 0)
                st = (ent['start'] if ent else sp['start']) + float(drop.get('offset', 0) or 0)
                if st > 0.5 and dur >= 1.5:
                    windows.append((st, min(total, st + dur)))
            for cue in sc.get('musicCues', ()):
                sb = float(cue.get('stopBefore', 0) or 0)
                if sb >= 1.5:
                    ent = by_id.get(cue.get('lineId'))
                    at = (ent['start'] + float(cue.get('offset', 0) or 0)) if ent else (sp['start'] + float(cue.get('at', 0) or 0))
                    st = max(0.0, at - sb)
                    if st > 0.5 and at - st >= 1.5:
                        windows.append((st, at))
    return sorted(windows)


def _is_shock_line(line: dict, combined: str) -> bool:
    """严格判定停乐关联的强震惊句，避免把普通反问或平静叙述误判成冲击。"""
    has_punct = bool(SHOCK_PUNCT.search(combined))
    explicit = bool(line.get('musicReveal') or line.get('highlight'))
    if not (has_punct or explicit):
        return False
    mood_shock = (
        line.get('emotion') in ('surprised', 'angry')
        or line.get('voiceStyle') in ('surprised', 'angry')
    )
    text_shock = bool(SHOCK_EXCLAIM.search(combined))
    if not (mood_shock or text_shock or explicit):
        return False
    ja = str(line.get('text') or '').strip()
    if not mood_shock and not explicit and len(ja) > 25:
        return False
    return True


def _is_entry_greeting(
    line: dict,
    combined: str,
    *,
    indoor: bool,
    l_idx: int,
    prev_was_title: bool,
    prev_line: dict | None = None,
    next_line: dict | None = None,
    strict_morning: bool = True,
) -> bool:
    """判定是否为具备明确进门语义的新角色首次进场招呼句。"""
    if line.get('speaker') in SPEAKERLESS:
        return False
    if ENTRY_EXCLUDE.search(combined):
        return False
    # 若紧随其后即为“进来吧”，说明本句仍在门外敲门等候，不叠开门声
    if l_idx == 0 and next_line is not None:
        next_combined = f"{next_line.get('text', '')} {next_line.get('translation', '')}"
        if DOOR_INVITE.search(next_combined):
            return False
    if ENTRY_EXPLICIT.search(combined):
        return bool(indoor or re.search(r'お邪魔します|失礼します|ただいま|打扰了|我回来了', combined))
    if indoor and ENTRY_MORNING.search(combined):
        # 紧接标题场的首场第 0 句往往角色已在室内对话，不假设刚推门；其余新角色入室招呼才配轻开门声
        if prev_was_title and l_idx == 0:
            return False
        if strict_morning:
            ja = str(line.get('text') or '').strip()
            zh = str(line.get('translation') or '').strip()
            if not (ENTRY_MORNING_LEAD.search(ja) or ENTRY_MORNING_LEAD.search(zh)):
                return False
            # 排除紧接在场同伴闲聊/欢笑后的同室寒暄（例如直接跟同伴搭话“来得好早呀”且未面向主角/全员）
            has_formal_target = bool(MORNING_FORMAL_TARGET.search(ja) or MORNING_FORMAL_TARGET.search(zh))
            if MORNING_PEER_CHAT.search(combined) and not has_formal_target:
                return False
            if prev_line is not None:
                prev_spk = prev_line.get('speaker')
                prev_text = f"{prev_line.get('text', '')} {prev_line.get('translation', '')}"
                if (prev_spk not in SPEAKERLESS
                        and prev_spk not in ('producer', 'president')
                        and not has_formal_target
                        and re.search(r'えへへ|あはは|ふふ|哈哈|嘿嘿|！|!', prev_text)):
                    return False
        return True
    return False


def plan_se(
    project: dict,
    *,
    sounds: list[dict] | None = None,
    max_per_minute: float = REFERENCE_SE_PER_MINUTE_CAP,
    max_per_scene: int | None = None,
    min_line_gap: int = 1,
    allow_ensemble_finale: bool = False,
    bgm_plan: dict | None = None,
    lead_anchors: bool | None = None,
    strict_morning_entry: bool | None = None,
) -> list[dict]:
    """为工程生成按场景分组的合规 SE 建议。

    返回列表每项对应一个 scene：
      {
        "sceneId": str,
        "transitionSeId": str | None,
        "soundCues": [
          {"lineId": str, "soundId": str, "url": str, "offset": float,
           "volume": float, "maxSeconds": float, "category": str, "reason": str}
        ]
      }
    """
    available = load_available_se(sounds)
    scenes = project.get('scenes', [])
    is_ensemble = project.get('format') == 'ensemble28'
    audio_cfg = project.get('audio') or {}
    use_lead_anchors = (audio_cfg.get('seLeadAnchors', True)
                        if lead_anchors is None else bool(lead_anchors))
    use_strict_morning = (audio_cfg.get('strictMorningEntry', True)
                          if strict_morning_entry is None else bool(strict_morning_entry))
    norm = _normalized_project(project)
    entries, total = core.timeline(norm)
    spans = core.scene_times(norm)
    span_by_scene = {sp['scene']: sp for sp in spans}
    entries_by_id = {e['data']['id']: e for e in entries}

    minutes = total / 60.0
    if minutes >= 1.0:
        # 严格控制精确率：长于 1 分钟的工程用向下取整，确保实测 SE/分不超过上限
        budget = max(1, int(minutes * max_per_minute + 1e-9))
    else:
        budget = max(1, round(max(0.5, minutes) * max_per_minute))
    transition_id = _pick_id(TRANSITION_CANDIDATES, available)
    light_door_id = _pick_id(LIGHT_DOOR_CANDIDATES, available)
    shock_impact_id = _pick_id(SHOCK_IMPACT_CANDIDATES, available)
    stop_windows = [] if is_ensemble else _collect_stop_windows(project, bgm_plan=bgm_plan)
    consumed_stops: set[int] = set()

    used_total = 0
    impact_used = 0
    results: list[dict] = []
    # 记录每条 cue 的 (scene_idx, cue_ref, priority, seq)，用于超出全片预算时按优先级裁剪，
    # 确保结构转场与停乐强冲击不被前段低优候选中途截断，同时严格保证总量 <= budget。
    candidates_ledger: list[tuple[int, dict, int, int]] = []
    seq = 0

    for s_idx, scene in enumerate(scenes):
        sid = scene.get('id', f'scene-{s_idx + 1}')
        lines = scene.get('lines', [])
        cues: list[dict] = []
        trans_se: str | None = None

        # 28 人合集严守 N3 §4.2 铁律：默认零转场音、仅末场显式授权时可触发极克制物理爆点
        if is_ensemble:
            if allow_ensemble_finale and s_idx == len(scenes) - 1 and lines:
                for line in lines:
                    combined = f"{line.get('text', '')} {line.get('translation', '')}"
                    for cat, cands, pat, offset, vol, max_sec, reason in PHYSICAL_RULES[:7]:
                        if pat.search(combined):
                            chosen = _pick_id(cands, available)
                            if chosen:
                                cues.append({
                                    'lineId': line['id'],
                                    'soundId': chosen,
                                    'url': available[chosen]['url'],
                                    'offset': offset,
                                    'volume': vol,
                                    'maxSeconds': max_sec,
                                    'category': cat,
                                    'reason': f'合集压轴物理音效：{reason}',
                                })
                                break
                    if cues:
                        break
            results.append({'sceneId': sid, 'transitionSeId': None, 'soundCues': cues})
            continue

        # 剧情篇：跳过纯片头标题场（标题后静音隙气泡音由后续首场回填到此处）
        if scene.get('titleLine'):
            results.append({'sceneId': sid, 'transitionSeId': None, 'soundCues': []})
            continue

        # 剧情篇转场气泡音：锚在标题后的静音隙与转场起点，不锚新场第一句的起音
        prev_was_title = s_idx > 0 and bool(scenes[s_idx - 1].get('titleLine'))
        transition = scene.get('transition')
        kind = transition.get('type') if isinstance(transition, dict) else transition
        has_major_transition = kind in MAJOR_TRANSITIONS
        if (transition_id and lines and
                (project.get('audio') or {}).get('transitionSeEnabled', True) and
                (prev_was_title or (s_idx > 0 and has_major_transition))):
            cur_span = span_by_scene.get(s_idx)
            has_trans_lead = bool(
                cur_span and (
                    cur_span.get('transitionDuration', 0) > 0
                    or (cur_span['dialogueStart'] - cur_span['start']) >= 0.25
                )
            )
            placed_in_prev = False
            if prev_was_title:
                prev_lines = scenes[s_idx - 1].get('lines', [])
                if prev_lines:
                    t_line = prev_lines[-1]
                    t_ent = entries_by_id.get(t_line['id'])
                    t_dur = (t_ent['end'] - t_ent['start']) if t_ent else float(t_line.get('duration', 0) or 0)
                    post_gap = _line_post_gap(t_line, t_dur)
                    if post_gap >= 0.4:
                        gap_offset = (
                            round(min(0.6, max(0.2, post_gap * 0.35)), 3)
                            if use_lead_anchors
                            else round(min(1.2, max(0.2, post_gap * 0.6)), 3)
                        )
                        cue = {
                            'lineId': t_line['id'],
                            'anchor': 'speech-end',
                            'soundId': transition_id,
                            'url': available[transition_id]['url'],
                            'offset': gap_offset,
                            'volume': 0.24,
                            'maxSeconds': 0.8,
                            'category': 'transition',
                            'reason': '标题读完后静音隙转场气泡音（N3 §4.2）',
                        }
                        results[s_idx - 1]['transitionSeId'] = transition_id
                        results[s_idx - 1]['soundCues'].append(cue)
                        candidates_ledger.append((s_idx - 1, cue, 3, seq))
                        seq += 1
                        used_total += 1
                        placed_in_prev = True
            elif not has_trans_lead and s_idx > 0:
                prev_lines = scenes[s_idx - 1].get('lines', [])
                if prev_lines:
                    p_line = prev_lines[-1]
                    p_ent = entries_by_id.get(p_line['id'])
                    p_dur = (p_ent['end'] - p_ent['start']) if p_ent else float(p_line.get('duration', 0) or 0)
                    post_gap = _line_post_gap(p_line, p_dur)
                    if post_gap >= 0.5:
                        gap_offset = round(max(0.1, post_gap - 0.6), 3)
                        cue = {
                            'lineId': p_line['id'],
                            'anchor': 'speech-end',
                            'soundId': transition_id,
                            'url': available[transition_id]['url'],
                            'offset': gap_offset,
                            'volume': 0.24,
                            'maxSeconds': 0.8,
                            'category': 'transition',
                            'reason': '旧场尾静音隙转场气泡音（N3 §4.2）',
                        }
                        results[s_idx - 1]['transitionSeId'] = transition_id
                        results[s_idx - 1]['soundCues'].append(cue)
                        candidates_ledger.append((s_idx - 1, cue, 3, seq))
                        seq += 1
                        used_total += 1
                        placed_in_prev = True

            if not placed_in_prev:
                trans_se = transition_id
                cue = {
                    'lineId': lines[0]['id'],
                    'anchor': 'scene',
                    'soundId': transition_id,
                    'url': available[transition_id]['url'],
                    'offset': 0.0,
                    'volume': 0.24,
                    'maxSeconds': 0.8,
                    'category': 'transition',
                    'reason': '剧情篇大场次转场起点气泡音（N3 §4.2）',
                }
                cues.append(cue)
                candidates_ledger.append((s_idx, cue, 3, seq))
                seq += 1
                used_total += 1

        scene_minutes = _estimate_minutes({'scenes': [scene]})
        if max_per_scene is not None:
            cap = max_per_scene
        elif scene_minutes >= 1.0:
            # 单场允许适度弹性以容纳聚集的爆点动线，全片总量仍由 budget 严格兜底 <= max_per_minute
            cap = max(2, round(scene_minutes * max_per_minute * 1.4))
        else:
            cap = max(1, round(max(0.5, scene_minutes) * max_per_minute))

        indoor = _is_indoor_scene(scene)
        seen_speakers: set[str] = set()
        last_cue_idx = -min_line_gap
        last_category: dict[str, int] = {}
        scene_started_with_transition = trans_se is not None

        for l_idx, line in enumerate(lines):
            speaker = line.get('speaker')
            first_appearance = bool(speaker and speaker not in SPEAKERLESS and speaker not in seen_speakers)
            if speaker and speaker not in SPEAKERLESS:
                seen_speakers.add(speaker)

            if len(cues) >= cap:
                continue
            if l_idx - last_cue_idx < min_line_gap:
                continue
            if line.get('skipTts'):
                continue

            text = str(line.get('text') or '')
            zh = str(line.get('translation') or '')
            combined = f'{text} {zh}'
            matched = False

            # 1) 显式物理动作规则（优先级最高）
            for cat, cands, pat, offset, vol, max_sec, reason in PHYSICAL_RULES:
                cooldown_key = 'door' if cat in DOOR_CATEGORIES else cat
                if l_idx - last_category.get(cooldown_key, -10) < 3:
                    continue
                if cat in IMPACT_CATEGORIES and impact_used >= MAX_IMPACT_PER_PROJECT:
                    continue
                if pat.search(combined):
                    chosen = _pick_id(cands, available)
                    if not chosen:
                        continue
                    eff_offset = offset
                    if not use_lead_anchors and cat in ('door_knock', 'paper') and eff_offset < 0:
                        eff_offset = 0.0
                    elif use_lead_anchors and cat == 'door_open' and eff_offset > 0:
                        cur_ent = entries_by_id.get(line['id'])
                        cur_dur = (cur_ent['end'] - cur_ent['start']) if cur_ent else float(line.get('duration', 0) or 0)
                        cur_gap = _line_post_gap(line, cur_dur)
                        if cur_gap > 0:
                            eff_offset = round(min(eff_offset, max(0.02, cur_gap - 0.45)), 3)
                    cue = {
                        'lineId': line['id'],
                        'soundId': chosen,
                        'url': available[chosen]['url'],
                        'offset': eff_offset,
                        'anchor': 'speech-end' if eff_offset > 0 else 'line-start',
                        'volume': vol,
                        'maxSeconds': max_sec,
                        'category': cat,
                        'reason': reason,
                    }
                    cues.append(cue)
                    prio = 1 if cat == 'other' else 2
                    candidates_ledger.append((s_idx, cue, prio, seq))
                    seq += 1
                    used_total += 1
                    if cat in IMPACT_CATEGORIES:
                        impact_used += 1
                    last_cue_idx = l_idx
                    last_category[cooldown_key] = l_idx
                    matched = True
                    if cat == 'door_open' and offset > 0 and l_idx and len(cues) < cap:
                        previous = lines[l_idx - 1]
                        knock = _pick_id(('game-se-0108', 'ks-doorknock2'), available)
                        if (knock and previous['speaker'] != line['speaker']
                                and any(DOOR_APPROACH.search(str(previous.get(k) or '')) for k in ('text', 'translation'))):
                            k_cue = dict(
                                lineId=previous['id'],
                                soundId=knock,
                                url=available[knock]['url'],
                                anchor='line-start' if use_lead_anchors else 'speech-end',
                                offset=-0.45 if use_lead_anchors else 0.05,
                                volume=.28,
                                maxSeconds=.85,
                                category='door_knock',
                                reason='敲门后开口问候' if use_lead_anchors else '问候后等候应门',
                            )
                            cues.insert(len(cues) - 1, k_cue)
                            candidates_ledger.append((s_idx, k_cue, 2, seq))
                            seq += 1
                            used_total += 1
                    break

            if matched:
                continue

            # 2) 停乐后紧接的强震惊句配短冲击（全片冲击类 ≤ MAX_IMPACT_PER_PROJECT）
            ent = entries_by_id.get(line['id'])
            if (shock_impact_id and stop_windows and ent is not None
                    and impact_used < MAX_IMPACT_PER_PROJECT
                    and l_idx - last_category.get('impact', -10) >= 3
                    and _is_shock_line(line, combined)):
                line_start = ent['start']
                stop_idx = next(
                    (idx for idx, (ds, de) in enumerate(stop_windows)
                     if idx not in consumed_stops and ds + 0.3 <= line_start <= de + 1.0),
                    None,
                )
                if stop_idx is not None:
                    cue = {
                        'lineId': line['id'],
                        'soundId': shock_impact_id,
                        'url': available[shock_impact_id]['url'],
                        'offset': 0.0,
                        'anchor': 'line-start',
                        'volume': 0.28,
                        'maxSeconds': 0.8,
                        'category': 'impact',
                        'reason': '停乐后强震惊短冲击（N3 §4.2）',
                    }
                    cues.append(cue)
                    candidates_ledger.append((s_idx, cue, 3, seq))
                    seq += 1
                    consumed_stops.add(stop_idx)
                    used_total += 1
                    impact_used += 1
                    last_cue_idx = l_idx
                    last_category['impact'] = l_idx
                    continue

            # 3) 新角色首次进场的招呼句配轻开门声（仅在具备进门语义时；避免与场首转场气泡音紧邻叠打）
            if (light_door_id and first_appearance
                    and not (l_idx == 0 and scene_started_with_transition)
                    and l_idx - last_category.get('door', -10) >= 3
                    and _is_entry_greeting(
                        line, combined,
                        indoor=indoor,
                        l_idx=l_idx,
                        prev_was_title=prev_was_title,
                        prev_line=lines[l_idx - 1] if l_idx > 0 else None,
                        next_line=lines[l_idx + 1] if l_idx + 1 < len(lines) else None,
                        strict_morning=use_strict_morning,
                    )):
                cue = {
                    'lineId': line['id'],
                    'soundId': light_door_id,
                    'url': available[light_door_id]['url'],
                    'offset': -0.35,
                    'anchor': 'line-start',
                    'volume': 0.22,
                    'maxSeconds': 1.1,
                    'category': 'door_open',
                    'reason': '新角色首次入室招呼轻开门声',
                }
                cues.append(cue)
                candidates_ledger.append((s_idx, cue, 1, seq))
                seq += 1
                used_total += 1
                last_cue_idx = l_idx
                last_category['door'] = l_idx

        results.append({'sceneId': sid, 'transitionSeId': trans_se, 'soundCues': cues})

    # 若剧情篇候选总数超出全片预算上限，按优先级从高到低保留前 budget 条，严守精确率上限
    if not is_ensemble and len(candidates_ledger) > budget:
        keep_ids = {
            id(cue)
            for _, cue, _, _ in sorted(
                candidates_ledger,
                key=lambda item: (-item[2], item[3]),
            )[:budget]
        }
        for row in results:
            row['soundCues'] = [c for c in row['soundCues'] if id(c) in keep_ids]
            if not any(c.get('category') == 'transition' for c in row['soundCues']):
                row['transitionSeId'] = None

    return results


def to_director_scene_patches(se_plan: list[dict]) -> dict[str, list[dict]]:
    """将 plan_se() 输出转为 `narcissuu_director.py` 计划 JSON 可直接合入的 `{sceneId: soundCues}`。"""
    out: dict[str, list[dict]] = {}
    for row in se_plan:
        cues = [
            {
                'lineId': c['lineId'],
                'soundId': c['soundId'],
                'offset': c['offset'],
                'category': c['category'],
                'reason': c['reason'],
                **{k: c[k] for k in ('anchor', 'volume', 'maxSeconds') if k in c},
            }
            for c in row.get('soundCues', [])
        ]
        if cues:
            out[row['sceneId']] = cues
    return out
