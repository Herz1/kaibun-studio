// 「露比P」演出：交接文件夹切场、便利贴、状态标签、退职届处理结果、散落的纸页、结算页。
// 全是时间的纯函数，可任意 seek；图形自绘。由 heist_fx.js 的 painters 表统一调度。
const W = 1920, H = 1080, TAU = Math.PI * 2;
const DESK = '#2e3a3c', FOLDER = '#e6cd96', FOLDER2 = '#d3b677', PAPER = '#fdfaf1', INK = '#2a2522', SUB = '#7d7266', RUBY = '#b8123c', STAMP = '#cf1f35', NOTE = '#ffd9e4';
const SAN = '"Noto Sans SC","Microsoft YaHei",sans-serif', MIN = '"Noto Serif SC","STZhongsong","SimSun",serif', NUM = 'Bahnschrift,"Noto Sans SC",sans-serif', HAND = 'FZShuTi,"方正舒体","STXingkai","KaiTi",cursive';
const clamp = (x, a = 0, b = 1) => Math.max(a, Math.min(b, x));
const ease = x => 1 - (1 - clamp(x)) ** 3, inn = x => clamp(x) ** 3;
const hash = (s, i) => { let n = Math.imul(i + 1, 0x9e3779b1) ^ Math.imul(s + 7, 0x85ebca6b); n = Math.imul(n ^ (n >>> 16), 0x7feb352d); n = Math.imul(n ^ (n >>> 15), 0x846ca68b); return ((n ^ (n >>> 16)) >>> 0) / 4294967296; };
const lum = hex => { const n = parseInt(String(hex).slice(1), 16); return (.299 * (n >> 16) + .587 * (n >> 8 & 255) + .114 * (n & 255)) / 255; };
/** 浅色角色色写在纸上看不清，往墨色压。 */
const onPaper = hex => { const n = parseInt(String(hex || '#2a2522').slice(1), 16), k = clamp((lum(hex || '#2a2522') - .42) * 1.15); return `rgb(${[n >> 16, n >> 8 & 255, n & 255].map(v => Math.round(v * (1 - k))).join()})`; };
function put(ctx, text, x, y, size, {font = SAN, weight = 700, fill = INK, align = 'left', max, alpha = 1, spacing = 0} = {}) {
  ctx.save(); ctx.globalAlpha *= alpha; ctx.font = `${weight} ${size}px ${font}`; ctx.letterSpacing = spacing + 'px'; ctx.textAlign = align; ctx.textBaseline = 'middle'; ctx.fillStyle = fill;
  const w = ctx.measureText(text).width, k = max && w > max ? max / w : 1; ctx.translate(x, y); ctx.scale(k, k); ctx.fillText(text, 0, 0); ctx.restore(); return w * k;
}
function box(ctx, x, y, w, h, fill, {r = 0, shadow = 0, stroke, lw = 3} = {}) { ctx.save(); if (shadow) { ctx.shadowColor = 'rgba(0,0,0,.38)'; ctx.shadowBlur = shadow; ctx.shadowOffsetY = shadow * .35; } ctx.beginPath(); ctx.roundRect(x, y, w, h, r); ctx.fillStyle = fill; ctx.fill(); ctx.shadowColor = 'transparent'; if (stroke) { ctx.lineWidth = lw; ctx.strokeStyle = stroke; ctx.stroke(); } ctx.restore(); }
function desk(ctx, dy = 0) { ctx.fillStyle = DESK; ctx.fillRect(0, dy, W, H); ctx.save(); ctx.globalAlpha = .05; ctx.fillStyle = '#fff'; for (let i = 0; i < 40; i++) ctx.fillRect(0, dy + i * 27 + hash(3, i) * 18, W, 1 + hash(4, i) * 2); ctx.restore(); }
/** 一张用回形针别着的照片 */
function photo(ctx, im, x, y, w, h, rot = 0) {
  ctx.save(); ctx.translate(x + w / 2, y + h / 2); ctx.rotate(rot); box(ctx, -w / 2 - 14, -h / 2 - 14, w + 28, h + 28, '#fff', {shadow: 18}); ctx.fillStyle = '#dfe6e6'; ctx.fillRect(-w / 2, -h / 2, w, h);
  if (im) { const k = Math.max(w / im.width, h / im.height); ctx.save(); ctx.beginPath(); ctx.rect(-w / 2, -h / 2, w, h); ctx.clip(); ctx.drawImage(im, -im.width * k / 2, -im.height * k / 2, im.width * k, im.height * k); ctx.restore(); }
  ctx.strokeStyle = '#8d989b'; ctx.lineWidth = 6; ctx.lineCap = 'round'; ctx.beginPath(); ctx.roundRect(-w / 2 + 34, -h / 2 - 46, 30, 92, 15); ctx.stroke(); ctx.restore();
}
/** 红印章：落下、压实、带一点缺墨。t 从落章时刻起算，<0 不画 */
function stamp(ctx, text, x, y, size, t, {rot = -.1, color = STAMP, seed = 1, max = 760, worn = 170, bg} = {}) {
  if (t < 0) return; const p = clamp(t / .11), z = 1 + 1.3 * (1 - p) ** 2, o = document.createElement('canvas'); ctx.save(); ctx.font = `900 ${size}px ${SAN}`; const tw = ctx.measureText(text).width, k = Math.min(1, max / tw), w = tw * k + size * .9, h = size * 1.62; ctx.restore();
  o.width = Math.ceil(w + 24); o.height = Math.ceil(h + 24); const c = o.getContext('2d'); c.translate(o.width / 2, o.height / 2); if (bg) { c.fillStyle = bg; c.beginPath(); c.roundRect(-w / 2, -h / 2, w, h, size * .16); c.fill(); } c.strokeStyle = color; c.lineWidth = size * .085; c.beginPath(); c.roundRect(-w / 2, -h / 2, w, h, size * .16); c.stroke(); c.lineWidth = size * .025; c.beginPath(); c.roundRect(-w / 2 + size * .12, -h / 2 + size * .12, w - size * .24, h - size * .24, size * .1); c.stroke();
  put(c, text, 0, size * .04, size, {weight: 900, fill: color, align: 'center', max: tw * k});
  c.globalCompositeOperation = 'destination-out'; for (let i = 0; i < worn; i++) { c.globalAlpha = .25 + hash(seed, i) * .6; c.beginPath(); c.arc((hash(seed + 1, i) - .5) * o.width, (hash(seed + 2, i) - .5) * o.height, .8 + hash(seed + 3, i) ** 3 * 5, 0, TAU); c.fill(); }
  ctx.save(); ctx.translate(x, y); ctx.rotate(rot); ctx.scale(z, z); ctx.globalAlpha *= .94 * clamp(p * 2.5); ctx.drawImage(o, -o.width / 2, -o.height / 2); ctx.restore();
}
const shake = (t, at, a = 13) => { const u = t - at; return u < 0 || u > .28 ? [0, 0] : [Math.sin(u * 91) * a * (1 - u / .28), Math.cos(u * 77) * a * .7 * (1 - u / .28)]; };

