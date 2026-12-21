// 「红黑剪纸」喜剧演出：日历切场、选项、约定印章、眼部切入、名画框、总攻击、战绩。
// 全部是时间的纯函数，可任意 seek；图形均为自绘，不含任何游戏的素材或 logo。
// 用法：scene.fx / line.fx 里写 {type:'heist_*', at, dur, …}；fromEnd 表示从本句/本场末尾往前数。
import {MIRAI, drawMiraiBar} from './mirai_fx.js';
import {RUBY_FX} from './ruby_fx.js';
const W = 1920, H = 1080, TAU = Math.PI * 2;
const RED = '#d8061c', INK = '#0b0a0d', PAPER = '#fbf7ef';
const ZH = '"Noto Sans SC","Microsoft YaHei",sans-serif', NUM = 'Impact,"Noto Sans SC",sans-serif';
const clamp = (x, a = 0, b = 1) => Math.max(a, Math.min(b, x));
const out = x => 1 - (1 - clamp(x)) ** 4;
const inn = x => clamp(x) ** 3;
const slam = x => { const p = clamp(x) - 1; return 1 + 2.4 * p ** 3 + 1.4 * p ** 2; };
function hash(seed, i) {
  let n = Math.imul(i + 1, 0x9e3779b1) ^ Math.imul(seed + 7, 0x85ebca6b);
  n = Math.imul(n ^ (n >>> 16), 0x7feb352d); n = Math.imul(n ^ (n >>> 15), 0x846ca68b);
  return ((n ^ (n >>> 16)) >>> 0) / 4294967296;
}
const poly = (ctx, pts, fill) => {
  ctx.beginPath(); pts.forEach(([x, y], i) => i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)); ctx.closePath();
  if (fill) { ctx.fillStyle = fill; ctx.fill(); }
};
// 平行四边形；k 为每像素高度的水平错位
const slab = (ctx, x, y, w, h, k, fill) => poly(ctx, [[x + k * h, y], [x + w + k * h, y], [x + w, y + h], [x, y + h]], fill);
function luminance(hex) {
  const n = parseInt(String(hex).slice(1), 16); return (.299 * (n >> 16) + .587 * (n >> 8 & 255) + .114 * (n & 255)) / 255;
}

const tiles = new Map();
function halftone(ctx, color, alpha, {x = 0, y = 0, w = W, h = H, from = 'right', step = 26} = {}) {
  const key = [color, w, h, from, step].join();
  let tile = tiles.get(key);
  if (!tile) {
    tile = Object.assign(document.createElement('canvas'), {width: w, height: h});
    const c = tile.getContext('2d'); c.fillStyle = color;
    for (let r = 0, yy = 0; yy < h + step; r++, yy += step * .5) for (let xx = r % 2 ? step / 2 : 0; xx < w + step; xx += step) {
      const u = from === 'right' ? xx / w : from === 'left' ? 1 - xx / w : from === 'bottom' ? yy / h : 1 - yy / h;
      const rad = step * .42 * clamp(u * 1.35 - .3); if (rad > .6) { c.beginPath(); c.arc(xx, yy, rad, 0, TAU); c.fill(); }
    }
    tiles.set(key, tile);
  }
  ctx.save(); ctx.globalAlpha *= alpha; ctx.drawImage(tile, x, y); ctx.restore();
}

