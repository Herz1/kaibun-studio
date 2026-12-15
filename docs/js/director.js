// 自动导演：把台本排成一条时间轴。规则来自 v5 流程：按标点留气口、说话人 + P 双人镜头、换曲前先停乐、音效只给有理由的地方。
import { cast } from './cast.js';
import { emotionOf, isSilent, mora, zhLen, bare } from './script.js';

// 场景类型只影响配乐情绪和台本里的写法，画面用你自己的背景图
export const PLACES = {
  office: { zh: '事务所·白天', mood: 'daily', tags: ['事务所', '办公', '白天'] }, dusk: { zh: '事务所·傍晚', mood: 'tender', tags: ['傍晚', '夕', '黄昏', '加班'] },
  hallway: { zh: '走廊', mood: 'playful', tags: ['走廊', '廊下', '门外', '门口'] }, rooftop: { zh: '天台·黄昏', mood: 'resolve', tags: ['天台', '屋上', '屋顶'] },
  lesson: { zh: '练习室', mood: 'playful', tags: ['练习', 'レッスン', '排练', '舞蹈'] }, cafe: { zh: '咖啡店', mood: 'daily', tags: ['咖啡', 'カフェ', '餐厅', '店里', '喫茶'] },
  rain: { zh: '雨夜街道', mood: 'tense', tags: ['雨', '夜', '街', '便利店'] }, live: { zh: '舞台', mood: 'resolve', tags: ['舞台', 'ステージ', 'live', '演出', '后台'] },
};
export function guessPlace(hint) {
  const t = String(hint || '').toLowerCase(); if (PLACES[hint]) return hint;
  for (const id in PLACES) if (PLACES[id].zh === hint) return id;
  let best = 'office', n = 0; for (const id of ['rooftop', 'rain', 'hallway', 'lesson', 'cafe', 'live', 'dusk', 'office']) { const k = PLACES[id].tags.filter(x => t.includes(x)).length; if (k > n) { best = id; n = k; } }
  return best;
}
export const GAP = { p: .92, c: .56, e: .62, x: 1.16 };          // 。 ， …… ！？ 之后留多久
export const RATE = 4.62;                                          // 句内语速，拍/秒
export const MOODS = { daily: '日常', playful: '俏皮', tense: '紧张', tender: '心动', resolve: '释然', none: '无音乐' };
export const SOUNDS = { door: '开门', slam: '摔门', shock: '冲击', pop: '疑问', page: '翻纸', phone: '电话', step: '脚步', bell: '铃声', sparkle: '闪光', thud: '倒地' };
const SOUND_HINT = [[/slam|摔门|关门/, 'slam'], [/door|门/, 'door'], [/phone|电话|手机|消息/, 'phone'], [/step|脚步|跑/, 'step'], [/paper|page|翻|纸|便签/, 'page'], [/bell|铃|叮/, 'bell'], [/疑|question|pop/, 'pop'], [/冲击|shock|雷|don/, 'shock'], [/闪|spark|きら/, 'sparkle'], [/倒|摔|thud|掉/, 'thud']];
export const soundId = n => SOUNDS[n] ? n : Object.keys(SOUNDS).find(k => SOUNDS[k] === n) || SOUND_HINT.find(([r]) => r.test(n))?.[1] || null;
export const moodId = n => MOODS[n] ? n : Object.keys(MOODS).find(k => MOODS[k] === n) || null;

const GUESS = [
  [/うわあ+|わあああ|やめ(?:て|ろ)|ふざけ|いい加減|バカ|ばか|给我闭嘴|够了|混蛋|开什么玩笑/, 'angry'],
  [/！？|!\?|えっ|はあ[！？]|なっ|嘘|哈？|咦|什么！|不会吧|真的假的/, 'surprised'],
  [/泣|うぅ|ごめんなさい|对不起|呜/, 'sad'],
  [/ふふ|あはは|えへへ|嘿嘿|哈哈|呵呵/, 'happy'],
  [/別に|べ、|不是为了|才没有|谁会/, 'tsun'],
  [/好き|恥|顔が|喜欢|脸红|害羞/, 'shy'],
  [/すごい|やった|おおっ|っす！|太好了|好厉害|哦哦/, 'excited'],
  [/(?:かな|なの|ですか|っすか|でしょう)?[？?]$/, 'puzzled'],
  [/えっと|あの……|その……|那个……|怎么办/, 'nervous'],
];
const guessEmotion = l => emotionOf(l) || GUESS.find(([r]) => r.test(l.ja) || r.test(l.zh))?.[1] || 'calm';

