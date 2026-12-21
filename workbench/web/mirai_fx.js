// 「未来日记 × 寒蝉」演出：日记页切场、电流噪声变脸、DEAD END 预告、改写、突破计数，以及每人一个的招牌画面。
// 全是时间的纯函数，可任意 seek；图形自绘。由 heist_fx.js 的 painters 表统一调度。
const W = 1920, H = 1080, TAU = Math.PI * 2;
const RED = '#e0102a', BLOOD = '#7d0414', INK = '#060507', PAPER = '#f3efe9';
const MIN = '"Noto Serif SC","Source Han Serif SC","SimSun",serif', SAN = '"Noto Sans SC","Microsoft YaHei",sans-serif', NUM = 'Bahnschrift,"Noto Sans SC",sans-serif';
const clamp = (x, a = 0, b = 1) => Math.max(a, Math.min(b, x));
const ease = x => 1 - (1 - clamp(x)) ** 3;
const hash = (s, i) => { let n = Math.imul(i + 1, 0x9e3779b1) ^ Math.imul(s + 7, 0x85ebca6b); n = Math.imul(n ^ (n >>> 16), 0x7feb352d); n = Math.imul(n ^ (n >>> 15), 0x846ca68b); return ((n ^ (n >>> 16)) >>> 0) / 4294967296; };
const lum = hex => { const n = parseInt(String(hex).slice(1), 16); return (.299 * (n >> 16) + .587 * (n >> 8 & 255) + .114 * (n & 255)) / 255; };
/** 深色角色色在黑底上看不见，往亮里提。 */
const onDark = hex => { const n = parseInt(String(hex || '#ffffff').slice(1), 16), k = clamp((.5 - lum(hex || '#ffffff')) * 1.5); return `rgb(${[n >> 16, n >> 8 & 255, n & 255].map(v => Math.round(v + (255 - v) * k)).join()})`; };
function put(ctx, text, x, y, size, {font = SAN, weight = 700, fill = PAPER, align = 'left', max, glow, alpha = 1, spacing = 0} = {}) {
  ctx.save(); ctx.globalAlpha *= alpha; ctx.font = `${weight} ${size}px ${font}`; ctx.letterSpacing = spacing + 'px'; ctx.textAlign = align; ctx.textBaseline = 'middle'; ctx.fillStyle = fill;
  const w = ctx.measureText(text).width, k = max && w > max ? max / w : 1; ctx.translate(x, y); ctx.scale(k, k); if (glow) { ctx.shadowColor = glow; ctx.shadowBlur = size * .45; }
  ctx.fillText(text, 0, 0); ctx.restore(); return w * k;
}
const typed = (s, t, cps = 26) => Array.from(s).slice(0, Math.max(0, Math.floor(t * cps))).join('');
const cv = (w, h) => Object.assign(document.createElement('canvas'), {width: w, height: h});
let grain = null;
function grains() {
  if (grain) return grain; grain = [];
  for (let k = 0; k < 8; k++) { const c = cv(480, 270), x = c.getContext('2d'), d = x.createImageData(480, 270); for (let i = 0; i < 480 * 270; i++) { const r = hash(k * 31 + 3, i), row = hash(k + 90, Math.floor(i / 480)); const v = r * 255 * (row > .82 ? 1.2 : .75); d.data.set([v, v, v, 255], i * 4); } x.putImageData(d, 0, 0); grain.push(c); }
  return grain;
}
const snap = typeof document === 'undefined' ? null : document.createElement('canvas');
/** 电流花屏：把当前画面横向撕开，盖颗粒和色带。k 0–1。 */
function staticNoise(ctx, canvas, t, k, seed = 0) {
  if (k <= 0) return; const fr = Math.floor(t * 30) + seed * 97, s = canvas.width / W;
  snap.width = canvas.width; snap.height = canvas.height; snap.getContext('2d').drawImage(canvas, 0, 0);
  let y = 0; for (let i = 0; y < H; i++) { const h = 14 + hash(fr, i) * 90, dx = (hash(fr + 5, i) - .5) * (hash(fr + 9, i) > .62 ? 520 : 70) * k; ctx.drawImage(snap, 0, y * s, canvas.width, h * s, dx, y, W, h); y += h; }
  ctx.save(); ctx.imageSmoothingEnabled = false; ctx.globalAlpha = .18 + .62 * k * k; ctx.drawImage(grains()[fr % 8], 0, 0, W, H); ctx.globalAlpha = 1;
  ctx.globalCompositeOperation = 'screen'; for (let i = 0; i < 7; i++) if (hash(fr + 40, i) < k) { ctx.fillStyle = ['rgba(255,0,40,.5)', 'rgba(0,220,255,.32)', 'rgba(255,255,255,.4)'][i % 3]; ctx.fillRect(0, hash(fr + 60, i) * H, W, 3 + hash(fr + 80, i) * 34); }
  ctx.restore(); ctx.fillStyle = 'rgba(0,0,0,.28)'; for (let yy = 0; yy < H; yy += 4) ctx.fillRect(0, yy, W, 1.5);
}
function vignette(ctx, inner, outer, color) { const g = ctx.createRadialGradient(W / 2, H * .46, inner, W / 2, H * .46, outer); g.addColorStop(0, color.replace('A', '0')); g.addColorStop(1, color.replace('A', '.9')); ctx.fillStyle = g; ctx.fillRect(0, 0, W, H); }
const secs = s => { const [h, m] = String(s).split(':').map(Number); return h * 3600 + m * 60; }, two = n => String(Math.floor(n)).padStart(2, '0');
const ordinal = n => n + (n % 100 > 10 && n % 100 < 14 ? 'th' : ['th', 'st', 'nd', 'rd'][n % 10] || 'th');