/** 剪报字：每个字一张小纸片，底色、倾角、大小各不同。返回总宽。 */
function cutout(ctx, text, x, y, size, {seed = 1, align = 'left', gap = .04, reveal = 1, font = ZH, scheme = ['ink', 'paper', 'red'], max} = {}) {
  const chars = Array.from(text); ctx.save(); ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
  const cells = chars.map((ch, i) => {
    const s = size * (.9 + hash(seed, i) * .26); ctx.font = `900 ${s}px ${font}`;
    return {ch, s, w: ch === ' ' ? size * .35 : ctx.measureText(ch).width + s * .2};
  });
  let total = cells.reduce((a, c) => a + c.w + size * gap, -size * gap);
  const fit = max && total > max ? max / total : 1;
  ctx.translate(x - (align === 'center' ? total * fit / 2 : align === 'right' ? total * fit : 0), y); ctx.scale(fit, fit);
  let cx = 0;
  cells.forEach((c, i) => {
    const p = clamp(reveal * (chars.length + 3) / 4 - i / 4 * 1); const mid = cx + c.w / 2; cx += c.w + size * gap;
    if (c.ch === ' ' || p <= 0) return;
    const kind = scheme[(i + Math.floor(hash(seed, 50 + i) * 1.6)) % scheme.length];
    const bg = kind === 'ink' ? INK : kind === 'red' ? RED : PAPER, fg = kind === 'paper' ? INK : PAPER;
    ctx.save(); ctx.translate(mid, (hash(seed, 20 + i) - .5) * size * .14); ctx.rotate((hash(seed, 30 + i) - .5) * .2);
    const z = 1 + (1 - out(p)) * .9; ctx.scale(z, z); ctx.globalAlpha *= clamp(p * 3);
    const a = c.w * .53, b = c.s * .6, j = k => (hash(seed, 60 + i * 8 + k) - .5) * size * .13;
    const shape = [[-a + j(0), -b + j(1)], [a + j(2), -b + j(3)], [a + j(4), b + j(5)], [-a + j(6), b + j(7)]];
    poly(ctx, shape.map(([px, py]) => [px + size * .05, py + size * .06]), 'rgba(0,0,0,.45)'); poly(ctx, shape, bg);
    ctx.lineWidth = Math.max(2, size * .03); ctx.strokeStyle = kind === 'paper' ? INK : PAPER; ctx.stroke();
    ctx.font = `900 ${c.s}px ${font}`; ctx.fillStyle = fg; ctx.fillText(c.ch, 0, c.s * .04); ctx.restore();
  });
  ctx.restore(); return total * fit;
}

function label(ctx, text, x, y, size, {fill = PAPER, align = 'left', weight = 900, font = ZH, max, stroke} = {}) {
  ctx.save(); ctx.font = `${weight} ${size}px ${font}`; ctx.textAlign = align; ctx.textBaseline = 'middle';
  if (stroke) { ctx.lineJoin = 'round'; ctx.lineWidth = size * .2; ctx.strokeStyle = stroke; ctx.strokeText(text, x, y, max); }
  ctx.fillStyle = fill; ctx.fillText(text, x, y, max); ctx.restore();
}
function burst(ctx, x, y, r, n, seed, fill, depth = .62) {
  poly(ctx, Array.from({length: n * 2}, (_, i) => {
    const a = i / n / 2 * TAU + hash(seed, i) * .12, d = r * (i % 2 ? depth : 1) * (.86 + hash(seed, 90 + i) * .28);
    return [x + Math.cos(a) * d, y + Math.sin(a) * d];
  }), fill);
}
// 24 号格子里越堆越高的便签；colors 为已答应的人的代表色
function notePile(ctx, colors, cx, floor, {size = 92, span = 330, drop = 1} = {}) {
  const per = 4, n = colors.length;
  colors.forEach((color, i) => {
    const last = i === n - 1, p = last ? out(drop) : 1; if (last && drop <= 0) return;
    const row = Math.floor(i / per), col = i % per;
    const x = cx - span / 2 + (col + .5) * span / per + (hash(5, i) - .5) * 46, y = floor - size * .42 - row * size * .5 - (1 - p) * 420;
    ctx.save(); ctx.translate(x, y); ctx.rotate((hash(6, i) - .5) * .7 + (1 - p) * .8);
    ctx.fillStyle = 'rgba(0,0,0,.35)'; ctx.fillRect(-size / 2 + 5, -size / 2 + 7, size, size);
    ctx.fillStyle = color; ctx.fillRect(-size / 2, -size / 2, size, size);
    ctx.fillStyle = luminance(color) > .45 ? 'rgba(0,0,0,.62)' : 'rgba(255,255,255,.8)';
    for (const [k, w] of [[0, .62], [1, .74], [2, .46]]) ctx.fillRect(-size * .36, -size * .2 + k * size * .2, size * w, size * .07);
    ctx.restore();
  });
}