export const hash = s => { let h = 2166136261; for (const c of String(s)) h = Math.imul(h ^ c.codePointAt(0), 16777619); return h >>> 0; };
const VOWEL = 'あかがさざただなはばぱまやらわゃゎアカガサザタダナハバパマヤラワ:いきぎしじちぢにひびぴみりイキギシジチヂニヒビピミリ:うくぐすずつづぬふぶぷむゆるゅウクグスズツヅヌフブプムユルュ:えけげせぜてでねへべぺめれエケゲセゼテデネヘベペメレ:おこごそぞとどのほぼぽもよろをょオコゴソゾトドノホボポモヨロヲョ'.split(':');

// 一句话拆成一拍一拍，用来估算没配音时这句要多久。
export function syllables(l) {
  const src = l.ja || l.zh, out = []; let t = 0, beats = 0; const unit = l.ja ? 1 / RATE : .19;
  const em = emotionOf(l), k = em === 'angry' || em === 'excited' ? .9 : em === 'sad' || em === 'cold' ? 1.12 : 1;
  for (const ch of src) {
    const v = VOWEL.findIndex(x => x.includes(ch));
    if ('ゃゅょぁぃぅぇぉャュョァィゥェォ'.includes(ch)) { if (out.length) out.at(-1).v = Math.max(0, v); continue; }
    if (ch === '…') { t += .17; continue; } if ('。！？!?'.includes(ch)) { t += .34; continue; } if ('、，,'.includes(ch)) { t += .2; continue; }
    if (ch === 'ー' || ch === '〜' || ch === '～') { if (out.length) { out.at(-1).d += unit * k; t += unit * k; } continue; }
    if (ch === 'っ' || ch === 'ッ') { t += unit * k * .9; continue; }
    if (!bare(ch)) { if (ch === '—') t += .1; continue; }
    const n = v >= 0 || /[んン]/.test(ch) ? 1 : l.ja && /[一-鿿々]/.test(ch) ? 2 : 1;
    for (let i = 0; i < n; i++) { const d = unit * k * (n === 2 ? .95 : 1); out.push({ t, d, v: v >= 0 ? v : /[んン]/.test(ch) ? 5 : hash(ch + i) % 5, n: beats++ }); t += d; }
  }
  const last = out.at(-1); return { list: out, dur: last ? last.t + last.d + .06 : 0 };
}

const tailKind = s => { const c = String(s).replace(/[」』”’）\s]+$/, ''); return /[—-]$/.test(c) ? 'cut' : /…$/.test(c) ? 'e' : /[！？!?]$/.test(c) ? 'x' : /[，、,]$/.test(c) ? 'c' : 'p'; };