/** 场级：失光时段的调色、左上角的时钟和突破数。spans=[{a,b,k}] 秒；clock=[起, 止]；n=已突破 */
function state(ctx, f, t, dur) {
  const s = (f.spans || []).find(x => t >= x.a && t < x.b);
  if (s) {
    const a = s.k === 'cold' ? 1 : ease((t - s.a) / .25); ctx.save();
    ctx.globalCompositeOperation = 'saturation'; ctx.fillStyle = `rgba(128,128,128,${.38 * a})`; ctx.fillRect(0, 0, W, H);
    ctx.globalCompositeOperation = 'multiply'; ctx.fillStyle = s.k === 'cold' ? '#8f93b4' : '#d99aa0'; ctx.globalAlpha = .72 * a; ctx.fillRect(0, 0, W, H); ctx.restore();
    const beat = s.k === 'cold' ? 0 : Math.exp(-((t - s.a) % 1.15) * 5) * .5 + Math.exp(-Math.abs(((t - s.a) % 1.15) - .28) * 9) * .25;
    ctx.save(); ctx.globalAlpha = a; vignette(ctx, 470 - beat * 110, 1180 - beat * 60, s.k === 'cold' ? 'rgba(4,5,16,A)' : 'rgba(48,0,8,A)'); ctx.globalAlpha = .05 * a; ctx.imageSmoothingEnabled = false; ctx.drawImage(grains()[Math.floor(t * 12) % 8], 0, 0, W, H); ctx.restore();
  }
  if (!f.clock || t < (f.from || 0)) return;
  const [c0, c1] = f.clock.map(secs), p = clamp((t - (f.from || 0)) / Math.max(1, dur - (f.from || 0))), now = c0 + (c1 - c0) * p, hot = s && s.k !== 'cold', a = ease((t - (f.from || 0)) / .3);
  ctx.save(); ctx.globalAlpha = a; ctx.fillStyle = 'rgba(6,5,7,.72)'; ctx.fillRect(40, 36, 424, 92); ctx.fillStyle = hot ? RED : onDark(f.color); ctx.fillRect(40, 36, 8, 92);
  put(ctx, `${two(now / 3600 % 24)}:${two(now / 60 % 60)}`, 68, 84, 66, {font: NUM, weight: 600, fill: hot ? '#ff5a68' : PAPER}); put(ctx, two(now % 60), 246, 95, 36, {font: NUM, weight: 400, fill: hot ? '#ff5a68' : '#b9b3bb'});
  put(ctx, '突破', 312, 60, 22, {fill: '#b9b3bb'}); const w = put(ctx, two(f.n || 0), 310, 98, 46, {font: NUM, weight: 600}); put(ctx, '/29', 314 + w, 104, 30, {font: NUM, weight: 400, fill: '#b9b3bb'}); ctx.restore();
}

