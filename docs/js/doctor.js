// 台本体检：v5 流程第 2 步。四项对标指标 + 逐句红笔 + 一键拆句。口径和仓库里的 workbench/nscore.py 一致。
import { zhLen, isSilent, mora, newLine, emotionOf } from './script.js';

export const TARGETS = {
  zhMedian: { lo: 6, hi: 12, max: 26, zh: '每句字数', unit: '字', hint: '中文字幕去标点的中位数。长解释拆成 2–4 句，让对方插话。' },
  ellipsis: { lo: .45, hi: .70, max: 1, zh: '带「……」的字幕', pct: 1, hint: '句首迟疑、句中气口。太少像念稿，太多会拖。' },
  silent: { lo: .03, hi: .09, max: .16, zh: '沉默行', pct: 1, hint: '震惊、看呆、被戳中时单独一行「……」，留 1.5–2.5 秒。' },
  alternation: { lo: .55, hi: .85, max: 1, zh: '换人率', pct: 1, hint: '相邻两句换人说话的比例。允许同一个人连说两三句。' },
};
const CLICHE = [/总而言之/, /不由得/, /不禁/, /悄然/, /原来如此……的话/, /为了让.{1,8}完美/, /才不是为了你/, /空气(?:突然|仿佛)?(?:安静|凝固)/, /嘴角(?:微微)?上扬/];
const median = a => { const b = [...a].sort((x, y) => x - y), n = b.length; return n ? n % 2 ? b[n >> 1] : (b[n / 2 - 1] + b[n / 2]) / 2 : null; };
const text = l => l.zh || l.ja;

export function measure(film) {
  const lines = film.scenes.flatMap((s, i) => s.lines.map(l => ({ l, i }))), spoken = lines.filter(x => !isSilent(x.l));
  let pairs = 0, alt = 0;
  for (let i = 1; i < spoken.length; i++) if (spoken[i].i === spoken[i - 1].i) { pairs++; alt += spoken[i].l.speaker !== spoken[i - 1].l.speaker; }
  const m = {
    lines: lines.length,
    zhMedian: median(spoken.map(x => zhLen(text(x.l)))),
    ellipsis: spoken.length ? spoken.filter(x => text(x.l).includes('…')).length / spoken.length : null,
    silent: lines.length ? (lines.length - spoken.length) / lines.length : null,
    alternation: pairs ? alt / pairs : null,
  };
  const rows = Object.entries(TARGETS).map(([key, t]) => { const v = m[key]; return { key, ...t, value: v, status: v == null ? 'na' : v < t.lo ? 'low' : v > t.hi ? 'high' : 'ok' }; });
  return { m, rows, passed: rows.filter(r => r.status === 'ok').length, graded: rows.filter(r => r.status !== 'na').length };
}

/** 逐句红笔。level: 2 必改，1 建议 */
export function notes(film) {
  const out = new Map(), add = (l, level, msg, fix) => { if (!out.has(l.id)) out.set(l.id, []); out.get(l.id).push({ level, msg, fix }); };
  for (const s of film.scenes) s.lines.forEach((l, i) => {
    if (!l.speaker) add(l, 2, '没写是谁说的');
    if (isSilent(l)) return;
    const n = zhLen(text(l)), parts = l.ja.split(/[。！？!?…—、，,]+/).map(mora), breath = Math.max(0, ...parts);
    if (n > 20) add(l, n > 28 ? 2 : 1, `${n} 字，一口气塞太多`, canSplit(l) ? 'split' : null);
    else if (breath > 22) add(l, 1, `中间没有换气，约 ${Math.round(breath)} 拍`);
    if (l.ja && !/[。！？!?…ー〜～」』—、]$/.test(l.ja)) add(l, 1, '日文句末缺标点，配音不知道怎么收');
    if (/\.\.\.|・・・/.test(l.ja)) add(l, 1, '省略号请写成「……」', 'dots');
    if (/[（(][^）)]*[）)]/.test(l.ja)) add(l, 2, '括号里的说明会被念出来');
    if (/[♡★♪]/.test(l.ja)) add(l, 2, '符号念不出来，删掉');
    const c = CLICHE.find(r => r.test(l.zh)); if (c) add(l, 1, `「${l.zh.match(c)[0]}」是 AI 腔，换成人话`);
    const a = s.lines[i - 1], b = s.lines[i - 2], d = s.lines[i - 3];
    if (a && b && d && [a, b, d].every(x => x.speaker === l.speaker && !isSilent(x))) add(l, 1, '一个人连说了四句，让谁打断一下');
    const next = s.lines[i + 1];
    if (next && !isSilent(next) && ['surprised', 'shy'].includes(emotionOf(next)) && next.speaker !== l.speaker && n >= 8 && !s.lines.slice(Math.max(0, i - 4), i + 5).some(isSilent)) add(l, 1, '这句够炸，后面可以留一拍沉默', 'beat');
  });
  return out;
}

const STOPS = /[。.!！?？]+|…+|[、，,；;：:]+/g, CLOSE = '」』”’）》】"';
const kind = s => { const ch = s.replace(new RegExp(`[${CLOSE}\\s]+$`), '').slice(-1); return '，,；;：:、'.includes(ch) ? 'c' : ch === '…' ? 'e' : '！？!?'.includes(ch) ? 'x' : 'p'; };
function stops(s) {
  const out = []; let m; STOPS.lastIndex = 0;
  const inside = i => { let d = 0; for (const ch of s.slice(0, i)) { if ('「『“‘（'.includes(ch)) d++; else if ('」』”’）'.includes(ch)) d--; } return d > 0; };   // 引号里面不切
  while ((m = STOPS.exec(s))) { let end = m.index + m[0].length; while (CLOSE.includes(s[end]) && end < s.length) end++; if (!inside(end) && s.slice(end).trim() && s.slice(0, m.index).trim()) out.push({ end, k: kind(m[0]) }); }
  return out;
}
export const canSplit = l => stops(l.zh || l.ja).length > 0 && (!l.ja || stops(l.ja).length > 0);