/** 日历切场：日期砸进来，右侧 24 号格子里堆着之前答应的便签。 */
function datePaint(ctx, f, t, dur) {
  const close = inn((t - (dur - .32)) / .32), open = out(t / .22), k = -.22;
  ctx.save();
  poly(ctx, [[-400 + close * 2700, -10], [-400 + open * 2800, -10], [-640 + open * 2800, H + 10], [-640 + close * 2700, H + 10]]); ctx.clip();
  ctx.fillStyle = INK; ctx.fillRect(0, 0, W, H); halftone(ctx, '#2a1216', 1, {from: 'left', step: 30});
  slab(ctx, -200 + (1 - out((t - .06) / .3)) * -1600, 330, 1560, 420, k, RED); halftone(ctx, '#8f0011', .75, {x: 0, y: 330, w: 1340, h: 420, from: 'left', step: 24});
  slab(ctx, -200, 762, 1380 * out((t - .12) / .3), 16, k, PAPER);
  const p = slam((t - .1) / .26);
  if (t > .1) {
    ctx.save(); ctx.translate(120, 548); ctx.rotate(-.045); ctx.scale(2 - p, 2 - p); ctx.globalAlpha = clamp((t - .1) * 12);
    label(ctx, f.date, 14, 16, 400, {font: NUM, weight: 400, fill: INK}); label(ctx, f.date, 0, 0, 400, {font: NUM, weight: 400}); ctx.restore();
  }
  if (f.time) { slab(ctx, 150, 236, 70 + Array.from(f.time).length * 52, 78, k, PAPER); label(ctx, f.time, 200, 277, 50, {fill: INK}); }
  if (f.name) cutout(ctx, f.name, 150, 892, 128, {seed: f.seed ?? 3, reveal: (t - .28) / .34, max: 1010});
  // 24 号格子
  const q = out((t - .16) / .3), x = 1560 + (1 - q) * 600;
  ctx.save(); ctx.translate(x, 560); ctx.rotate(.05); ctx.fillStyle = PAPER; ctx.fillRect(-215, -400, 430, 800);
  ctx.fillStyle = RED; ctx.fillRect(-215, -400, 430, 150); label(ctx, '12/24', 0, -322, 112, {font: NUM, weight: 400, align: 'center'});
  ctx.fillStyle = 'rgba(0,0,0,.08)'; for (let i = 0; i < 6; i++) ctx.fillRect(-190, -170 + i * 92, 380, 3);
  notePile(ctx, f.pins || [], 0, 392, {size: 100, span: 350});
  if (!f.pins?.length) label(ctx, '空', 0, 90, 170, {fill: 'rgba(0,0,0,.12)', align: 'center'});
  ctx.restore(); ctx.restore();
}

/** 选项：光标来回跳，最后按下去。锁住的项显示理由。 */
function choicePaint(ctx, f, t, dur) {
  const a = Math.min(out(t / .2), 1 - inn((t - (dur - .22)) / .22)), opts = f.options || [], pick = f.pick ?? 0, at = dur - .62;
  ctx.save(); ctx.fillStyle = `rgba(8,4,7,${.62 * a})`; ctx.fillRect(0, 0, W, H); ctx.globalAlpha = a; halftone(ctx, '#b00015', .6, {from: 'right', step: 34});
  const path = opts.map((_, i) => i).concat([1, 0, 2].filter(i => i < opts.length)), hop = t < at ? path[Math.floor(clamp((t - .35) / Math.max(.2, at - .35), 0, .999) * path.length)] : pick;
  if (f.prompt) { slab(ctx, 640, 150, 90 + Array.from(f.prompt).length * 50, 76, -.2, PAPER); label(ctx, f.prompt, 690, 190, 48, {fill: INK}); }
  opts.forEach((o, i) => {
    const row = typeof o === 'string' ? {text: o} : o, p = out((t - .08 - i * .07) / .26), on = i === hop, done = t >= at && i === pick;
    const y = 290 + i * 176, w = Math.max(720, Math.min(1180, 180 + Array.from(row.text).length * 62)), x = 560 + i * 44 + (1 - p) * 1500 - (on ? 46 : 0), pulse = done ? Math.sin(clamp((t - at) / .3) * Math.PI) * .06 : 0;
    ctx.save(); ctx.translate(x, y); ctx.rotate(-.035 + i * .012); ctx.scale(1 + pulse, 1 + pulse);
    if (on) slab(ctx, -18, -14, w + 60, 152, -.28, RED);
    slab(ctx, 0, 0, w, 124, -.28, on ? PAPER : INK); ctx.lineWidth = 5; ctx.strokeStyle = on ? INK : PAPER; ctx.stroke();
    label(ctx, row.text, 56, row.lock ? 44 : 64, 58, {fill: row.lock ? '#8d8790' : on ? INK : PAPER, max: w - 110});
    if (row.lock) { label(ctx, `✕ ${row.lock}`, 50, 96, 32, {fill: on ? RED : '#ff5a6a', max: w - 110}); ctx.fillStyle = '#8d8790'; ctx.fillRect(48, 42, Math.min(w - 120, Array.from(row.text).length * 58), 5); }
    if (on) { burst(ctx, -44, 62, 56, 7, 4 + Math.floor(t * 9) % 3, INK); burst(ctx, -44, 62, 38, 7, 4 + Math.floor(t * 9) % 3, RED); }
    ctx.restore();
  });
  ctx.restore();
}