/** 切场：日记翻到新的一页。 */
function log(ctx, f, t, dur, imgs, {canvas}) {
  const c = onDark(f.color), cut = clamp((t - dur + .16) / .16), face = imgs[0];
  ctx.fillStyle = INK; ctx.fillRect(0, 0, W, H);
  if (face) { const k = Math.max(1180 / face.width, 620 / face.height) * (1.04 + t * .02), w = face.width * k, h = face.height * k; ctx.save(); ctx.globalAlpha = .8 * ease(t / .4); ctx.filter = 'grayscale(1) contrast(1.3) brightness(.72)'; ctx.drawImage(face, 1330 - w / 2 + 30 * (1 - ease(t / .6)), 500 - h / 2, w, h); ctx.filter = 'none'; ctx.globalCompositeOperation = 'multiply'; ctx.globalAlpha = .55; ctx.fillStyle = c; ctx.fillRect(0, 0, W, H); ctx.restore(); }
  let g = ctx.createLinearGradient(560, 0, 1200, 0); g.addColorStop(0, INK); g.addColorStop(1, 'rgba(6,5,7,0)'); ctx.fillStyle = g; ctx.fillRect(0, 0, 1210, H); g = ctx.createLinearGradient(0, 700, 0, 900); g.addColorStop(0, 'rgba(6,5,7,0)'); g.addColorStop(1, INK); ctx.fillStyle = g; ctx.fillRect(0, 690, W, 390); g = ctx.createLinearGradient(0, 80, 0, 300); g.addColorStop(0, INK); g.addColorStop(1, 'rgba(6,5,7,0)'); ctx.fillStyle = g; ctx.fillRect(0, 0, W, 300);
  if (f.no) { ctx.save(); ctx.globalAlpha = .9 * ease(t / .3); ctx.strokeStyle = c; ctx.lineWidth = 3; ctx.font = `700 300px ${NUM}`; ctx.textAlign = 'right'; ctx.textBaseline = 'alphabetic'; ctx.strokeText(ordinal(f.no), 1850, 330); ctx.restore(); }
  put(ctx, f.time, 120 - 60 * (1 - ease(t / .25)), 260, 210, {font: NUM, weight: 600, alpha: ease(t / .2)}); put(ctx, f.place, 130, 408, 52, {weight: 500, fill: '#cfc9d1', alpha: ease((t - .1) / .2), max: 900});
  ctx.fillStyle = c; ctx.fillRect(130, 466, 760 * ease((t - .15) / .4), 5);
  if (f.diary) {
    put(ctx, f.name, 130, 530, 46, {weight: 500, fill: c, alpha: ease((t - .3) / .2)});
    put(ctx, `「${f.diary}」`, 92, 634, 128, {font: MIN, weight: 900, alpha: ease((t - .38) / .22), max: 1180}); put(ctx, f.power, 130, 744, 48, {weight: 500, alpha: ease((t - .55) / .25), max: 1300});
  }
  const L = typed(f.log || '', t - .75, 22); if (f.log) { ctx.fillStyle = 'rgba(255,255,255,.1)'; ctx.fillRect(0, 856, W, 104); put(ctx, '制作人的日记', 130, 908, 32, {weight: 500, fill: '#9c95a0', alpha: ease((t - .6) / .2)}); const w = put(ctx, L, 370, 908, 48, {font: MIN, weight: 700, alpha: t > .7 ? 1 : 0, max: 1400}); if (t > .7 && t % .5 < .3) { ctx.fillStyle = PAPER; ctx.fillRect(378 + w, 884, 4, 48); } }
  if (t < .14) staticNoise(ctx, canvas, t, .75 * (1 - t / .14), f.seed || 1); if (cut > 0) staticNoise(ctx, canvas, t, .5 * cut, 3);
}

/** 变脸：先花屏；long 版中段沉到黑底一行字，再花屏切回。 */
function noise(ctx, f, t, dur, imgs, {canvas}) {
  if (f.text) {
    if (t < .4) return staticNoise(ctx, canvas, t, .5 + .5 * clamp(t / .15), f.seed);
    if (t < dur - .22) { ctx.fillStyle = '#000'; ctx.fillRect(0, 0, W, H); const u = t - .4; put(ctx, typed(f.text, u + .02, 16), W / 2, H / 2, 84, {font: MIN, weight: 700, align: 'center', fill: u > dur - 1 ? '#ff3346' : PAPER, spacing: 10}); return; }
    return staticNoise(ctx, canvas, t, 1 - .5 * clamp((t - dur + .22) / .22), f.seed);
  }
  const p = t / dur; staticNoise(ctx, canvas, t, p < .25 ? .55 + p * 1.8 : 1 - .35 * hash(f.seed || 0, Math.floor(t * 12)) - .25 * clamp((p - .75) * 4), f.seed);
  if (t > .3 && t < .38) { ctx.fillStyle = '#8f0016'; ctx.fillRect(0, 0, W, H); } else if (t > dur - .17) { ctx.fillStyle = '#000'; ctx.fillRect(0, 0, W, H); }
}
/** 短噪点：清醒/回落。mode=white 是被惊醒的一下白闪 */
function blink(ctx, f, t, dur, imgs, {canvas}) { const p = t / dur; if (f.mode === 'white') { staticNoise(ctx, canvas, t, .5 * (1 - p), 5); ctx.fillStyle = `rgba(255,250,246,${.9 * (1 - p) ** 2})`; ctx.fillRect(0, 0, W, H); } else staticNoise(ctx, canvas, t, .85 * (1 - p), f.seed || 2); }