/** 长句拆段：一段配音 = 一句台词 = 一个字幕框。先在句号处切，不够再用逗号；中日标点顺序一致时逐个对应，否则按比例找最近的标点。 */
export function split(l, target = 13) {
  const z = stops(l.zh), j = stops(l.ja), main = l.zh ? z : j, src = l.zh || l.ja;
  if (!main.length) return [l];
  const aligned = l.zh && l.ja && z.length === j.length && z.every((x, i) => (x.k === 'c') === (j[i].k === 'c'));
  const cuts = []; let from = 0;
  const pieceLen = (a, b) => zhLen(src.slice(a, b));
  // 先只在句号、问叹号处切；某一段仍然超过 18 字，才在逗号处补切
  const strong = s => s.k === 'p' || s.k === 'x';
  main.forEach((s, i) => { if (strong(s) && pieceLen(from, s.end) >= 3 && pieceLen(s.end, src.length) >= 3 && pieceLen(from, s.end) + pieceLen(s.end, main.slice(i + 1).find(strong)?.end ?? src.length) > target * .75) { cuts.push(i); from = s.end; } });
  const edges = () => [0, ...cuts.map(i => main[i].end), src.length];
  for (let pass = 0; pass < 4; pass++) {
    const e = edges(), k = e.findIndex((a, i) => i < e.length - 1 && pieceLen(a, e[i + 1]) > 18 && main.some((s, n) => !cuts.includes(n) && s.end > a && s.end < e[i + 1] && pieceLen(a, s.end) >= 5 && pieceLen(s.end, e[i + 1]) >= 5));
    if (k < 0) break;
    const mid = (e[k] + e[k + 1]) / 2, best = main.map((s, n) => [Math.abs(s.end - mid), n, s.end]).filter(([, n, at]) => !cuts.includes(n) && at > e[k] && at < e[k + 1] && pieceLen(e[k], at) >= 5 && pieceLen(at, e[k + 1]) >= 5).sort((a, b) => a[0] - b[0])[0];
    cuts.push(best[1]); cuts.sort((a, b) => a - b);
  }
  if (!cuts.length) return [l];
  const chop = (s, at) => [0, ...at].map((a, i) => s.slice(a, at[i] ?? s.length).trim());
  const zhAt = l.zh ? cuts.map(i => z[i].end) : [];
  let jaAt = [];
  if (l.ja && l.zh) {
    if (aligned) jaAt = cuts.map(i => j[i].end);
    else { let low = 0; for (const c of zhAt) { const hard = '。！？!?'.includes(l.zh.slice(0, c).replace(/[」』”’）\s]+$/, '').slice(-1)), want = c / l.zh.length * l.ja.length, far = j.filter(x => x.end > low && mora(l.ja.slice(low, x.end)) >= 4 && mora(l.ja.slice(x.end)) >= 4), same = far.filter(x => (x.k === 'p' || x.k === 'x') === hard), opt = same.length ? same : far; if (!opt.length) break; const p = opt.reduce((a, b) => Math.abs(b.end - want) < Math.abs(a.end - want) ? b : a).end; jaAt.push(p); low = p; } if (jaAt.length < zhAt.length) return [l]; }
  } else if (l.ja) jaAt = cuts.map(i => j[i].end);
  const zs = l.zh ? chop(l.zh, zhAt) : [], js = l.ja ? chop(l.ja, jaAt) : [], n = Math.max(zs.length, js.length);
  if (n < 2) return [l];
  return Array.from({ length: n }, (_, i) => newLine({ speaker: l.speaker, words: [...l.words], ja: js[i] || '', zh: (zs[i] || '').replace(/[，,；;]$/, '，'), sfx: i ? [] : l.sfx, stop: i ? 0 : l.stop, tags: i ? [] : l.tags, pre: i ? 0 : l.pre, joined: i > 0 }));
}

/** 一键修：拆长句 → 补沉默行。返回改动清单，正文以外的判断仍然留给人。 */
export function autofix(film) {
  const log = [];
  const marks = notes(film);
  for (const s of film.scenes) {
    const out = [];
    for (const l of s.lines) {
      const todo = new Set((marks.get(l.id) || []).map(x => x.fix));
      if (todo.has('dots')) { l.ja = l.ja.replace(/\.{3,}|・{3,}/g, '……'); log.push({ id: l.id, what: '改省略号' }); }
      if (todo.has('split')) { const p = split(l); out.push(...p); if (p.length > 1) log.push({ id: p[0].id, ids: p.map(x => x.id), what: `拆成 ${p.length} 句` }); } else out.push(l);
      if (todo.has('beat') && measure(film).m.silent < TARGETS.silent.hi) { const next = s.lines[s.lines.indexOf(l) + 1], b = beat(next.speaker); out.push(b); log.push({ id: b.id, what: '补一拍沉默' }); }
    }
    s.lines = out;
  }
  return log;
}
export const beat = speaker => newLine({ speaker, words: ['惊'], ja: '……', zh: '……' });