/** 切场：交接资料文件夹滑进来，停一拍，连同桌面一起向上抽走，露出下一幕。 */
function folder(ctx, f, t, dur, imgs) {
  const go = inn((t - dur + .42) / .42), dy = -go * (H + 60), a = ease(t / .34), c = f.color || '#999999'; ctx.save(); ctx.translate(0, dy); desk(ctx); ctx.fillStyle = 'rgba(0,0,0,.35)'; ctx.fillRect(0, H, W, 14);
  ctx.save(); ctx.translate(W / 2, H / 2 + 24 + (1 - a) * 900); ctx.rotate(-.022 + (1 - a) * .09); const w = 1500, h = 800;
  box(ctx, -w / 2 + 18, -h / 2 - 12, w - 20, h, PAPER, {shadow: 16}); box(ctx, -w / 2 + 70, -h / 2 - 74, 470, 130, FOLDER2, {r: 22}); box(ctx, -w / 2, -h / 2, w, h, FOLDER, {r: 12, shadow: 34}); ctx.fillStyle = c; ctx.fillRect(-w / 2, -h / 2 + 40, 20, h - 80);
  put(ctx, '交接资料', -w / 2 + 112, -h / 2 - 36, 46, {weight: 900, spacing: 8}); put(ctx, `No.${String(f.no).padStart(2, '0')}`, -w / 2 + 84, -h / 2 + 108, 76, {font: NUM, weight: 600, fill: INK}); put(ctx, '/ 28', -w / 2 + 290, -h / 2 + 118, 42, {font: NUM, weight: 400, fill: SUB});
  put(ctx, f.name, -w / 2 + 80, -h / 2 + 282, 168, {font: MIN, weight: 900, max: 860}); ctx.fillStyle = INK; ctx.fillRect(-w / 2 + 84, -h / 2 + 396, 850 * ease((t - .18) / .4), 5);
  put(ctx, '后任条件', -w / 2 + 84, -h / 2 + 470, 38, {fill: SUB, alpha: ease((t - .3) / .2)}); put(ctx, f.next || '', -w / 2 + 84, -h / 2 + 546, 62, {weight: 700, max: 860, alpha: ease((t - .36) / .2)});
  put(ctx, f.place || '', -w / 2 + 84, h / 2 - 84, 36, {fill: SUB, weight: 500, alpha: ease((t - .42) / .2), max: 860}); photo(ctx, imgs[0], w / 2 - 500, -h / 2 + 130, 400, 500, .045); ctx.restore(); ctx.restore();
}
/** 左上角：他此刻是「制作人」还是「露比P」。on = 变身秒数；spans = 她笑不出来的时段（降饱和）和黑化时段 */
function state(ctx, f, t) {
  const s = (f.spans || []).find(x => t >= x.a && t < x.b);
  if (s) {
    const a = ease((t - s.a) / (s.k === 'dark' ? .5 : .25)) * (s.b - t < .5 && s.k !== 'dark' ? clamp((s.b - t) / .5) : 1); ctx.save(); ctx.globalCompositeOperation = 'saturation'; ctx.globalAlpha = (s.k === 'dark' ? .5 : .42) * a; ctx.fillStyle = '#808080'; ctx.fillRect(0, 0, W, H); ctx.globalCompositeOperation = 'multiply'; ctx.globalAlpha = (s.k === 'dark' ? .62 : .34) * a; ctx.fillStyle = s.k === 'dark' ? '#8f7f9c' : '#a9b4cc'; ctx.fillRect(0, 0, W, H); ctx.restore();
    if (s.k === 'dark') { const g = ctx.createRadialGradient(W / 2, H * .45, 480, W / 2, H * .45, 1180); g.addColorStop(0, 'rgba(24,8,30,0)'); g.addColorStop(1, 'rgba(24,8,30,.82)'); ctx.save(); ctx.globalAlpha = a; ctx.fillStyle = g; ctx.fillRect(0, 0, W, H); ctx.restore(); }
  }
  const from = f.from || 0; if (t < from) return; const on = f.on ?? 1e9, u = t - on, ruby = u >= 0, flip = Math.abs(u) < .12 ? Math.abs(u) / .12 : 1, a = ease((t - from) / .3); ctx.save(); ctx.globalAlpha = a; ctx.translate(40 - (1 - a) * 60, 36); const w = 372, h = 92, pop = u > 0 && u < .45 ? 1 + .12 * Math.sin(u / .45 * Math.PI) : 1; ctx.translate(w / 2, h / 2); ctx.scale(pop, flip * pop); ctx.translate(-w / 2, -h / 2);
  box(ctx, 0, 0, w, h, ruby ? RUBY : 'rgba(253,250,241,.94)', {r: 10, shadow: 12}); const ic = ruby ? '#ffd5df' : '#8b8378';
  if (ruby) { ctx.save(); ctx.translate(52, 47); ctx.beginPath(); ctx.moveTo(-27, -8); ctx.lineTo(-15, -24); ctx.lineTo(15, -24); ctx.lineTo(27, -8); ctx.lineTo(0, 26); ctx.closePath(); ctx.fillStyle = '#ff5c84'; ctx.fill(); ctx.strokeStyle = ic; ctx.lineWidth = 3; ctx.lineJoin = 'round'; ctx.stroke(); ctx.beginPath(); ctx.moveTo(-27, -8); ctx.lineTo(27, -8); ctx.moveTo(-9, -8); ctx.lineTo(0, 26); ctx.lineTo(9, -8); ctx.stroke(); ctx.restore(); }
  else { ctx.fillStyle = ic; ctx.beginPath(); ctx.arc(52, 34, 15, 0, TAU); ctx.fill(); ctx.beginPath(); ctx.roundRect(26, 54, 52, 24, [20, 20, 3, 3]); ctx.fill(); }
  put(ctx, ruby ? '露比P' : '制作人', 98, 49, 46, {weight: 900, fill: ruby ? '#fff' : INK, max: 150}); put(ctx, ruby ? f.tag || '敬语' : '状态', 262, 32, 23, {fill: ruby ? '#ffc4d2' : SUB}); put(ctx, ruby ? f.tag2 || '全开' : '疲劳', 262, 62, 30, {weight: 900, fill: ruby ? '#fff' : '#5c544b'}); ctx.restore();
  if (u >= 0 && u < .5) { ctx.save(); ctx.globalAlpha = .22 * (1 - u / .5); ctx.fillStyle = '#ff2d64'; ctx.fillRect(0, 0, W, H); ctx.restore(); }
}
/** 甘奈的便利贴。mode: full=桌面特写；corner=画面右上角的小张；add=全屏并补写一行 */
function noteShape(ctx, x, y, s, rot, t, {add = 0, lift = 1} = {}) {
  ctx.save(); ctx.translate(x, y); ctx.rotate(rot); ctx.scale(s, s); ctx.save(); ctx.shadowColor = 'rgba(0,0,0,.42)'; ctx.shadowBlur = 34 * lift; ctx.shadowOffsetY = 16 * lift; ctx.beginPath(); ctx.moveTo(-480, -370); ctx.lineTo(480, -370); ctx.lineTo(480, 290); ctx.quadraticCurveTo(440, 360, 380, 372); ctx.lineTo(-480, 370); ctx.closePath(); ctx.fillStyle = NOTE; ctx.fill(); ctx.restore();
  ctx.fillStyle = '#f5bccd'; ctx.beginPath(); ctx.moveTo(480, 290); ctx.quadraticCurveTo(420, 300, 380, 372); ctx.quadraticCurveTo(440, 360, 480, 290); ctx.fill(); ctx.fillStyle = 'rgba(255,255,255,.35)'; ctx.fillRect(-480, -370, 960, 74);
  put(ctx, '制作人先生', -432, -296, 62, {font: HAND, weight: 400, fill: '#5b3a52'}); const L = Array.from('去医院吧'), z = 224; L.forEach((ch, i) => put(ctx, ch, -330 + i * 212, -78 + [6, -10, 8, -4][i], z, {font: HAND, weight: 400, fill: '#d21f5f', align: 'center'})); L.forEach((ch, i) => put(ctx, ch, -327 + i * 212, -76 + [6, -10, 8, -4][i], z, {font: HAND, weight: 400, fill: '#d21f5f', align: 'center'}));
  star(ctx, 412, -218, 46, '#d21f5f'); ctx.strokeStyle = '#d21f5f'; ctx.lineWidth = 9; ctx.lineCap = 'round'; ctx.beginPath(); ctx.moveTo(-420, 62); ctx.bezierCurveTo(-180, 40, 60, 86, 400, 56); ctx.stroke(); put(ctx, '病院行ってね', -424, 132, 50, {font: SAN, weight: 500, fill: '#a3788c'});
  if (add > 0) { const s2 = '只是在担心你而已哦！', n = Array.from(s2); n.slice(0, Math.floor(add * n.length + .001)).forEach((ch, i) => put(ctx, ch, -398 + i * 88, 224 + Math.sin(i * 1.7) * 6, 96, {font: HAND, weight: 400, fill: '#2f6fb4', align: 'center'})); }
  else put(ctx, '甘奈', 250, 250, 84, {font: HAND, weight: 400, fill: '#5b3a52'}); if (add >= 1) put(ctx, '甘奈', 300, 318, 64, {font: HAND, weight: 400, fill: '#5b3a52'});
  ctx.restore();
}
function star(ctx, x, y, r, c) { ctx.save(); ctx.translate(x, y); ctx.rotate(.2); ctx.beginPath(); for (let i = 0; i < 10; i++) { const q = i % 2 ? r * .45 : r, a = i * Math.PI / 5 - Math.PI / 2; ctx.lineTo(Math.cos(a) * q, Math.sin(a) * q); } ctx.closePath(); ctx.lineWidth = 7; ctx.lineJoin = 'round'; ctx.strokeStyle = c; ctx.stroke(); ctx.restore(); }
function note(ctx, f, t, dur) {
  if (f.mode === 'corner') { const a = ease(t / .3) * (1 - clamp((t - dur + .25) / .25)); ctx.save(); ctx.globalAlpha = a; noteShape(ctx, 1580, 300 - (1 - a) * 80, .5, .05, t, {lift: .6}); ctx.restore(); return; }
  ctx.save(); ctx.globalAlpha = f.mode === 'add' ? clamp(t / .5) * (1 - clamp((t - dur + .9) / .85)) : 1; desk(ctx); box(ctx, 130, -260, 820, 620, '#39484a', {r: 18}); box(ctx, 1290, 700, 780, 520, PAPER, {shadow: 20}); for (let i = 0; i < 7; i++) { ctx.fillStyle = '#d8d2c4'; ctx.fillRect(1340, 752 + i * 44, 560, 5); }
  const z = 1.14 + t * .022; noteShape(ctx, W / 2, 520, z, -.035, t, {add: f.mode === 'add' ? clamp((t - .9) / 1.5) : 0}); ctx.restore();
  if (f.mode !== 'add') { const g = ctx.createRadialGradient(W / 2, H / 2, 500, W / 2, H / 2, 1200), k = .25 + .5 * clamp(t / dur); g.addColorStop(0, 'rgba(10,12,16,0)'); g.addColorStop(1, `rgba(10,12,16,${k})`); ctx.fillStyle = g; ctx.fillRect(0, 0, W, H); }
}
/** 幕末：这封退职届怎么处理的。她说的 / 他听成的 / 盖章 */
function verdict(ctx, f, t, dur) {
  const hit = .98, a = ease(t / .3), [sx, sy] = shake(t, hit), o = 1 - clamp((t - dur + .18) / .18); ctx.fillStyle = `rgba(18,16,22,${.58 * a})`; ctx.fillRect(0, 0, W, H); if (o < 1 && !f.hold) { ctx.fillStyle = `rgba(0,0,0,${(1 - o) * .5})`; ctx.fillRect(0, 0, W, H); }
  ctx.save(); ctx.translate(W / 2 + sx, 500 + sy + (1 - a) * 560); ctx.rotate(.012 + (1 - a) * -.08); const w = 1240, h = 700; box(ctx, -w / 2 + 12, -h / 2 + 12, w, h, '#e9e2d1', {shadow: 34}); box(ctx, -w / 2, -h / 2, w, h, PAPER);
  put(ctx, '退职届', 0, -h / 2 + 88, 92, {font: MIN, weight: 900, align: 'center', spacing: 34}); put(ctx, `No.${String(f.no).padStart(2, '0')}`, w / 2 - 60, -h / 2 + 62, 40, {font: NUM, weight: 500, fill: SUB, align: 'right'}); ctx.fillStyle = INK; ctx.fillRect(-w / 2 + 60, -h / 2 + 160, w - 120, 4);
  const row = (k, v, y, at, col, ft) => { const u = ease((t - at) / .16); put(ctx, k, -w / 2 + 70, y, 38, {fill: SUB, alpha: u}); put(ctx, v, -w / 2 + 290, y, 60, {alpha: u, fill: col, max: w - 370, font: ft || SAN, weight: 700}); ctx.globalAlpha = .6 * u; ctx.fillStyle = '#cfc6b4'; ctx.fillRect(-w / 2 + 60, y + 58, w - 120, 2); ctx.globalAlpha = 1; };
  row(`${f.who}说的`, `「${f.said}」`, -h / 2 + 248, .22, onPaper(f.color)); row('他听成的', `「${f.heard}」`, -h / 2 + 372, .46, '#6b6460'); put(ctx, '处理结果', -w / 2 + 70, -h / 2 + 548, 38, {fill: SUB, alpha: ease((t - .66) / .16)});
  stamp(ctx, f.stamp, 90, h / 2 - 148, 132, t - hit, {rot: -.055 - hash(f.no, 3) * .05, seed: f.no, max: 720}); ctx.restore(); if (t >= hit && t < hit + .07) { ctx.fillStyle = 'rgba(255,255,255,.35)'; ctx.fillRect(0, 0, W, H); }
}
/** 飘落的纸页。wind>0 横向被风卷走；torn 画成撕开的半张 */
function papers(ctx, f, t, dur) {
  const n = f.n || 12, wind = f.wind || 0, o = 1 - clamp((t - dur + .4) / .4); ctx.save(); ctx.globalAlpha = o;
  for (let i = 0; i < n; i++) { const u = t - hash(41, i) * (f.spread ?? .7); if (u < 0) continue; const z = .55 + hash(42, i) * .75, vy = wind ? -60 - hash(43, i) * 190 : 330 + hash(43, i) * 260, x = (wind ? -160 + u * (760 + wind * hash(44, i)) : 620 + hash(44, i) * 900 + Math.sin(u * 2.4 + i) * 90), y = (wind ? 380 + hash(45, i) * 560 : 220 + hash(45, i) * 160) + u * vy + (wind ? Math.sin(u * 3 + i) * 70 : 0);
    ctx.save(); ctx.translate(x, y); ctx.rotate(hash(46, i) * 6 + u * (hash(47, i) - .5) * 4.6); ctx.scale(z, z * (.35 + .65 * Math.abs(Math.cos(u * 2.6 + i)))); ctx.shadowColor = 'rgba(0,0,0,.25)'; ctx.shadowBlur = 12; ctx.fillStyle = PAPER; ctx.beginPath();
    if (f.torn) { ctx.moveTo(-70, -100); for (let k = 0; k <= 8; k++) ctx.lineTo(34 + (hash(i + 60, k) - .5) * 30, -100 + k * 25); ctx.lineTo(-70, 100); } else ctx.rect(-75, -105, 150, 210); ctx.closePath(); ctx.fill(); ctx.shadowColor = 'transparent'; ctx.fillStyle = '#c9c1b1'; for (let k = 0; k < 5; k++) ctx.fillRect(-56, -70 + k * 30, f.torn ? 70 : 112 - (k % 3) * 18, 5); ctx.restore(); }
  ctx.restore();
}
/** 序幕末：二十八份交接资料落成一摞 */
function stack(ctx, f, t, dur) {
  const o = clamp(t / .3); ctx.save(); ctx.globalAlpha = o; desk(ctx); for (let i = 0; i < 28; i++) { const u = clamp((t - .12 - i * .042) / .16); if (u <= 0) continue; const y = 872 - i * 20 - (1 - ease(u)) * 420; ctx.save(); ctx.globalAlpha = o * clamp(u * 3); ctx.translate(1330 + (hash(51, i) - .5) * 34, y); ctx.rotate((hash(52, i) - .5) * .035); box(ctx, -390, -12, 780, 25, i % 2 ? FOLDER : FOLDER2, {r: 5, shadow: 7}); ctx.fillStyle = f.colors[i]; ctx.fillRect(-390, -12, 46, 25); ctx.restore(); }
  put(ctx, '二十八份', 130, 372, 150, {font: MIN, weight: 900, fill: PAPER, alpha: ease((t - .35) / .25)}); put(ctx, '交接资料', 130, 552, 150, {font: MIN, weight: 900, fill: PAPER, alpha: ease((t - .5) / .25)}); put(ctx, '二十八条互不相干的平行线', 138, 704, 50, {weight: 500, fill: '#cdd6d4', alpha: ease((t - 1.1) / .3)}); ctx.restore();
  const z = clamp((t - dur + .3) / .28); if (z > 0) { ctx.fillStyle = `rgba(0,0,0,${z})`; ctx.fillRect(0, 0, W, H); }
}
/** 片尾结算：二十八张脸、各自的处理结果、合计 */
function result(ctx, f, t, dur, imgs) {
  desk(ctx); const c = 7, cw = 252, ch = 192, x0 = (W - c * cw) / 2; imgs.forEach((im, i) => { const u = t - .15 - i * .085; if (u < 0) return; const x = x0 + i % c * cw, y = 34 + Math.floor(i / c) * ch, a = ease(u / .14); ctx.save(); ctx.globalAlpha = a; ctx.translate(x + cw / 2, y + ch / 2); ctx.rotate((hash(61, i) - .5) * .05); box(ctx, -cw / 2 + 8, -ch / 2 + 7, cw - 16, ch - 14, PAPER, {shadow: 10});
    const iw = cw - 32, ih = ch - 30, k = Math.max(iw / im.width, ih / im.height); ctx.save(); ctx.beginPath(); ctx.rect(-iw / 2, -ch / 2 + 15, iw, ih); ctx.clip(); ctx.drawImage(im, -im.width * k / 2, -ch / 2 + 15 + (ih - im.height * k) * .35, im.width * k, im.height * k); ctx.restore(); put(ctx, f.names[i], -cw / 2 + 18, -ch / 2 + 34, 24, {max: 76}); stamp(ctx, f.stamps[i], 0, ch / 2 - 40, 40, u - .12, {rot: -.035, seed: i + 5, max: 178, worn: 12, bg: 'rgba(255,250,243,.93)'}); ctx.restore(); });
  const b = t - 3.1, a = ease(b / .25); if (b > 0) { ctx.save(); ctx.globalAlpha = a; ctx.fillStyle = INK; ctx.fillRect(0, 826, W, 254); const [sx, sy] = shake(t, 4.2, 9); ctx.translate(sx, sy); put(ctx, '退职届', 250, 950, 66, {font: MIN, weight: 900, fill: PAPER}); put(ctx, '28', 480, 944, 150, {font: NUM, weight: 600, fill: PAPER}); put(ctx, '封', 662, 954, 60, {fill: PAPER}); put(ctx, '受理', 960, 950, 66, {font: MIN, weight: 900, fill: PAPER}); if (t > 4.2) { const z = 1 + .6 * (1 - clamp((t - 4.2) / .12)); ctx.save(); ctx.translate(1190, 944); ctx.scale(z, z); put(ctx, '0', 0, 0, 190, {font: NUM, weight: 600, fill: '#ff5c84', align: 'center'}); ctx.restore(); put(ctx, '封', 1262, 954, 60, {fill: PAPER}); } ctx.restore(); }
  const z = clamp((t - dur + .5) / .5); if (z > 0) { ctx.fillStyle = `rgba(0,0,0,${z})`; ctx.fillRect(0, 0, W, H); }
}
export const RUBY_FX = {ruby_folder: folder, ruby_state: state, ruby_note: note, ruby_verdict: verdict, ruby_papers: papers, ruby_stack: stack, ruby_result: result};