function bigEnd(ctx, text, x, y, size, t, seed = 1, fill = RED) {
  const p = clamp(t / .16), z = 1 + (1 - p) ** 2 * 1.2, fr = Math.floor(t * 30), j = t < .5 ? (1 - t / .5) * 16 : hash(seed, fr) > .93 ? 10 : 0; ctx.save(); ctx.globalAlpha = clamp(p * 2); ctx.translate(x + (hash(seed, fr) - .5) * j, y + (hash(seed + 3, fr) - .5) * j); ctx.scale(z, z);
  if (j) { ctx.save(); ctx.globalCompositeOperation = 'screen'; put(ctx, text, -j, 0, size, {font: MIN, weight: 900, align: 'center', fill: 'rgba(0,200,255,.5)', spacing: size * .06}); ctx.restore(); }
  put(ctx, text, 0, 0, size, {font: MIN, weight: 900, align: 'center', fill, glow: 'rgba(224,16,42,.65)', spacing: size * .06}); ctx.restore();
}
/** DEAD END 预告：日记上的一行字，然后落章。 */
function dead(ctx, f, t, dur, imgs, {canvas}) {
  ctx.fillStyle = '#050304'; ctx.fillRect(0, 0, W, H); ctx.save(); ctx.globalAlpha = .12; ctx.imageSmoothingEnabled = false; ctx.drawImage(grains()[Math.floor(t * 15) % 8], 0, 0, W, H); ctx.restore();
  ctx.fillStyle = 'rgba(224,16,42,.16)'; for (let i = 0; i < 13; i++) ctx.fillRect(220, 150 + i * 66, 1480, 2);
  const slam = f.slam ?? Math.min(1.05, dur * .5); put(ctx, f.time, 250, 290, 108, {font: NUM, weight: 600, fill: '#ff5262', alpha: ease(t / .1)}); put(ctx, typed(f.text, t - .08, 34), 250, 424, 78, {font: MIN, weight: 700, max: 1420});
  if (t > slam) { const u = t - slam; if (u < .1) { ctx.fillStyle = RED; ctx.fillRect(0, 0, W, H); } bigEnd(ctx, 'DEAD END', W / 2, 715, 270, u, 4, u < .1 ? '#000' : RED); }
  if (t < .1) staticNoise(ctx, canvas, t, .8, 8); vignette(ctx, 620, 1250, 'rgba(0,0,0,A)');
}
/** 场末：预告被划掉，换成新的一行。压在画面中段，不挡字幕。 */
function rewrite(ctx, f, t, dur, imgs, {canvas}) {
  const o = 1 - clamp((t - dur + .18) / .18), h = 300 * ease(t / .18) * o, y = 400; if (h < 2) return; ctx.save(); ctx.beginPath(); ctx.rect(0, y - h / 2, W, h); ctx.clip(); ctx.fillStyle = 'rgba(6,5,7,.9)'; ctx.fillRect(0, y - 150, W, 300); ctx.fillStyle = onDark(f.color); ctx.fillRect(0, y - 150, W, 5); ctx.fillRect(0, y + 145, W, 5);
  const w = put(ctx, `${f.dead}  DEAD END`, 130, y - 78, 54, {font: NUM, weight: 500, fill: '#c24450', alpha: t > .75 ? .55 : 1}), k = ease((t - .35) / .2); ctx.fillStyle = RED; ctx.fillRect(116, y - 80, (w + 30) * k, 7);
  if (t > .55) { const s = typed(f.text, t - .55, 30); put(ctx, `${f.time}`, 130, y + 42, 92, {font: NUM, weight: 600}); put(ctx, s, 400, y + 40, 74, {font: MIN, weight: 700, max: 1010}); }
  if (t > 1.05) { const p = clamp((t - 1.05) / .14), z = 2 - p; ctx.save(); ctx.translate(1650, y + 4); ctx.scale(z, z); ctx.globalAlpha = p; put(ctx, '突破', 0, -84, 38, {align: 'center', fill: '#cfc9d1'}); put(ctx, two(f.n), -8, 18, 150, {font: NUM, weight: 600, align: 'right', fill: onDark(f.color)}); put(ctx, '/29', 2, 44, 70, {font: NUM, weight: 400, fill: '#cfc9d1'}); ctx.restore(); }
  ctx.restore(); if (t > .33 && t < .55) staticNoise(ctx, canvas, t, .35, 4);
}