/** 约定成立：印章砸在右上，连带便签掉进 24 号。 */
function dealPaint(ctx, f, t, dur) {
  const leave = inn((t - (dur - .25)) / .25), p = slam(t / .24), col = f.color || RED;
  ctx.save(); ctx.translate(1330 + leave * 900, 330); ctx.rotate(-.06); ctx.scale(2.2 - 1.2 * p, 2.2 - 1.2 * p); ctx.globalAlpha = clamp(t * 14);
  burst(ctx, 30, 0, 400, 15, 11, INK, .74); slab(ctx, -420, -104, 880, 208, -.2, RED); slab(ctx, -420, 112, 880, 14, -.2, col);
  ctx.save(); ctx.beginPath(); ctx.rect(-470, -104, 960, 208); ctx.clip(); halftone(ctx, '#8f0011', .8, {x: -470, y: -104, w: 960, h: 208, step: 20}); ctx.restore();
  cutout(ctx, f.title || '约定成立', -10, -2, 132, {seed: 21, align: 'center', scheme: ['paper', 'ink'], max: 760});
  if (f.n) { ctx.save(); ctx.translate(330, -168); ctx.rotate(.1); burst(ctx, 0, 0, 118, 11, 31, PAPER, .8); label(ctx, `×${f.n}`, 0, 4, 104, {font: NUM, weight: 400, fill: RED, align: 'center', max: 190}); ctx.restore(); }
  if (f.sub) { const n = Array.from(f.sub).length; slab(ctx, -330, 146, Math.min(760, 80 + n * 46), 72, -.2, PAPER); label(ctx, f.sub, -292, 184, 44, {fill: INK, max: 680}); }
  ctx.restore();
}

/** 眼部切入：faces 一到三人，斜条带里只露眼睛。 */
function eyeStrip(ctx, img, x, y, w, h, color, p, {tilt = -.05, bias = 0, dark = 0} = {}) {
  ctx.save(); ctx.translate(x + w / 2, y + h / 2); ctx.rotate(tilt); ctx.scale(1, Math.max(.02, p));
  poly(ctx, [[-w / 2, -h / 2 + 16], [w / 2, -h / 2 - 12], [w / 2, h / 2 - 14], [-w / 2, h / 2 + 12]]); ctx.fillStyle = PAPER; ctx.fill();
  poly(ctx, [[-w / 2, -h / 2 + 28], [w / 2, -h / 2], [w / 2, h / 2 - 26], [-w / 2, h / 2]]); ctx.clip();
  ctx.fillStyle = color; ctx.fillRect(-w / 2, -h, w, 2 * h); halftone(ctx, INK, .5, {x: -w / 2, y: -h / 2, w: Math.ceil(w), h: Math.ceil(h), from: 'left', step: 22});
  // 抠脸图 1200×800，眼线统一在 0.55 高（align_eyes.py）
  if (img) { const s = Math.max(w / 1200 * .86, h / 300), iw = 1200 * s, ih = 800 * s; ctx.drawImage(img, -iw / 2 + bias, -ih * .55, iw, ih); }
  if (dark) { ctx.fillStyle = `rgba(10,0,4,${dark})`; ctx.fillRect(-w, -h, 2 * w, 2 * h); }
  ctx.restore();
}
function cutinPaint(ctx, f, t, dur, imgs) {
  const n = imgs.length, leave = inn((t - (dur - .2)) / .2), h = n > 1 ? 250 : 330, y0 = 400 - n * (h + 12) / 2 + (n > 1 ? 30 : 0);
  ctx.save(); ctx.fillStyle = `rgba(10,0,4,${.38 * (1 - leave) * out(t / .15)})`; ctx.fillRect(0, 0, W, H);
  imgs.forEach((im, i) => {
    const p = out((t - i * .09) / .18) * (1 - leave), dir = i % 2 ? 1 : -1;
    eyeStrip(ctx, im, -120 + dir * (1 - p) * 700, y0 + i * (h + 14), W + 240, h, f.colors?.[i] || RED, p, {tilt: i % 2 ? .035 : -.05, bias: -dir * (t * 26)});
  });
  if (f.text) cutout(ctx, f.text, 960, y0 + n * (h + 14) + 66, 96, {seed: 8, align: 'center', reveal: (t - .15) / .25, max: 1500});
  ctx.restore();
}

