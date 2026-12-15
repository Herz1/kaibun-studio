// 预览画面：frame(g, plan, t) 画出任意时刻的一帧。立绘和背景只用你拖进来的图；没有图的地方只写名字和站位，不补假图。
import { cast } from './cast.js';
export const SANS = '"Noto Sans SC","Source Han Sans SC","PingFang SC","Microsoft YaHei","Hiragino Sans",sans-serif';
export const JP = '"Noto Sans JP","Yu Gothic UI","Yu Gothic","Hiragino Sans","Noto Sans SC",sans-serif';
export const SERIF = '"KB Serif","Noto Serif SC","Source Han Serif SC","Songti SC",serif';
const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v)), lerp = (a, b, t) => a + (b - a) * t;
const ease = x => 1 - Math.pow(1 - clamp(x), 3), io = x => { x = clamp(x); return x * x * (3 - 2 * x); };

export function at(plan, t) {
  const L = plan.lines; let lo = 0, hi = L.length - 1, k = -1;
  while (lo <= hi) { const m = lo + hi >> 1; if (L[m].start <= t) { k = m; lo = m + 1; } else hi = m - 1; }
  return k;
}
function wrap(g, text, width) {
  const out = []; let line = '';
  for (const ch of text) { if (g.measureText(line + ch).width > width && line && !'，。！？、…」』）”'.includes(ch)) { out.push(line); line = ch; } else line += ch; }
  if (line) out.push(line); return out;
}

function dialogue(g, e, t) {
  const c = cast(e.speaker), x = 160, y = 800, w = 1600, h = 216;
  g.fillStyle = '#fff'; g.fillRect(x, y, w, h); g.fillStyle = c.color; g.fillRect(x, y, 18, h);
  g.font = `900 34px ${SERIF}`; g.textAlign = 'left'; const nw = g.measureText(c.zh).width + 56;
  g.fillStyle = '#1b2a56'; g.fillRect(x, y - 54, nw, 54); g.fillStyle = '#fff'; g.fillText(c.zh, x + 28, y - 16);
  const zh = e.src.zh || e.src.ja, ja = e.src.zh ? e.src.ja : '', tw = w - 130; let size = 48, rows;
  do { g.font = `700 ${size}px ${SANS}`; rows = wrap(g, zh, tw); if (rows.length <= 2) break; size -= 3; } while (size > 28);
  const total = [...zh].length, shown = e.silent ? total : Math.ceil(total * clamp((t - e.voiceAt + .08) / Math.max(.3, e.voice * .86))); let n = 0;
  g.fillStyle = '#1b2a56'; rows.forEach((r, i) => { const cs = [...r]; g.fillText(cs.slice(0, Math.max(0, shown - n)).join(''), x + 64, y + (rows.length === 1 ? 92 : 68) + i * size * 1.26); n += cs.length; });
  if (ja) { g.font = `500 27px ${JP}`; g.fillStyle = '#6f7fa6'; let s = ja; while (g.measureText(s).width > tw && s.length > 4) s = s.slice(0, -2); g.fillText(s === ja ? s : s + '…', x + 64, y + h - 30); }
}
function card(g, e) {        // 道具和手机消息：台本里写了什么字就显示什么字
  g.font = `900 50px ${SANS}`; const rows = e.prop.text.split('/').flatMap(s => wrap(g, s.trim(), 560)), w = Math.max(420, ...rows.map(r => g.measureText(r).width)) + 110, h = rows.length * 72 + 130;
  g.save(); g.translate(960, 380); g.fillStyle = e.prop.kind === 'phone' ? '#e3f1ff' : '#ffe680'; g.fillRect(-w / 2, -h / 2, w, h); g.textAlign = 'left'; g.fillStyle = '#5b5a3c'; g.font = `700 26px ${SANS}`; g.fillText(e.prop.title || (e.prop.kind === 'phone' ? '手机消息' : '道具'), -w / 2 + 48, -h / 2 + 58);
  g.fillStyle = '#1b2a56'; g.font = `900 50px ${SANS}`; rows.forEach((r, i) => g.fillText(r, -w / 2 + 48, -h / 2 + 130 + i * 72)); g.restore();
}