/** 手机特写。rows=[[时间,文字,是否红]]；side 决定停在哪边 */
function phone(ctx, f, t, dur) {
  const p = ease(t / .3) * (1 - clamp((t - dur + .15) / .15) * (f.hold ? 0 : 1)), w = 620, h = 800, x = f.x ?? 1200, y = 70 + 160 * (1 - p); ctx.save(); ctx.globalAlpha = p; ctx.fillStyle = `rgba(4,4,8,${f.dim ?? .45})`; ctx.fillRect(0, 0, W, H);
  ctx.translate(x + w / 2, y + h / 2); ctx.rotate(-.035 + (f.red ? 0 : .012 * Math.sin(t))); ctx.translate(-w / 2, -h / 2); ctx.shadowColor = f.red ? 'rgba(224,16,42,.7)' : 'rgba(150,190,255,.5)'; ctx.shadowBlur = 70; ctx.fillStyle = '#15141a'; ctx.beginPath(); ctx.roundRect(-16, -16, w + 32, h + 32, 62); ctx.fill(); ctx.shadowBlur = 0;
  ctx.fillStyle = f.red ? '#16050a' : '#f4f1ea'; ctx.beginPath(); ctx.roundRect(0, 0, w, h, 48); ctx.fill(); const ink = f.red ? PAPER : '#26232b';
  put(ctx, f.title || '备忘录', 44, 66, 40, {fill: ink, weight: 700}); put(ctx, f.right || '', w - 44, 66, 34, {fill: f.red ? '#ff5262' : '#8b8590', align: 'right', font: NUM}); ctx.fillStyle = f.red ? 'rgba(255,82,98,.5)' : '#d7d0c4'; ctx.fillRect(40, 108, w - 80, 3);
  (f.rows || []).forEach(([a, b, r], i) => { const u = t - (f.delay || .3) - i * (f.step || .8); if (u <= 0) return; const yy = 178 + i * (f.pitch || 150); put(ctx, a, 44, yy, 44, {font: NUM, weight: 600, fill: r ? RED : f.red ? '#ff8a94' : '#8b8590'}); put(ctx, typed(b, u, 18), 44, yy + 60, f.size || 50, {font: MIN, weight: 700, fill: r ? RED : ink, max: w - 88}); });
  ctx.restore();
}

/** 28 → 29：他数漏的那一个。 */
function count29(ctx, f, t, dur, imgs) {
  ctx.fillStyle = '#000'; ctx.fillRect(0, 0, W, H); const c = 10, s = 138, g = 26, x0 = (W - c * s - (c - 1) * g) / 2, y0 = 170;
  imgs.forEach((im, i) => { const u = t - i * .035; if (u <= 0) return; const last = i === 28; if (last && t < 1.75) { ctx.strokeStyle = 'rgba(255,255,255,.35)'; ctx.lineWidth = 2; ctx.strokeRect(x0 + (i % c) * (s + g), y0 + Math.floor(i / c) * (s + g), s, s); return; }
    const x = x0 + (i % c) * (s + g), y = y0 + Math.floor(i / c) * (s + g), k = Math.max(s / im.width, s / im.height); ctx.save(); ctx.beginPath(); ctx.rect(x, y, s, s); ctx.clip(); ctx.filter = last ? 'none' : 'grayscale(1) brightness(.55)'; ctx.drawImage(im, x + s / 2 - im.width * k / 2, y + s / 2 - im.height * k / 2, im.width * k, im.height * k); ctx.restore();
    if (last) { ctx.strokeStyle = RED; ctx.lineWidth = 8; ctx.strokeRect(x - 6, y - 6, s + 12, s + 12); } });
  const n = t < 1.75 ? Math.min(28, Math.floor(t / .035) + 1) : 29; put(ctx, String(n), 1010, 800, 300, {font: NUM, weight: 600, align: 'right', fill: n === 29 ? RED : PAPER}); put(ctx, '/29', 1030, 850, 130, {font: NUM, weight: 400, fill: '#8b8590'});
}
function finaldead(ctx, f, t, dur, imgs, {canvas}) { dead(ctx, {...f, slam: 1.35}, t, dur, imgs, {canvas}); if (t > dur - 1.1) { ctx.fillStyle = `rgba(0,0,0,${clamp((t - dur + 1.1) / .5)})`; ctx.fillRect(0, 0, W, H); } }
function blackend(ctx, f, t) { ctx.fillStyle = '#000'; ctx.fillRect(0, 0, W, H); put(ctx, typed(f.text || '第八次', t - .5, 9), W / 2, 500, 118, {font: MIN, weight: 900, align: 'center', spacing: 24}); if (t > 1.7) put(ctx, f.sub || '00:13', W / 2, 650, 70, {font: NUM, weight: 500, align: 'center', fill: RED, alpha: ease((t - 1.7) / .3)}); }