/** 视线墙：29 条眼睛一条条合拢，正中留给当事人。 */
function wallPaint(ctx, f, t, dur, imgs) {
  const cols = 3, rows = Math.ceil(imgs.length / cols), rh = H / rows, cw = W / cols, span = f.fill ?? dur * .62;
  ctx.save(); ctx.fillStyle = `rgba(6,0,3,${.8 * out(t / .5)})`; ctx.fillRect(0, 0, W, H);
  const order = imgs.map((_, i) => i).sort((a, b) => hash(3, a) - hash(3, b));
  order.forEach((i, k) => {
    const s = k / imgs.length; const st = span * (1 - (1 - s) ** 1.9), p = out((t - st) / .16); if (p <= 0) return;
    const last = Math.floor(i / cols) === rows - 1, count = imgs.length - (rows - 1) * cols, w = last ? W / count : cw, c = i % cols;
    eyeStrip(ctx, imgs[i], c * w - 12, Math.floor(i / cols) * rh - 4, w + 24, rh + 6, f.colors?.[i] || RED, p, {tilt: -.018, dark: .1});
  });
  const z = clamp((t - span) / .3); if (z > 0 && f.text) { slab(ctx, 190, 432, 1540 * out(z), 216, -.2, INK); cutout(ctx, f.text, 960, 540, 150, {seed: 14, align: 'center', reveal: z * 1.6, max: 1360}); }
  ctx.restore();
}

/** 世界名画：当前画面缩进金框，挂上美术馆的墙。 */
let snap;
function framePaint(ctx, f, t, dur, imgs, {canvas}) {
  const p = out((t - (f.delay ?? .5)) / .7); if (p <= 0) return;
  snap ??= document.createElement('canvas'); if (snap.width !== canvas.width) { snap.width = canvas.width; snap.height = canvas.height; }
  const pen = snap.getContext('2d'); pen.globalCompositeOperation = 'copy'; pen.drawImage(canvas, 0, 0);
  const w = W - (W - 1000) * p, h = w * 9 / 16, x = (W - w) / 2, y = 76 * p;
  ctx.save(); const wall = ctx.createLinearGradient(0, 0, 0, H); wall.addColorStop(0, '#4b1a20'); wall.addColorStop(.82, '#35090f'); wall.addColorStop(.821, '#20130f'); wall.addColorStop(1, '#100907');
  ctx.fillStyle = wall; ctx.fillRect(0, 0, W, H); ctx.fillStyle = 'rgba(255,235,200,.035)'; for (let i = 0; i < 24; i++) ctx.fillRect(i * 84, 0, 34, H * .82);
  const lamp = ctx.createRadialGradient(960, 250, 60, 960, 440, 980); lamp.addColorStop(0, 'rgba(255,226,170,.5)'); lamp.addColorStop(1, 'rgba(0,0,0,.55)'); ctx.fillStyle = lamp; ctx.fillRect(0, 0, W, H);
  const b = 58 * p; ctx.shadowColor = 'rgba(0,0,0,.7)'; ctx.shadowBlur = 50; ctx.shadowOffsetY = 24;
  for (const [d, c0, c1] of [[b, '#f6dd92', '#7d5317'], [b * .72, '#8f6320', '#e9c56d'], [b * .34, '#fff0b8', '#a87526']]) {
    const g = ctx.createLinearGradient(x - d, y - d, x + w + d, y + h + d); g.addColorStop(0, c0); g.addColorStop(.5, c1); g.addColorStop(1, c0);
    ctx.fillStyle = g; ctx.fillRect(x - d, y - d, w + 2 * d, h + 2 * d); ctx.shadowColor = 'transparent';
  }
  ctx.fillStyle = 'rgba(70,40,8,.55)'; if (p > .6) for (let i = 0; i < 26; i++) { const u = (i + .5) / 26; for (const yy of [y - b * .53, y + h + b * .53]) { ctx.beginPath(); ctx.arc(x - b / 2 + u * (w + b), yy, 6, 0, TAU); ctx.fill(); } }
  ctx.drawImage(snap, x, y, w, h);
  // 第二张图：同一构图的古典油画版，挂稳之后慢慢「变成」真迹
  if (imgs[0]) { ctx.globalAlpha = clamp((t - (f.delay ?? .5) - .5) / .8); ctx.drawImage(imgs[0], x, y, w, h); }
  ctx.globalAlpha = .14 * p; ctx.globalCompositeOperation = 'multiply'; ctx.fillStyle = '#c79a52'; ctx.fillRect(x, y, w, h); ctx.globalCompositeOperation = 'source-over';
  const q = clamp((t - (f.delay ?? .5) - .55) / .4); ctx.globalAlpha = q;
  if (q > 0) {
    const py = y + h + 72; ctx.fillStyle = '#d9b565'; ctx.fillRect(700, py, 520, 118); ctx.fillStyle = '#f3dfa6'; ctx.fillRect(706, py + 6, 508, 106);
    ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.fillStyle = '#33210b'; ctx.font = '700 44px "Noto Serif SC",serif'; ctx.fillText(f.title || '《请相信我》', 960, py + 42, 480);
    ctx.font = '500 24px "Noto Serif SC",serif'; ctx.fillText(f.meta || '布面 · 冷汗　283 事务所藏', 960, py + 86, 480);
  }
  ctx.restore();
}