/** 排时间轴。audio: Map(行 id → {dur, env?})，有真配音就按真时长走。 */
export function plan(film, audio = new Map(), opt = {}) {
  const lines = [], scenes = [], cuts = []; let t = 0;
  const title = opt.title !== false && film.title;
  if (title) t = 3;
  film.scenes.forEach((s, si) => {
    if (!s.lines.length) return;
    const bg = guessPlace(s.bg || s.title), sc = { index: si, src: s, id: s.id, title: s.title, bg, start: t, label: s.card || s.title };
    const speakers = [...new Set(s.lines.map(l => l.speaker))], order = speakers.filter(n => cast(n).id !== 'producer'), hasP = speakers.some(n => cast(n).id === 'producer');
    if (lines.length) cuts.push({ t, colors: [...speakers, ...speakers, ...speakers].slice(0, 5).map(n => cast(n).color) });
    t += 1.5;
    s.lines.forEach((l, i) => {
      const silent = isSilent(l), emotion = silent ? emotionOf(l) || 'surprised' : guessEmotion(l), real = audio.get(l.id), syl = silent ? { list: [], dur: 0 } : syllables(l);
      const pre = (l.pre || 0) + (i ? 0 : .2), voice = silent ? 0 : real ? real.dur : syl.dur, next = s.lines[i + 1], k = tailKind(l.ja || l.zh);
      let gap = silent ? 0 : k === 'cut' ? .18 : GAP[k];
      if (!silent && next && next.speaker !== l.speaker && zhLen(l.zh || l.ja) <= 6 && zhLen(next.zh || next.ja) <= 8 && k === 'x') gap *= .55;   // 连环快打
      const hold = silent ? 1.9 : 0, e = { id: l.id, src: l, si, i, start: t, voiceAt: t + pre, voice, end: t + pre + voice + hold + gap + (next ? 0 : .9), gap, emotion, silent, speaker: l.speaker, syl: syl.list, real: !!real, env: real?.env };
      // 谁在台上：说话人 + 正在和他说话的人，最多三个；P 站最右
      const near = []; const see = x => { if (x && !near.includes(x.speaker) && near.length < 3) near.push(x.speaker); };
      see(l); see(s.lines[i - 1]); see(next); see(s.lines[i - 2]);
      if (hasP && near.length < 2) near.push(speakers.find(n => cast(n).id === 'producer'));
      const row = near.sort((a, b) => (cast(a).id === 'producer') - (cast(b).id === 'producer') || order.indexOf(a) - order.indexOf(b));
      const xs = row.length === 1 ? [960] : row.length === 2 ? [640, 1300] : [420, 960, 1500];
      e.cast = row.map((name, n) => ({ name, x: xs[n], s: row.length === 3 ? 1.75 : 2.05 }));
      const me = e.cast.find(c => c.name === l.speaker) || { x: 960 };
      const tags = Object.fromEntries(l.tags), shot = tags['景别'] || tags['镜头'] || '';
      e.shot = /特写|推|近/.test(shot) ? 'close' : /全|远|拉/.test(shot) ? 'wide' : /震|摇/.test(shot) ? 'shake' : silent ? 'push' : ['surprised', 'angry'].includes(emotion) && zhLen(l.zh) <= 12 ? 'punch' : ['shy', 'tsun', 'yandere', 'dark'].includes(emotion) ? 'close' : i === 0 ? 'wide' : 'two';
      e.cam = { two: { zoom: 1.04, x: (me.x - 960) * .1, y: 0 }, wide: { zoom: .97, x: 0, y: -14 }, close: { zoom: 1.34, x: (me.x - 960) * .72, y: 30 }, punch: { zoom: 1.3, x: (me.x - 960) * .66, y: 22, shake: 1 }, push: { zoom: 1.16, x: (me.x - 960) * .5, y: 14, slow: 1 }, shake: { zoom: 1.08, x: 0, y: 0, shake: 1 } }[e.shot];
      if (tags['道具']) { const [a, ...b] = tags['道具'].split('|'); e.prop = { kind: 'note', title: b.length ? a : '', text: b.join('|') || a }; }
      if (tags['手机消息']) { const [a, ...b] = tags['手机消息'].split('|'); e.prop = { kind: 'phone', title: b.length ? a : '消息', text: b.join('|') || a }; }
      lines.push(e); t = e.end;
    });
    sc.end = t; scenes.push(sc);
  });
  const ending = t; if (opt.end !== false && lines.length) t += 3;
  const p = { title: title || '', lines, scenes, cuts, ending, total: t, sfx: [], music: [], drops: [] };
  score(p); return p;
}