// —— 各人的招牌画面 ——
function crosses(ctx, f, t, dur) { // 巡：九十九个叉越画越快
  const o = 1 - clamp((t - dur + .25) / .25), n = Math.min(99, Math.floor(99 * clamp(t / Math.max(.8, dur * .7)) ** 1.7)); ctx.save(); ctx.globalAlpha = .82 * o; ctx.strokeStyle = '#e30d22'; ctx.lineCap = 'round';
  for (let i = 0; i < n; i++) { const q = Math.floor(hash(17, i) * 1e6) % 198, x = (i * 37 % 99 % 18) * 108 + 44 + hash(2, i) * 40, y = Math.floor((i * 37 % 99) / 18) * 136 + 60 + hash(3, i) * 46, r = 26 + hash(4, i) * 24, a = (hash(5, i) - .5) * .5; if (x > 740 && x < 1260 && y > 60 && y < 560) continue; /* 让开脸 */ ctx.lineWidth = 7 + hash(6, i) * 7; ctx.save(); ctx.translate(x, y); ctx.rotate(a); ctx.beginPath(); ctx.moveTo(-r, -r); ctx.lineTo(r, r); ctx.moveTo(r, -r); ctx.lineTo(-r, r); ctx.stroke(); ctx.restore(); }
  ctx.restore();
}
function green(ctx, f, t, dur) { // 结华：测谎屏没有变红
  const red = t < .9, p = ease(t / .2) * (1 - clamp((t - dur + .2) / .2)); ctx.save(); ctx.globalAlpha = p; ctx.fillStyle = red ? 'rgba(200,0,26,.18)' : 'rgba(30,220,130,.16)'; ctx.fillRect(0, 0, W, H); ctx.fillStyle = 'rgba(6,5,7,.82)'; ctx.fillRect(610, 160, 700, 190); ctx.fillStyle = red ? '#8b8590' : '#25d688'; ctx.fillRect(610, 160, 12, 190);
  put(ctx, '测谎日记　判定', 660, 206, 34, {fill: '#b9b3bb', weight: 500}); put(ctx, red ? '分析中' + '…'.repeat(1 + Math.floor(t * 4) % 2) : '真话', 660, 284, 92, {font: MIN, weight: 900, fill: red ? PAPER : '#3ff0a2'}); ctx.beginPath(); ctx.arc(1210, 256, 40, 0, TAU); ctx.fillStyle = red ? '#554f58' : '#25d688'; ctx.shadowColor = '#25d688'; ctx.shadowBlur = red ? 0 : 60; ctx.fill(); ctx.restore();
}
function blackout(ctx, f, t, dur) { const a = t < (f.delay ?? 2) ? 0 : hash(1, Math.floor(t * 20)) < .35 && t < (f.delay ?? 2) + .3 ? .2 : f.dark ?? .84; ctx.fillStyle = `rgba(2,3,10,${a})`; ctx.fillRect(0, 0, W, H); }
function calls(ctx, f, t, dur) { // 智代子：未接来电堆满屏幕
  const n = Math.min(120, 1 + Math.floor((t / Math.max(1.2, dur * .8)) ** 2 * 119)), o = 1 - clamp((t - dur + .2) / .2); ctx.save(); ctx.globalAlpha = o; const show = Math.min(n, 18);
  for (let i = 0; i < show; i++) { const k = n - show + i, u = ease((t - (i / 18) * .25) / .16), col = i % 3; if (col === 1 && i < 10) continue; /* 中间露出她的脸 */ const x = [30, 665, 1300][col] + (hash(8, i) - .5) * 26, y = 160 + Math.floor(i / 3) * 112 + (hash(9, i) - .5) * 14; ctx.save(); ctx.translate(x, y + 30 * (1 - u)); ctx.rotate((hash(10, i) - .5) * .04); ctx.globalAlpha *= u * (i > 14 ? .97 : .86); ctx.fillStyle = '#fdf7fa'; ctx.beginPath(); ctx.roundRect(0, 0, 590, 98, 22); ctx.fill(); ctx.fillStyle = '#f93b90'; ctx.beginPath(); ctx.arc(52, 49, 28, 0, TAU); ctx.fill(); put(ctx, '园田智代子', 98, 34, 34, {fill: '#2a242a'}); put(ctx, `未接来电（${Math.max(1, k + 1)}）`, 98, 72, 27, {fill: '#d8061c', weight: 500}); ctx.restore(); }
  ctx.restore();
}
function lie(ctx, f, t, dur) { // 凛世：一个字占满屏幕
  const k = Math.floor(t * 30); ctx.fillStyle = k < 2 ? '#fff' : '#9c0015'; ctx.fillRect(0, 0, W, H); ctx.save(); ctx.translate(W / 2 + (hash(3, k) - .5) * 26, H / 2 + (hash(4, k) - .5) * 26); const z = 1.04 + t * .22; ctx.scale(z, z); put(ctx, '嘘だッ', 20, -60, 500, {font: MIN, weight: 900, align: 'center', fill: '#050103', spacing: 20}); ctx.restore(); vignette(ctx, 420, 1150, 'rgba(0,0,0,A)');
}
function mind(ctx, f, t, dur) { // 千雪：他脑子里只剩一个名字
  const o = ease(t / .4) * (1 - clamp((t - dur + .3) / .3)); ctx.save(); ctx.globalAlpha = o; const L = ['千雪小姐的声音', '千雪小姐的笑容', '千雪小姐', '千雪小姐做的手工', '千雪小姐的眼睛', '今晚的千雪小姐'];
  for (let i = 0; i < 34; i++) { const v = 90 + hash(12, i) * 190, y = 160 + (i % 15) * 44 + (i >= 17 ? 12 : 0), size = 26 + hash(13, i) * 34, x = W + 200 - ((t * v + hash(14, i) * 2700) % 2700), w2 = size * 3.5, far = (Math.abs(y - 400) < 190 ? .3 : .85) * (y < 560 ? clamp((Math.abs(x + w2 - 700) - w2 - 190) / 120) : 1); put(ctx, L[i % L.length], x, y, size, {font: MIN, weight: 700, fill: i % 5 ? '#fff3f6' : '#ffb3c6', alpha: far, glow: 'rgba(255,120,160,.5)'}); } ctx.restore();
}
function hurt(ctx, f, t, dur) { // 雏菜：最伤人的话，逐句钉在屏幕上
  const L = ['你谁都没能救到', '她们笑，是因为工作', '没有你，也一样', '你只是怕被讨厌'], o = 1 - clamp((t - dur + .2) / .2); ctx.save(); ctx.globalAlpha = o; ctx.fillStyle = 'rgba(0,0,0,.35)'; ctx.fillRect(0, 0, W, H);
  L.forEach((s, i) => { const u = t - .35 - i * Math.max(.5, (dur - 1) / 4.4); if (u <= 0) return; const z = 1 + .8 * (1 - clamp(u / .12)), x = [330, 1440, 520, 1390][i], y = [210, 330, 560, 690][i]; ctx.save(); ctx.translate(x, y); ctx.rotate([-.05, .04, .03, -.04][i]); ctx.scale(z, z); ctx.globalAlpha *= clamp(u / .08); const w = s.length * 76 + 50; ctx.fillStyle = '#b3001a'; ctx.fillRect(-w / 2, -54, w, 108); put(ctx, s, 0, 2, 72, {font: MIN, weight: 900, align: 'center'}); ctx.restore(); }); ctx.restore();
}
function count(ctx, f, t, dur) { const at = f.at3 || [.9, 1.9, 2.9], i = at.filter(x => t >= x).length - 1; if (i < 0 || t > at[2] + .9) return; const u = t - at[i]; ctx.save(); ctx.globalAlpha = .9 * (1 - clamp((u - .55) / .35)); put(ctx, String(i + 1), W / 2, 420, 620 * (1.25 - .25 * ease(u / .18)), {font: NUM, weight: 600, align: 'center', glow: 'rgba(224,16,42,.8)'}); ctx.restore(); }
function flash(ctx, f, t, dur) { const a = t < .12 ? 1 : (1 - clamp((t - .12) / (dur - .12))) ** 1.6; ctx.fillStyle = `rgba(255,253,246,${a})`; ctx.fillRect(0, 0, W, H); }
function snow(ctx, f, t) { ctx.save(); for (let i = 0; i < 190; i++) { const z = hash(21, i), v = 60 + z * 150, r = 1.5 + z * z * 7, y = (hash(22, i) * 1300 + t * v) % 1180 - 60, x = ((hash(23, i) * 2100 + Math.sin(t * (.4 + z) + i) * 40 - t * (26 + z * 50)) % 2100 + 2100) % 2100 - 90; ctx.globalAlpha = .35 + z * .5; ctx.fillStyle = '#eef3ff'; ctx.beginPath(); ctx.arc(x, y, r, 0, TAU); ctx.fill(); } ctx.restore(); }
/** 片名：二十九张脸先亮，再压黑出字。 */
function title(ctx, f, t, dur, imgs, {canvas}) {
  ctx.fillStyle = '#000'; ctx.fillRect(0, 0, W, H); const c = 6, cw = W / c, ch = H / 5; imgs.forEach((im, i) => { const u = t - .1 - hash(31, i) * .9; if (u < 0) return; const x = i % c * cw, y = Math.floor(i / c) * ch, k = Math.max(cw / im.width, ch / im.height) * 1.05; ctx.save(); ctx.beginPath(); ctx.rect(x + 2, y + 2, cw - 4, ch - 4); ctx.clip(); ctx.globalAlpha = u < .06 ? 1 : .55; ctx.filter = u < .06 ? 'brightness(2)' : 'grayscale(1) contrast(1.3) brightness(.75)'; ctx.drawImage(im, x + cw / 2 - im.width * k / 2, y + ch / 2 - im.height * k / 2, im.width * k, im.height * k); ctx.restore(); });
  ctx.save(); ctx.globalCompositeOperation = 'multiply'; ctx.fillStyle = '#c01020'; ctx.fillRect(0, 0, W, H); ctx.restore();
  if (t > 1.15) { const u = t - 1.15; if (u < .08) { ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, W, H); } ctx.fillStyle = 'rgba(0,0,0,.72)'; ctx.fillRect(0, 372, W, 336); const z = 1 + .5 * (1 - clamp(u / .15)) + u * .012; ctx.save(); ctx.translate(W / 2, 540); ctx.scale(z, z); put(ctx, f.title, 0, 0, 190, {font: MIN, weight: 900, align: 'center', fill: u < .08 ? '#000' : '#fff', max: 1760, glow: 'rgba(224,16,42,.8)'}); ctx.restore(); if (u < .3) staticNoise(ctx, canvas, t, .6 * (1 - u / .3), 6); }
  if (t > dur - .3) { ctx.fillStyle = `rgba(0,0,0,${clamp((t - dur + .3) / .25)})`; ctx.fillRect(0, 0, W, H); }
}
export const MIRAI = {mirai_state: state, mirai_log: log, mirai_noise: noise, mirai_blink: blink, mirai_dead: dead, mirai_rewrite: rewrite, mirai_phone: phone, mirai_count29: count29, mirai_finaldead: finaldead, mirai_blackend: blackend,
  mirai_crosses: crosses, mirai_green: green, mirai_blackout: blackout, mirai_calls: calls, mirai_lie: lie, mirai_mind: mind, mirai_hurt: hurt, mirai_count: count, mirai_flash: flash, mirai_snow: snow, mirai_title: title};