/** 总攻击收尾：红底、29 个黑影、白色斩痕、剪报大字。 */
function finishPaint(ctx, f, t, dur, imgs) {
  const p = out(t / .16), flash = 1 - clamp(t / .14), leave = inn((t - (dur - .3)) / .3);
  ctx.save(); ctx.fillStyle = RED; ctx.fillRect(0, 0, W, H); halftone(ctx, '#7d000f', .9, {from: 'bottom', step: 32});
  for (let i = 0; i < 22; i++) { const a = i / 22 * TAU + .07; poly(ctx, [[960, 470], [960 + Math.cos(a) * 1700, 470 + Math.sin(a) * 1700], [960 + Math.cos(a + .09) * 1700, 470 + Math.sin(a + .09) * 1700]], 'rgba(20,0,4,.22)'); }
  imgs.forEach((im, i) => {
    const row = i < 14 ? 0 : 1, n = row ? imgs.length - 14 : 14, c = row ? i - 14 : i, s = row ? .34 : .27, x = (c + .5) * W / n - 600 * s, y = (row ? 800 : 690) - 800 * s + (1 - p) * 320 - Math.abs(Math.sin(t * 7 + i)) * 5;
    ctx.save(); ctx.shadowColor = PAPER; ctx.shadowBlur = row ? 7 : 4; ctx.drawImage(silhouette(im), x, y, 1200 * s, 800 * s); ctx.restore();
  });
  ctx.fillStyle = INK; ctx.fillRect(0, 798, W, 290);
  for (const [i, [x0, y0, x1, y1]] of [[-100, 760, 2000, 130], [-80, 180, 2000, 720], [300, 1100, 1500, -60]].entries()) {
    const q = out((t - .1 - i * .09) / .14); if (q <= 0) continue; const wd = 30 * (1 - clamp((t - .35 - i * .09) / .5) * .7), dx = x1 - x0, dy = y1 - y0, l = Math.hypot(dx, dy), nx = -dy / l * wd, ny = dx / l * wd;
    poly(ctx, [[x0, y0], [x0 + dx * q * .5 + nx, y0 + dy * q * .5 + ny], [x0 + dx * q, y0 + dy * q], [x0 + dx * q * .5 - nx, y0 + dy * q * .5 - ny]], PAPER);
  }
  cutout(ctx, f.title || '说教完毕', 960, 300, 250, {seed: 17, align: 'center', scheme: ['ink', 'paper'], reveal: (t - .4) / .3, max: 1600});
  if (f.sub && t > .75) { slab(ctx, 560, 480, 800 * out((t - .75) / .2), 78, -.2, INK); if (t > .85) label(ctx, f.sub, 960, 521, 44, {align: 'center', max: 720}); }
  ctx.fillStyle = `rgba(255,255,255,${flash})`; ctx.fillRect(0, 0, W, H); ctx.fillStyle = `rgba(0,0,0,${leave})`; ctx.fillRect(0, 0, W, H); ctx.restore();
}
const shades = new WeakMap();
function silhouette(im) {
  let c = shades.get(im); if (c) return c; c = Object.assign(document.createElement('canvas'), {width: 600, height: 400});
  const p = c.getContext('2d'); p.drawImage(im, 0, 0, 600, 400); p.globalCompositeOperation = 'source-in'; p.fillStyle = INK; p.fillRect(0, 0, 600, 400); shades.set(im, c); return c;
}