/** assets.stand(name, emotion) / assets.bg(sceneId) 返回图片或 null */
export function frame(g, p, t, assets = {}) {
  g.save(); g.textBaseline = 'alphabetic'; g.fillStyle = '#16224a'; g.fillRect(0, 0, 1920, 1080);
  const k = at(p, t), e = p.lines[Math.max(0, k)];
  if (!e) { g.restore(); return; }
  const prev = p.lines[k - 1]?.si === e.si ? p.lines[k - 1] : null, sc = p.scenes.find(s => s.index === e.si), dt = t - e.start, q = e.cam, from = prev?.cam || { zoom: 1, x: 0, y: 0 }, f = io(dt / (q.slow ? 1.6 : e.shot === 'punch' ? .16 : .55));
  const cam = { zoom: lerp(from.zoom, q.zoom, f), x: lerp(from.x, q.x, f), y: lerp(from.y, q.y, f) };
  if (q.shake) { const a = 14 * Math.exp(-Math.max(0, t - e.voiceAt) * 6) * (t > e.voiceAt - .1); cam.x += Math.sin(t * 90) * a; cam.y += Math.cos(t * 77) * a; }
  const bg = assets.bg?.(sc.id);
  if (bg) { const s = Math.max(1920 / bg.width, 1080 / bg.height) * (1.05 + (cam.zoom - 1) * .4), w = bg.width * s, h = bg.height * s; g.drawImage(bg, 960 - w / 2 - cam.x * .25, 540 - h / 2 - cam.y * .25, w, h); }
  g.save(); g.translate(960, 600); g.scale(cam.zoom, cam.zoom); g.translate(-960 - cam.x, -600 - cam.y);
  for (const c of [...e.cast].sort((a, b) => (a.name === e.speaker) - (b.name === e.speaker))) {
    const was = prev?.cast.find(x => x.name === c.name), m = io(dt / .42), x = was ? lerp(was.x, c.x, m) : c.x, me = c.name === e.speaker, own = [...p.lines.slice(Math.max(0, k - 5), k + 1)].reverse().find(l => l.speaker === c.name && l.si === e.si), img = assets.stand?.(c.name, me ? e.emotion : own?.emotion || 'calm'), quiet = !me && !e.silent;
    if (img) { const h = 900, w = img.width / img.height * h; g.globalAlpha = was ? 1 : ease(dt / .3); if (quiet) g.filter = 'brightness(.68)'; g.drawImage(img, x - w / 2, 190, w, h); g.filter = 'none'; g.globalAlpha = 1; }
else { g.textAlign = 'center'; g.globalAlpha = quiet ? .45 : 1; g.font = `900 ${me ? 92 : 72}px ${SERIF}`; const n = cast(c.name), w = g.measureText(n.zh).width; if (bg) { g.lineWidth = 10; g.strokeStyle = '#1b2a56'; g.lineJoin = 'round'; g.strokeText(n.zh, x, 480); } g.fillStyle = '#fff'; g.fillText(n.zh, x, 480); g.fillStyle = n.color; g.fillRect(x - w / 2, 508, w, 10); g.globalAlpha = 1; }
  }
  g.restore();
  if (e.prop) card(g, e);
  if (t < p.ending && t >= e.start) dialogue(g, e, t);
  const u = t - sc.start;
  if (u > 0 && u < 3.2) { const [a, b] = sc.label.split('/'); g.globalAlpha = clamp(u * 4) * clamp((3.2 - u) * 4); g.textAlign = 'left'; g.font = `900 42px ${SANS}`; const w = Math.max(240, g.measureText(a).width + 80); g.fillStyle = '#fff'; g.fillRect(72, 64, w, b ? 124 : 90); g.fillStyle = '#d92f45'; g.fillRect(72, 64, 12, b ? 124 : 90); g.fillStyle = '#1b2a56'; g.fillText(a, 114, 124); if (b) { g.font = `500 26px ${SANS}`; g.fillStyle = '#6f7fa6'; g.fillText(b, 115, 164); } g.globalAlpha = 1; }
  if (p.title && t < 3) { g.globalAlpha = clamp((3 - t) * 2.4); g.fillStyle = '#16224a'; g.fillRect(0, 0, 1920, 1080); let s = 112; g.font = `900 ${s}px ${SANS}`; while (g.measureText(p.title).width > 1600 && s > 40) g.font = `900 ${s -= 4}px ${SANS}`; g.textAlign = 'center'; g.fillStyle = '#fff'; g.fillText(p.title, 960, 560); g.fillStyle = '#d92f45'; g.fillRect(960 - 60, 620, 120, 8); g.globalAlpha = 1; }
  if (t > p.ending) { g.globalAlpha = clamp((t - p.ending) / .8); g.fillStyle = '#16224a'; g.fillRect(0, 0, 1920, 1080); g.globalAlpha = 1; }
  g.restore();
}