/** 大字进度条（bar.style==='mirai'）：每格至少放得下两三个字，剩余宽度按时长分；未到的隐藏段显示问号。 */
export function drawMiraiBar(ctx, bar, time, scenes, total) {
  const S = bar.segments, h = bar.height || 38, fs = bar.fontSize || 24, y = H - h, at = i => i < S.length ? scenes[S[i].scene].start : total; if (!S.length || !(total > 0)) return;
  ctx.save(); ctx.globalAlpha = 1; ctx.filter = 'none'; ctx.globalCompositeOperation = 'source-over'; ctx.font = `700 ${fs}px ${SAN}`; ctx.letterSpacing = '0px';
  const need = S.map(s => ctx.measureText(s.label).width + 9), sum = need.reduce((a, b) => a + b, 0), k = Math.min(1, W / sum), rest = Math.max(0, W - sum); let x = 0; const X = S.map((s, i) => { const x0 = x; x += need[i] * k + rest * (at(i + 1) - at(i)) / total; return x0; }); X.push(W);
  ctx.fillStyle = '#0b0a0d'; ctx.fillRect(0, y, W, h); let cur = S.findIndex((s, i) => time < at(i + 1)); if (cur < 0) cur = S.length - 1; const now = X[cur] + (X[cur + 1] - X[cur]) * clamp((time - at(cur)) / (at(cur + 1) - at(cur)));
  S.forEach((s, i) => { const a = X[i], b = X[i + 1]; if (i <= cur) { ctx.fillStyle = s.color; ctx.fillRect(a, y + 3, Math.min(now, b) - a, h - 3); } const mid = (a + b) / 2, lit = i < cur || (i === cur && now > mid), hide = s.hidden && i > cur;
    ctx.font = `${i === cur ? 900 : 700} ${fs}px ${SAN}`; ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; const word = hide ? '？' : s.label, w = ctx.measureText(word).width, z = Math.min(1, (b - a - 3) / w); ctx.save(); ctx.translate(mid, y + h / 2 + 3); ctx.scale(z, 1);
    if (i === cur && !lit) { ctx.lineWidth = 5; ctx.strokeStyle = '#0b0a0d'; ctx.lineJoin = 'round'; ctx.strokeText(word, 0, 0); } ctx.fillStyle = lit ? (lum(s.color) > .5 ? '#0b0a0d' : '#fff') : i === cur ? '#fff' : '#97909a'; ctx.fillText(word, 0, 0); ctx.restore(); ctx.fillStyle = '#0b0a0d'; if (i) ctx.fillRect(a - 1, y, 2, h); });
  ctx.fillStyle = '#fff'; ctx.fillRect(now - 2, y - 6, 4, h + 6); ctx.restore();
}