/** 片尾战绩：29 份划掉，1 份画圈。 */
function resultPaint(ctx, f, t, dur) {
  const a = out(t / .25), leave = inn((t - (dur - .5)) / .5), rows = f.names || [], cols = 6;
  ctx.save(); ctx.fillStyle = `rgba(11,10,13,${a})`; ctx.fillRect(0, 0, W, H); halftone(ctx, '#3a0d14', a, {from: 'right', step: 30});
  slab(ctx, -100, 70, 1200 * a, 130, -.2, RED); cutout(ctx, f.title || '平安夜 战绩', 110, 136, 92, {seed: 5, scheme: ['paper', 'ink'], reveal: (t - .1) / .3});
  rows.forEach((name, i) => {
    const x = 130 + i % cols * 288, y = 278 + Math.floor(i / cols) * 92, st = .35 + i * .035; if (t < st) return;
    label(ctx, name, x, y, 46, {fill: '#d8d2d4', max: 250}); const q = out((t - st - .06) / .12); ctx.fillStyle = RED; ctx.save(); ctx.translate(x - 12, y); ctx.rotate(-.05); ctx.fillRect(0, -5, Math.min(250, Array.from(name).length * 48 + 16) * q, 9); ctx.restore();
  });
  const k = slam((t - 1.75) / .26); if (t > 1.75) {
    ctx.save(); ctx.translate(960, 872); ctx.rotate(-.03); ctx.scale(1.8 - .8 * k, 1.8 - .8 * k); slab(ctx, -720, -90, 1440, 180, -.2, PAPER); cutout(ctx, f.winner || '天井社长', -300, 0, 120, {seed: 9, align: 'center', scheme: ['red', 'ink'], max: 620});
    label(ctx, f.verdict || '唯一赴约', 330, 0, 92, {fill: INK, align: 'center', max: 520}); ctx.restore();
  }
  ctx.fillStyle = `rgba(0,0,0,${leave})`; ctx.fillRect(0, 0, W, H); ctx.restore();
}

/** 右上角小账本：始终提醒观众他已经欠了多少。 */
function ledgerPaint(ctx, f, t, dur) {
  const a = Math.min(out(t / .3), 1 - clamp((t - dur + .3) / .3)), x = 1640 + (1 - a) * 360;
  ctx.save(); ctx.translate(x, 44); ctx.rotate(.02); slab(ctx, 0, 0, 236, 84, -.2, INK); slab(ctx, 8, 84, 220, 9, -.2, RED);
  label(ctx, '12/24 夜', 20, 30, 27, {max: 120}); label(ctx, f.sub || '已约', 12, 63, 24, {fill: '#c9c2c5', max: 110}); label(ctx, String(f.n ?? 0), 176, 44, 70, {font: NUM, weight: 400, fill: '#ff3246', align: 'center', max: 80}); ctx.restore();
}

/** 坏结局：门里的灯灭掉 → BAD END 大字 → 倒带，承认只是遐想。 */
function badPaint(ctx, f, t, dur) {
  const rw = dur - 1.5, off = clamp((t - .5) / .06) * .93; ctx.save();
  ctx.fillStyle = `rgba(4,3,7,${off})`; ctx.fillRect(0, 0, W, H);
  if (t > 1.25) {
    const a = out((t - 1.25) / .2); halftone(ctx, '#4a0711', a * .9, {from: 'bottom', step: 30});
    slab(ctx, -80, 330, 2100 * a, 250, -.16, RED); cutout(ctx, f.title || 'BAD END', 960, 455, 230, {seed: 21, align: 'center', scheme: ['paper', 'ink'], reveal: (t - 1.3) / .35, max: 1500});
    if (t > 2.3) { const b = out((t - 2.3) / .25); slab(ctx, 420, 650, 1080 * b, 118, -.2, PAPER); if (t > 2.42) label(ctx, f.sub || '这下制作人可惨了……', 960, 710, 72, {fill: INK, align: 'center', max: 960}); }
  }
  if (t > rw) { // 倒带：把当前画面横向撕开、抖动
    const c = ctx.canvas, k = c.width / W, q = (t - rw) / 1.5, fr = Math.floor(t * 30); snapA.width = c.width; snapA.height = c.height; snapA.getContext('2d').drawImage(c, 0, 0);
    for (let i = 0; i < 27; i++) { const y = i * 40, dx = (hash(fr, i) - .5) * (60 + 260 * (hash(fr + 9, i) > .8)); ctx.drawImage(snapA, 0, y * k, c.width, 40 * k, dx, y, W, 40); }
    const band = (1 - q * 2.2 % 1) * 1300 - 120; ctx.fillStyle = 'rgba(235,235,245,.2)'; ctx.fillRect(0, band, W, 90); ctx.fillStyle = 'rgba(255,255,255,.35)';
    for (let i = 0; i < 70; i++) ctx.fillRect(hash(fr, i + 50) * W, band + hash(fr, i + 200) * 110 - 10, 40 + hash(fr, i + 400) * 160, 3);
    ctx.fillStyle = 'rgba(0,0,0,.18)'; for (let y = 0; y < H; y += 6) ctx.fillRect(0, y, W, 2);
    for (const s of [0, 1]) poly(ctx, [[150 + s * 62, 92], [150 + s * 62, 168], [90 + s * 62, 130]], PAPER);
    label(ctx, '倒带', 240, 132, 62, {stroke: INK}); slab(ctx, 470, 846, 980, 104, -.2, INK); label(ctx, f.note || '以上，均为制作人的遐想', 960, 899, 58, {align: 'center', max: 860});
  }
  ctx.restore();
}
const snapA = typeof document === 'undefined' ? null : document.createElement('canvas');