const MOOD_OF = { angry: 'tense', surprised: 'playful', nervous: 'tense', dark: 'tense', yandere: 'tense', sad: 'tender', cry: 'tender', shy: 'tender', gentle: 'tender', tsun: 'playful', happy: 'daily', excited: 'playful', puzzled: 'playful', confident: 'daily', calm: 'daily', cold: 'tense', serious: 'resolve' };
function score(p) {
  // 音效：先放台本点名的，再按表情补；同类不超过 3 次，间隔 8 秒以上，全片约 1.5 次/分
  for (const e of p.lines) for (const n of e.src.sfx) { const id = soundId(n); if (id) p.sfx.push({ t: Math.max(0, e.start - .25), id, line: e.id, by: 'script' }); }
  const cap = Math.max(2, Math.round(p.total / 60 * 2.2)), count = {};
  const auto = [];
  for (const e of p.lines) {
    if (/ドア|扉|推门|开门/.test(e.src.ja + e.src.zh)) auto.push([3, e.voiceAt + e.voice, 'door', e.id]);
    if (e.prop) auto.push([4, e.start, e.prop.kind === 'phone' ? 'phone' : 'page', e.id]);
    if (e.emotion === 'surprised' && !e.silent) auto.push([e.shot === 'punch' ? 3 : 1, e.voiceAt - .05, 'shock', e.id]);
    if (e.emotion === 'puzzled') auto.push([1, e.voiceAt, 'pop', e.id]);
    if (e.emotion === 'excited') auto.push([1, e.voiceAt, 'sparkle', e.id]);
  }
  for (const [, t, id, line] of auto.sort((a, b) => b[0] - a[0] || a[1] - b[1])) if (p.sfx.length < cap + 2 && (count[id] || 0) < 3 && p.sfx.every(s => Math.abs(s.t - t) > (s.id === id ? 9 : 3))) { count[id] = (count[id] || 0) + 1; p.sfx.push({ t, id, line, by: 'auto' }); }
  for (const c of p.cuts) p.sfx.push({ t: c.t - .3, id: 'page', by: 'cut' });
  p.sfx.sort((a, b) => a.t - b.t);
  // 配乐：一场一种情绪；一首超过 95 秒就找最炸的一句换。换曲前先停乐。
  const segs = [];
  for (const s of p.scenes) {
    const ls = p.lines.filter(e => e.si === s.index), fixed = moodId(s.src.bgm);
    const vote = (a, b) => { const n = {}; for (const e of a) n[MOOD_OF[e.emotion]] = (n[MOOD_OF[e.emotion]] || 0) + 1 + (e.emotion !== 'calm') * .6; n[b] = (n[b] || 0) + 1.5; return Object.entries(n).sort((x, y) => y[1] - x[1])[0][0]; };
    const len = s.end - s.start;
    if (!fixed && len > 95) { const mid = ls.filter(e => e.start > s.start + len * .35 && e.start < s.start + len * .7).sort((a, b) => ['punch', 'push'].includes(b.shot) - ['punch', 'push'].includes(a.shot))[0]; if (mid) { const a = ls.filter(e => e.start < mid.start), b = ls.filter(e => e.start >= mid.start); segs.push({ start: s.start, mood: vote(a, PLACES[s.bg].mood) }, { start: mid.start, mood: vote(b, 'tender') }); continue; } }
    segs.push({ start: s.start, mood: fixed || vote(ls, PLACES[s.bg].mood) });
  }
  for (const s of segs) { const last = p.music.at(-1); if (last && last.mood === s.mood) continue; if (last) last.end = s.start - .5; p.music.push({ start: last ? s.start + .9 : Math.max(0, s.start - 2.4), end: p.ending + 1.6, mood: s.mood }); }
  p.music = p.music.filter(m => m.mood !== 'none');
  // 停乐：台本点名的 + 沉默行
  for (const e of p.lines) { if (e.src.stop) p.drops.push({ start: e.start, end: Math.max(e.start + e.src.stop, e.silent ? e.end : 0), line: e.id }); else if (e.silent) p.drops.push({ start: e.start, end: e.end, line: e.id }); }
}

/** 成片后的节奏核对（v5 §4 的声音和停顿几项） */
export function pace(p) {
  const min = p.total / 60, gaps = p.lines.filter(e => !e.silent && e.gap).map(e => e.gap).sort((a, b) => a - b), rates = p.lines.filter(e => !e.silent && e.src.ja && e.voice > .6).map(e => mora(e.src.ja) / e.voice).sort((a, b) => a - b);
  const mid = a => a.length ? a[a.length >> 1] : null, changes = Math.max(0, p.music.length - 1);
  return [
    { zh: '句间停顿', v: mid(gaps), lo: .85, hi: 1.2, unit: ' 秒' }, { zh: '句内语速', v: mid(rates), lo: 3.8, hi: 5.3, unit: ' 拍/秒' },
    { zh: '音效', v: p.sfx.filter(s => s.by !== 'cut').length / min, lo: .4, hi: 2.5, unit: ' 次/分' }, { zh: '换曲', v: changes / min, lo: 0, hi: 1.4, unit: ' 次/分' },
  ].map(r => ({ ...r, ok: r.v != null && r.v >= r.lo && r.v <= r.hi }));
}