/** 角标：左上角一条短横幅。 */
function tagPaint(ctx, f, t, dur) {
  const a = Math.min(out(t / .25), 1 - clamp((t - dur + .25) / .25)); ctx.save(); ctx.translate(-700 * (1 - a), 0);
  slab(ctx, -40, 64, 400, 92, -.2, RED); label(ctx, f.title || '真结局', 44, 112, 58, {max: 280}); slab(ctx, 340, 76, 560, 72, -.2, INK); label(ctx, f.sub || '实际发生的事', 372, 113, 40, {max: 480}); ctx.restore();
}

/** 片长进度条：每段一格，走过的格子亮起本人颜色。segments: [{scene, label, color}]，scene 为场序号。 */
export function drawHeistBar(ctx, bar, time, scenes, total) {
  if (bar.style === 'mirai') return drawMiraiBar(ctx, bar, time, scenes, total);
  const seg = bar.segments || [], h = bar.height || 26, y = H - h; if (!seg.length || !(total > 0)) return;
  ctx.save(); ctx.globalAlpha = 1; ctx.filter = 'none'; ctx.fillStyle = 'rgba(11,10,13,.86)'; ctx.fillRect(0, y, W, h);
  const at = i => i < seg.length ? scenes[seg[i].scene].start / total * W : W, now = clamp(time / total) * W;
  seg.forEach((s, i) => {
    const x0 = i ? at(i) : 0, x1 = at(i + 1), on = now >= x0, w = x1 - x0; if (on) { ctx.fillStyle = s.color; ctx.fillRect(x0, y + 2, Math.min(now, x1) - x0, h - 2); }
    const cur = on && now < x1, fill = on && (!cur || now > (x0 + x1) / 2) ? (luminance(s.color) > .55 ? INK : PAPER) : cur ? PAPER : '#8d868c';
    label(ctx, s.label, (x0 + x1) / 2, y + h / 2 + 1, 17, {fill, align: 'center', weight: cur ? 900 : 700, max: w - 6, stroke: cur && now <= (x0 + x1) / 2 ? INK : undefined});
    ctx.fillStyle = 'rgba(11,10,13,.9)'; if (i) ctx.fillRect(x0 - 1, y, 2, h);
  });
  ctx.fillStyle = '#ffffff'; ctx.fillRect(now - 2, y - 5, 4, h + 5); ctx.restore();
}

const painters = new Map(Object.entries({
  heist_bad: badPaint, heist_tag: tagPaint,
  heist_date: datePaint, heist_choice: choicePaint, heist_deal: dealPaint, heist_cutin: cutinPaint, heist_wall: wallPaint,
  heist_frame: framePaint, heist_finish: finishPaint, heist_result: resultPaint, heist_ledger: ledgerPaint, ...MIRAI, ...RUBY_FX,
}));
export const isHeistFx = type => painters.has(type);
/** 全屏卡片（cover:true）正在画时，对白框让位。 */
export const fxCovers = (effects, sceneTime) => effects.some(f => { if (!f.cover) return false; const end = f.scopeEnd ?? Infinity, s = f.fromEnd == null ? Number(f.at) || 0 : end - f.fromEnd; return sceneTime >= s && sceneTime < s + (f.dur ?? end - s); });

/** load(url) 须返回可绘制图片；缺图直接报错，不悄悄画空条。 */
export async function drawHeistFx(ctx, sceneTime, effects, {canvas, load}) {
  for (const f of effects) {
    const paint = painters.get(f.type); if (!paint) continue;
    const end = f.scopeEnd ?? Infinity, start = f.fromEnd == null ? Number(f.at) || 0 : end - f.fromEnd, dur = f.dur ?? end - start - (f.tail || 0), t = sceneTime - start;
    if (!(dur > 0) || t < -1e-9 || t >= dur) continue;
    const imgs = await Promise.all((f.faces || []).map(u => load(u)));
    ctx.save(); ctx.filter = 'none'; ctx.globalAlpha = 1; paint(ctx, f, Math.max(0, t), dur, imgs, {canvas}); ctx.restore();
  }
}
