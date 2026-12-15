// CHAIN 手机界面（Canvas2D，1920×1080）。视觉规范见 ./spec.md。
// 用法：await preloadChain(state, loadImage) → drawChainPhone(ctx, state, t, images)
// state 与工程 phone 字段一致：{mode, frame, owner, thread, theme, background, wallpaper, avatars, messages[], calls[], notifications[], list[], unread, statusBar, composer, caller, activeTab, tapAt, tapRow}
// t 为手机画面开始后的秒数。所有数字都是 1920×1080 下的像素。

// 显示语言：默认中文（用户 2026-11-21 定）。state.lang = 'ja' 时回到日文界面。
// 中文时，消息/名字/状态优先取 textZh / nameZh / statusZh / previewZh / fromZh / threadZh，没有就用原字段。
const FONTS = {
  zh: '"Microsoft YaHei UI", "Microsoft YaHei", "Yu Gothic UI", sans-serif',
  ja: '"Yu Gothic UI", "Yu Gothic", "Meiryo", "Microsoft YaHei", sans-serif',
};
const LABELS = {
  zh: { tabs: ['偶像', '组合', '其他'], callTitle: '通话记录', noAnswer: '无应答', status: { '応答なし': '无应答', 'キャンセル': '已取消' },
    incoming: '来电中…', decline: '拒绝', accept: '接听', more: (n) => `还有 ${n} 条通知`, mapTitle: '地图', mapRoute: '路线导航' },
  ja: { tabs: ['アイドル', 'ユニット', 'エトセトラ'], callTitle: '発信履歴', noAnswer: '応答なし', status: {},
    incoming: '着信中…', decline: '拒否', accept: '応答', more: (n) => `他 ${n} 件の通知`, mapTitle: 'マップ', mapRoute: '経路案内' },
};
let LANG = 'zh';
const tz = (o, k) => (o ? (LANG === 'zh' ? (o[k + 'Zh'] ?? o[k]) : o[k]) : undefined);
function applyLang(lang) {
  LANG = lang === 'ja' ? 'ja' : 'zh';
  const L = LABELS[LANG];
  CHAIN.font = FONTS[LANG];
  CHAIN.list.tabs = L.tabs; CHAIN.callLog.title = L.callTitle; CHAIN.callLog.defaultStatus = L.noAnswer;
  CHAIN.incoming.statusText = L.incoming; CHAIN.incoming.declineLabel = L.decline; CHAIN.incoming.acceptLabel = L.accept;
}
const statusText = (c) => { const s = tz(c, 'status'); return LANG === 'zh' ? (LABELS.zh.status[s] ?? s) : s; };

export const CHAIN = {
  cyan: '#74d2e5', cyanSent: '#80d6e9', cyanDeep: '#3fb6cf',
  cream: '#fff6d6', ink: '#3b3b3b', inkSoft: '#6b6b6b', bubbleLine: '#5c5c5c',
  unreadRed: '#ff4b4b', callRed: '#e0453a', callGreen: '#34c759',
  font: '"Yu Gothic UI", "Yu Gothic", "Meiryo", "Microsoft YaHei", sans-serif',
  canvasW: 1920, canvasH: 1080,
  phone: { cx: 960, top: 34, w: 1120, h: 1240, r: 104, bezel: 20, inner: 10, enterShift: 760 },
  header: 128, headerTitleSize: 42, inputBar: 132,
  avatar: 108, nameSize: 27, textSize: 34, lineH: 48, padX: 26, padY: 17, maxText: 560,
  gapSame: 16, gapGroup: 34, enter: 0.45, pop: 0.24, scrollDur: 0.32,
  cursorBlink: 0.53,
  // 列表页 mode: "list"
  list: {
    title: 'CHAIN', titleSize: 56,
    tabBarH: 84, tabFontSize: 34, tabUnderlineH: 4, tabUnderlineRatio: 0.72,
    tabs: ['アイドル', 'ユニット', 'エトセトラ'],
    rowH: 150, avatar: 108, nameSize: 36, previewSize: 26,
    padX: 34, avatarGap: 26,
    badgeH: 44, badgeMinW: 44, badgePadX: 14, badgeFontSize: 26, badgeMax: 99,
    bg: '#ffffff', divider: '#e8e8ec',
    tapDur: 0.15, tapFill: 'rgba(116,210,229,.24)', tapAccentW: 6,
  },
  // 通话记录 mode: "call-log"
  callLog: {
    title: '発信履歴',
    rowH: 128, padX: 40, padTop: 12, padBottom: 28,
    iconBgR: 29, iconSize: 26, iconGap: 24,
    nameSize: 36, statusSize: 26, timeSize: 28,
    defaultStatus: '応答なし',
    bgLight: '#ffffff', bgDark: '#1e232b',
    dividerLight: '#e6e6ea', dividerDark: 'rgba(255,255,255,.10)',
    nameLight: '#2f2f2f', nameDark: '#eef1f6',
    timeLight: '#7b7b7b', timeDark: '#9aa3b2',
    iconBgLight: 'rgba(224,69,58,.11)', iconBgDark: 'rgba(224,69,58,.18)',
  },
  // 来电全屏 mode: "incoming-call"
  incoming: {
    avatar: 220, avatarYRatio: 0.30, avatarRingW: 3,
    nameSize: 52, nameGap: 48,
    statusSize: 32, statusGap: 68, statusText: '着信中…',
    pulsePeriod: 1.6, pulseMaxExpand: 62, pulseRings: 2, pulseColor: '116,210,229',
    btnR: 58, btnBottomGap: 186, btnSpread: 196, btnLabelSize: 24, btnLabelGap: 22,
    declineLabel: '拒否', acceptLabel: '応答',
    bgBlur: 24, bgBright: 0.45, overlay: 'rgba(10,14,22,.68)',
  },
  // 锁屏与通知堆叠 mode: "lockscreen"
  lock: {
    dateSize: 30, dateY: 118, timeSize: 168, timeY: 290,
    noteStartY: 360, noteX: 40, noteH: 168, noteR: 30, noteGap: 18,
    noteDur: 0.35, noteDrop: 30,
    stackThreshold: 3, stackScaleStep: 0.94, stackStepY: 24, stackMaxBack: 2,
    stackHintSize: 24, stackHintGap: 26,
  },
  // 暗房手持特写 frame: "handheld"
  handheld: {
    bgBright: 0.35, bgBlur: 12, bgScrim: 'rgba(4,6,12,.36)',
    screenW: 1060, screenH: 1580, screenR: 58,
    bezel: 22, frameLineW: 3, frameFill: '#12141a', frameStroke: '#3c4452',
    angleDeg: -6, skewX: -0.075, skewY: 0.025,
    // 特写：手机占满画面高度、下沿出画，屏幕正文约 25px，可读
    scaleX: 0.74, scaleY: 0.74,
    cx: 1120, cy: 690, enterShift: 280,
    glowBlur: 60, glowAlpha: 0.35, glowRgb: '215,236,255',
    ambientRadius: 560, ambientAlpha: 0.16,
  },
};

const THEMES = {
  light: { wall: CHAIN.cream, wallInk: 'rgba(240,190,150,.16)', name: '#4a4a4a', scrim: 'rgba(255,255,255,.06)', blur: 14, bright: 0.95 },
  // 路加篇：同一套 CHAIN 外观，只换成冷灰夜间壁纸，背景更暗
  dark: { wall: '#2a2f37', wallInk: 'rgba(160,180,205,.07)', name: '#c9d0da', scrim: 'rgba(8,10,16,.42)', blur: 16, bright: 0.7 },
};

const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v));
const easeOut = (k) => 1 - Math.pow(1 - clamp(k), 3);
const easeBack = (k) => { k = clamp(k); const c = 1.4; return 1 + (c + 1) * Math.pow(k - 1, 3) + c * Math.pow(k - 1, 2); };

let offscreenCache = null;
function getOffscreen(w, h) {
  if (!offscreenCache) {
    offscreenCache = typeof OffscreenCanvas !== 'undefined'
      ? new OffscreenCanvas(w, h)
      : Object.assign(document.createElement('canvas'), { width: w, height: h });
  }
  if (offscreenCache.width !== w || offscreenCache.height !== h) {
    offscreenCache.width = w; offscreenCache.height = h;
  }
  return offscreenCache;
}

function rr(ctx, x, y, w, h, r) {
  r = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + r, y); ctx.arcTo(x + w, y, x + w, y + h, r); ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w, y, r); ctx.closePath();
}

// 日文按字换行，行首避开标点（简单禁则）
const NO_START = '、。，．,.」』）)！？!?…ー〜ぁぃぅぇぉっゃゅょァィゥェォッャュョ';
export function wrapJa(ctx, text, maxW) {
  const out = [];
  for (const para of String(text).split('\n')) {
    let line = '';
    for (const ch of para) {
      if (line && ctx.measureText(line + ch).width > maxW && !NO_START.includes(ch)) { out.push(line); line = ch; }
      else line += ch;
    }
    out.push(line);
  }
  return out;
}

// 单行安全截断（超出 maxW 加省略号）
function ellipsize(ctx, text, maxW) {
  const s = String(text || '');
  if (!s || ctx.measureText(s).width <= maxW) return s;
  const ell = '…';
  let out = '';
  for (const ch of s) {
    if (ctx.measureText(out + ch + ell).width > maxW) break;
    out += ch;
  }
  return out + ell;
}

function cover(ctx, img, x, y, w, h) {
  const s = Math.max(w / img.width, h / img.height), iw = img.width * s, ih = img.height * s;
  ctx.drawImage(img, x + (w - iw) / 2, y + (h - ih) / 2, iw, ih);
}

function silhouette(ctx, x, y, d) {
  ctx.save(); ctx.beginPath(); ctx.arc(x + d / 2, y + d / 2, d / 2, 0, Math.PI * 2); ctx.clip();
  ctx.fillStyle = '#eceaf2'; ctx.fillRect(x, y, d, d);
  ctx.fillStyle = '#6f6a78';
  ctx.beginPath(); ctx.arc(x + d / 2, y + d * 0.40, d * 0.19, 0, Math.PI * 2); ctx.fill();
  ctx.beginPath(); ctx.ellipse(x + d / 2, y + d * 0.98, d * 0.36, d * 0.33, 0, Math.PI, 0); ctx.fill();
  ctx.restore();
}

function avatar(ctx, img, x, y, d) {
  if (!img) return silhouette(ctx, x, y, d);
  ctx.save(); ctx.beginPath(); ctx.arc(x + d / 2, y + d / 2, d / 2, 0, Math.PI * 2); ctx.clip();
  cover(ctx, img, x, y, d, d); ctx.restore();
  ctx.save(); ctx.strokeStyle = 'rgba(0,0,0,.10)'; ctx.lineWidth = 2;
  ctx.beginPath(); ctx.arc(x + d / 2, y + d / 2, d / 2 - 1, 0, Math.PI * 2); ctx.stroke(); ctx.restore();
}

function bubble(ctx, x, y, w, h, side, fill, line) {
  const r = 30, ty = y + 22, ts = 13;
  rr(ctx, x, y, w, h, r);
  ctx.fillStyle = fill; ctx.fill();
  ctx.lineWidth = side === 'in' ? 2.5 : 2; ctx.strokeStyle = line; ctx.stroke();
  // 尾巴：贴在气泡上沿附近，朝头像一侧
  ctx.beginPath();
  if (side === 'in') { ctx.moveTo(x + 1.5, ty); ctx.lineTo(x - ts, ty - 4); ctx.lineTo(x + 1.5, ty + ts); }
  else { ctx.moveTo(x + w - 1.5, ty); ctx.lineTo(x + w + ts, ty - 4); ctx.lineTo(x + w - 1.5, ty + ts); }
  ctx.fillStyle = fill; ctx.fill(); ctx.stroke();
  // 盖掉尾巴根部的描边
  ctx.fillStyle = fill;
  if (side === 'in') ctx.fillRect(x - 0.5, ty + 1.5, 4, ts - 3); else ctx.fillRect(x + w - 3.5, ty + 1.5, 4, ts - 3);
}

function phoneGeom() {
  const p = CHAIN.phone, x = p.cx - p.w / 2;
  const sx = x + p.bezel + p.inner, sy = p.top + p.bezel + p.inner;
  const sw = p.w - 2 * (p.bezel + p.inner), sh = p.h - 2 * (p.bezel + p.inner);
  return { x, y: p.top, w: p.w, h: p.h, sx, sy, sw, sh, visH: CHAIN.canvasH - sy, sr: p.r - p.bezel - p.inner };
}

function drawBody(ctx, g) {
  const p = CHAIN.phone;
  ctx.save();
  ctx.shadowColor = 'rgba(0,0,0,.35)'; ctx.shadowBlur = 40; ctx.shadowOffsetY = 12;
  rr(ctx, g.x, g.y, g.w, g.h, p.r); ctx.fillStyle = '#f7f7f8'; ctx.fill(); ctx.restore();
  ctx.lineWidth = 4; ctx.strokeStyle = '#4b4b4f'; rr(ctx, g.x, g.y, g.w, g.h, p.r); ctx.stroke();
  // 侧键
  ctx.fillStyle = '#d9d9de'; ctx.strokeStyle = '#4b4b4f'; ctx.lineWidth = 3;
  for (const [yy, hh] of [[250, 70], [360, 120]]) { rr(ctx, g.x - 10, g.y + yy, 12, hh, 5); ctx.fill(); ctx.stroke(); }
  rr(ctx, g.x + p.bezel, g.y + p.bezel, g.w - 2 * p.bezel, g.h - 2 * p.bezel, p.r - p.bezel);
  ctx.fillStyle = '#16171a'; ctx.fill();
}

function drawBackdrop(ctx, state, images, k, th, isHandheld) {
  const bg = images.background;
  const targetBlur = isHandheld ? CHAIN.handheld.bgBlur : th.blur;
  const targetBright = isHandheld ? CHAIN.handheld.bgBright : th.bright;
  const scrim = isHandheld ? CHAIN.handheld.bgScrim : th.scrim;
  ctx.save();
  if (bg) {
    ctx.filter = `blur(${targetBlur * k}px) brightness(${1 - (1 - targetBright) * k})`;
    cover(ctx, bg, -30, -30, CHAIN.canvasW + 60, CHAIN.canvasH + 60);
    ctx.filter = 'none';
  } else {
    ctx.fillStyle = isHandheld ? '#0b0d12' : '#202228';
    ctx.fillRect(0, 0, CHAIN.canvasW, CHAIN.canvasH);
  }
  ctx.globalAlpha = k; ctx.fillStyle = scrim; ctx.fillRect(0, 0, CHAIN.canvasW, CHAIN.canvasH);
  ctx.restore();
}

function wallpaper(ctx, x, y, w, h, th) {
  ctx.fillStyle = th.wall; ctx.fillRect(x, y, w, h);
  // 极淡的点阵底纹（代替游戏里各角色的壁纸图案）
  ctx.fillStyle = th.wallInk;
  for (let yy = y + 30; yy < y + h; yy += 56) for (let xx = x + ((yy / 56) % 2 ? 30 : 58); xx < x + w; xx += 56) {
    ctx.beginPath(); ctx.arc(xx, yy, 4, 0, Math.PI * 2); ctx.fill();
  }
}

function header(ctx, x, y, w, title, fontSize = CHAIN.headerTitleSize) {
  ctx.fillStyle = CHAIN.cyan; ctx.fillRect(x, y, w, CHAIN.header);
  ctx.fillStyle = '#fff'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
  ctx.font = `700 ${fontSize}px ${CHAIN.font}`;
  ctx.fillText(ellipsize(ctx, title || '', w - 240), x + w / 2, y + CHAIN.header / 2 + 2);
  // 汉堡菜单
  const mx = x + w - 108, my = y + CHAIN.header / 2 - 18;
  for (let i = 0; i < 3; i++) { rr(ctx, mx, my + i * 15, 40, 7, 3.5); ctx.fill(); }
}

function inputBar(ctx, x, y, w, t, composer) {
  ctx.fillStyle = '#ffffff'; ctx.fillRect(x, y, w, CHAIN.inputBar + 200);
  ctx.fillStyle = 'rgba(0,0,0,.06)'; ctx.fillRect(x, y, w, 2);
  const px = x + 36, py = y + 28, pw = w - 72, ph = 76;
  rr(ctx, px, py, pw, ph, ph / 2); ctx.fillStyle = '#efefef'; ctx.fill();
  ctx.strokeStyle = '#d6d6d6'; ctx.lineWidth = 2; ctx.stroke();
  // 铅笔图标
  ctx.save(); ctx.translate(px + pw - 62, py + ph / 2); ctx.rotate(-Math.PI / 4);
  ctx.fillStyle = '#9a9a9a'; rr(ctx, -16, -5, 30, 10, 2); ctx.fill();
  ctx.beginPath(); ctx.moveTo(14, -5); ctx.lineTo(22, 0); ctx.lineTo(14, 5); ctx.fill(); ctx.restore();
  ctx.fillStyle = '#9a9a9a'; ctx.fillRect(px + pw - 86, py + ph / 2 + 20, 44, 3);
  // 光标：只在 composer.cursor 为真时闪（「已读不回」）
  if (composer?.cursor && t >= (composer.from ?? 0) && (composer.until == null || t < composer.until) && Math.floor(t / CHAIN.cursorBlink) % 2 === 0) {
    ctx.fillStyle = CHAIN.cyanDeep; ctx.fillRect(px + 40, py + 18, 3, ph - 36);
  }
}

function drawScrollbar(ctx, x, top, view, height, scroll, dark) {
  if (height <= view) return;
  const bh = Math.max(80, view * view / height);
  const by = top + (view - bh) * clamp(scroll / (height - view));
  rr(ctx, x - 22, by + 8, 9, bh - 16, 4.5);
  ctx.fillStyle = dark ? 'rgba(220,230,245,.36)' : 'rgba(120,120,120,.45)';
  ctx.fill();
}

function layoutMessages(ctx, msgs, owner, sx, sw, bottomPad = 30) {
  ctx.font = `500 ${CHAIN.textSize}px ${CHAIN.font}`;
  const rows = []; let y = 26, prev = null;
  for (const m of msgs) {
    const side = m.from === owner || m.side === 'out' ? 'out' : 'in';
    const lead = side === 'in' && (prev?.from !== m.from || prev?.side === 'out');
    const lines = wrapJa(ctx, tz(m, 'text'), CHAIN.maxText);
    const tw = Math.max(...lines.map((l) => ctx.measureText(l).width));
    const bw = Math.ceil(tw) + CHAIN.padX * 2, bh = lines.length * CHAIN.lineH + CHAIN.padY * 2 - 6;
    y += prev ? (prev.from === m.from ? CHAIN.gapSame : CHAIN.gapGroup) : 0;
    const nameH = lead ? CHAIN.nameSize + 12 : 0;
    const bx = side === 'in' ? sx + 30 + CHAIN.avatar + 26 : sx + sw - 46 - bw;
    rows.push({ m, side, lead, lines, bx, by: y + nameH, bw, bh, top: y });
    y += nameH + bh; prev = { from: m.from, side };
  }
  return { rows, height: y + bottomPad };
}

function drawChat(ctx, state, t, images, g, th) {
  const top = g.sy + CHAIN.header, bottom = g.sy + g.visH - CHAIN.inputBar, view = bottom - top;
  wallpaper(ctx, g.sx, top, g.sw, view, th);
  const msgs = (state.messages || []).filter((m) => (m.appearAt ?? 0) <= t);
  const bottomPad = 30 + Math.max(0, Number(state.bottomSafe || 0));
  const { rows, height } = layoutMessages(ctx, msgs, state.owner, g.sx, g.sw, bottomPad);
  // 滚动：新消息顶入时平滑上推
  const last = msgs[msgs.length - 1], kLast = last ? easeOut((t - (last.appearAt ?? 0)) / CHAIN.scrollDur) : 1;
  const prevH = rows.length > 1 ? rows[rows.length - 2].by + rows[rows.length - 2].bh + bottomPad : 0;
  const target = Math.max(0, height - view), before = Math.max(0, prevH - view);
  const scroll = before + (target - before) * kLast;
  ctx.save(); ctx.beginPath(); ctx.rect(g.sx, top, g.sw, view); ctx.clip();
  ctx.translate(0, top - scroll);
  for (const r of rows) {
    const k = clamp((t - (r.m.appearAt ?? 0)) / CHAIN.pop), s = 0.94 + 0.06 * easeBack(k);
    ctx.save(); ctx.globalAlpha = easeOut(k);
    const ox = r.side === 'in' ? r.bx : r.bx + r.bw, oy = r.by;
    ctx.translate(ox, oy + (1 - easeOut(k)) * 16); ctx.scale(s, s); ctx.translate(-ox, -oy);
    if (r.lead) {
      avatar(ctx, images.avatars?.[r.m.from], g.sx + 30, r.top, CHAIN.avatar);
      ctx.fillStyle = th.name; ctx.font = `500 ${CHAIN.nameSize}px ${CHAIN.font}`; ctx.textAlign = 'left'; ctx.textBaseline = 'top';
      ctx.fillText(tz(r.m, 'name') || r.m.from, r.bx + 2, r.top + 2);
    }
    if (r.side === 'in') bubble(ctx, r.bx, r.by, r.bw, r.bh, 'in', '#ffffff', CHAIN.bubbleLine);
    else bubble(ctx, r.bx, r.by, r.bw, r.bh, 'out', CHAIN.cyanSent, 'rgba(40,120,140,.35)');
    ctx.fillStyle = CHAIN.ink; ctx.font = `500 ${CHAIN.textSize}px ${CHAIN.font}`; ctx.textAlign = 'left'; ctx.textBaseline = 'top';
    r.lines.forEach((l, i) => ctx.fillText(l, r.bx + CHAIN.padX, r.by + CHAIN.padY + i * CHAIN.lineH));
    ctx.restore();
  }
  ctx.restore();
  drawScrollbar(ctx, g.sx + g.sw, top, view, height, scroll, state.theme === 'dark');
  header(ctx, g.sx, g.sy, g.sw, tz(state, 'thread'));
  inputBar(ctx, g.sx, bottom, g.sw, t, state.composer);
}

// 列表页 mode: "list"（参照游戏内 CHAIN 联系人/群聊列表）
function drawList(ctx, state, t, images, g) {
  const L = CHAIN.list;
  const tabY = g.sy + CHAIN.header;
  const listTop = tabY + L.tabBarH;
  const view = g.sy + g.visH - listTop;

  // 白底
  ctx.fillStyle = L.bg;
  ctx.fillRect(g.sx, g.sy, g.sw, g.visH);

  // 标签栏
  const tabs = state.tabs?.length ? state.tabs : L.tabs;
  let activeIdx = 0;
  if (typeof state.activeTab === 'number') activeIdx = clamp(state.activeTab, 0, tabs.length - 1);
  else if (typeof state.activeTab === 'string') {
    const found = tabs.indexOf(state.activeTab);
    if (found >= 0) activeIdx = found;
  }
  const tabW = g.sw / tabs.length;
  ctx.fillStyle = L.bg;
  ctx.fillRect(g.sx, tabY, g.sw, L.tabBarH);
  ctx.fillStyle = L.divider;
  ctx.fillRect(g.sx, tabY + L.tabBarH - 2, g.sw, 2);

  tabs.forEach((label, idx) => {
    const tx = g.sx + idx * tabW + tabW / 2;
    const isActive = idx === activeIdx;
    ctx.fillStyle = isActive ? CHAIN.cyanDeep : CHAIN.inkSoft;
    ctx.font = `${isActive ? 700 : 500} ${L.tabFontSize}px ${CHAIN.font}`;
    ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
    ctx.fillText(label, tx, tabY + L.tabBarH / 2);
    if (isActive) {
      const uw = tabW * L.tabUnderlineRatio;
      ctx.fillStyle = CHAIN.cyanDeep;
      rr(ctx, tx - uw / 2, tabY + L.tabBarH - L.tabUnderlineH, uw, L.tabUnderlineH, L.tabUnderlineH / 2);
      ctx.fill();
    }
  });

  // 列表行
  const items = state.list || [];
  const totalH = items.length * L.rowH;
  ctx.save(); ctx.beginPath(); ctx.rect(g.sx, listTop, g.sw, view); ctx.clip();

  items.forEach((item, idx) => {
    const ry = listTop + idx * L.rowH;
    if (ry > listTop + view) return;

    // 按下高亮（0.15s）
    const isTapTarget = state.tapRow != null && (
      state.tapRow === idx || state.tapRow === item.name || state.tapRow === item.id
    );
    const tapping = isTapTarget && state.tapAt != null && t >= state.tapAt && t <= state.tapAt + L.tapDur;
    if (tapping) {
      const tk = clamp((t - state.tapAt) / L.tapDur);
      ctx.save();
      ctx.beginPath(); ctx.rect(g.sx, ry, g.sw, L.rowH); ctx.clip();
      ctx.fillStyle = L.tapFill;
      ctx.fillRect(g.sx, ry, g.sw, L.rowH);
      // 柔和按下反馈波纹与左缘强调条（裁切在当前行内）
      ctx.fillStyle = CHAIN.cyanDeep;
      ctx.fillRect(g.sx, ry, L.tapAccentW, L.rowH);
      ctx.globalAlpha = 0.16 * (1 - tk * 0.5);
      ctx.beginPath();
      ctx.arc(g.sx + g.sw * 0.48, ry + L.rowH / 2, 120 + tk * 340, 0, Math.PI * 2);
      ctx.fillStyle = CHAIN.cyan;
      ctx.fill();
      ctx.restore();
    }

    // 圆形头像
    const avImg = images.avatars?.[item.id] || (typeof item.avatar === 'string' ? images.avatars?.[item.avatar] : null);
    const ax = g.sx + L.padX, ay = ry + (L.rowH - L.avatar) / 2;
    avatar(ctx, avImg, ax, ay, L.avatar);

    // 未读角标计算（优先按 state.unread[行名] 取值）
    const rawUnread = state.unread?.[item.name] ?? state.unread?.[item.id] ?? item.unread ?? 0;
    const unreadNum = Number(rawUnread) || 0;
    let badgeSpace = L.padX;
    if (unreadNum > 0) {
      const badgeTxt = unreadNum > L.badgeMax ? `${L.badgeMax}+` : String(unreadNum);
      ctx.font = `700 ${L.badgeFontSize}px ${CHAIN.font}`;
      const bw = Math.max(L.badgeMinW, Math.ceil(ctx.measureText(badgeTxt).width) + L.badgePadX * 2);
      const bx = g.sx + g.sw - L.padX - bw;
      const by = ry + (L.rowH - L.badgeH) / 2;
      rr(ctx, bx, by, bw, L.badgeH, L.badgeH / 2);
      ctx.fillStyle = CHAIN.unreadRed; ctx.fill();
      ctx.fillStyle = '#ffffff';
      ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillText(badgeTxt, bx + bw / 2, by + L.badgeH / 2 + 1);
      badgeSpace = L.padX + bw + 24;
    }

    // 名字与可选预览
    const textX = ax + L.avatar + L.avatarGap;
    const maxTextW = g.sx + g.sw - textX - badgeSpace;
    ctx.textAlign = 'left';
    if (item.preview) {
      ctx.font = `600 ${L.nameSize}px ${CHAIN.font}`;
      ctx.fillStyle = CHAIN.ink; ctx.textBaseline = 'top';
      ctx.fillText(ellipsize(ctx, tz(item, 'name') || item.id || '', maxTextW), textX, ry + 36);
      ctx.font = `500 ${L.previewSize}px ${CHAIN.font}`;
      ctx.fillStyle = CHAIN.inkSoft;
      ctx.fillText(ellipsize(ctx, tz(item, 'preview'), maxTextW), textX, ry + 88);
    } else {
      ctx.font = `600 ${L.nameSize}px ${CHAIN.font}`;
      ctx.fillStyle = CHAIN.ink; ctx.textBaseline = 'middle';
      ctx.fillText(ellipsize(ctx, tz(item, 'name') || item.id || '', maxTextW), textX, ry + L.rowH / 2);
    }

    // 分割线
    ctx.fillStyle = L.divider;
    ctx.fillRect(textX, ry + L.rowH - 1.5, g.sx + g.sw - textX - L.padX, 1.5);
  });

  ctx.restore();
  drawScrollbar(ctx, g.sx + g.sw, listTop, view, totalH, 0, false);
  header(ctx, g.sx, g.sy, g.sw, tz(state, 'thread') || L.title, L.titleSize);
}

// 発信履歴 mode: "call-log"（由下往上逐条顶入，支持 12 行以上平滑滚动）
function drawOutgoingArrow(ctx, cx, cy, size, color) {
  const half = size / 2;
  ctx.save();
  ctx.strokeStyle = color; ctx.lineWidth = 4; ctx.lineCap = 'round'; ctx.lineJoin = 'round';
  ctx.beginPath();
  ctx.moveTo(cx - half * 0.72, cy + half * 0.72);
  ctx.lineTo(cx + half * 0.72, cy - half * 0.72);
  ctx.moveTo(cx - half * 0.12, cy - half * 0.72);
  ctx.lineTo(cx + half * 0.72, cy - half * 0.72);
  ctx.lineTo(cx + half * 0.72, cy + half * 0.12);
  ctx.stroke();
  ctx.restore();
}

function drawCallLog(ctx, state, t, g) {
  const C = CHAIN.callLog;
  const dark = state.theme === 'dark';
  const top = g.sy + CHAIN.header;
  const view = g.sy + g.visH - top;

  ctx.fillStyle = dark ? C.bgDark : C.bgLight;
  ctx.fillRect(g.sx, top, g.sw, view);

  const calls = (state.calls || []).filter((c) => (c.appearAt ?? 0) <= t);
  const totalH = C.padTop + calls.length * C.rowH + C.padBottom;
  const prevH = calls.length > 1 ? C.padTop + (calls.length - 1) * C.rowH + C.padBottom : 0;
  const last = calls[calls.length - 1];
  const kLast = last ? easeOut((t - (last.appearAt ?? 0)) / CHAIN.scrollDur) : 1;
  const target = Math.max(0, totalH - view);
  const before = Math.max(0, prevH - view);
  const scroll = before + (target - before) * kLast;

  ctx.save(); ctx.beginPath(); ctx.rect(g.sx, top, g.sw, view); ctx.clip();
  ctx.translate(0, top - scroll);

  const iconCx = g.sx + C.padX + C.iconBgR;
  const textX = g.sx + C.padX + C.iconBgR * 2 + C.iconGap;
  const timeX = g.sx + g.sw - C.padX - 10;

  calls.forEach((c, idx) => {
    const ry = C.padTop + idx * C.rowH;
    if (ry + C.rowH < scroll - 20 || ry > scroll + view + 20) return;

    const k = clamp((t - (c.appearAt ?? 0)) / CHAIN.pop);
    const s = 0.94 + 0.06 * easeBack(k);
    const cy = ry + C.rowH / 2;

    ctx.save();
    ctx.globalAlpha = easeOut(k);
    ctx.translate(g.sx + g.sw / 2, cy + (1 - easeOut(k)) * 16);
    ctx.scale(s, s);
    ctx.translate(-(g.sx + g.sw / 2), -cy);

    // 左侧红色斜箭头图标（带浅红圆底）
    ctx.beginPath();
    ctx.arc(iconCx, cy, C.iconBgR, 0, Math.PI * 2);
    ctx.fillStyle = dark ? C.iconBgDark : C.iconBgLight;
    ctx.fill();
    drawOutgoingArrow(ctx, iconCx, cy, C.iconSize, CHAIN.callRed);

    // 右侧时间
    ctx.font = `500 ${C.timeSize}px ${CHAIN.font}`;
    ctx.fillStyle = dark ? C.timeDark : C.timeLight;
    ctx.textAlign = 'right'; ctx.textBaseline = 'middle';
    const timeText = c.time || '';
    const timeW = ctx.measureText(timeText).width;
    ctx.fillText(timeText, timeX, cy);

    // 中间名字 + 状态
    const maxNameW = timeX - timeW - 24 - textX;
    ctx.textAlign = 'left'; ctx.textBaseline = 'top';
    ctx.font = `600 ${C.nameSize}px ${CHAIN.font}`;
    ctx.fillStyle = dark ? C.nameDark : C.nameLight;
    ctx.fillText(ellipsize(ctx, tz(c, 'name') || c.to || '', maxNameW), textX, ry + 24);

    ctx.font = `500 ${C.statusSize}px ${CHAIN.font}`;
    ctx.fillStyle = CHAIN.callRed;
    ctx.fillText(ellipsize(ctx, statusText(c) || C.defaultStatus, maxNameW), textX, ry + 74);

    // 底部分割线
    ctx.fillStyle = dark ? C.dividerDark : C.dividerLight;
    ctx.fillRect(textX, ry + C.rowH - 1.5, timeX - textX, 1.5);

    ctx.restore();
  });

  ctx.restore();
  drawScrollbar(ctx, g.sx + g.sw, top, view, totalH, scroll, dark);
  header(ctx, g.sx, g.sy, g.sw, tz(state, 'thread') || C.title);
}

// 来电全屏 mode: "incoming-call"
function drawPhoneHandsetIcon(ctx, cx, cy, size, rotateRad) {
  ctx.save();
  ctx.translate(cx, cy);
  ctx.rotate(rotateRad);
  ctx.fillStyle = '#ffffff';
  const r = size * 0.48;
  // 经典水平弧形听筒（接听通过旋转实现）
  ctx.beginPath();
  ctx.moveTo(-r, r * 0.18);
  ctx.quadraticCurveTo(-r * 0.96, -r * 0.52, 0, -r * 0.52);
  ctx.quadraticCurveTo(r * 0.96, -r * 0.52, r, r * 0.18);
  ctx.quadraticCurveTo(r * 0.98, r * 0.46, r * 0.66, r * 0.46);
  ctx.lineTo(r * 0.46, r * 0.42);
  ctx.quadraticCurveTo(r * 0.36, r * 0.38, r * 0.34, r * 0.10);
  ctx.quadraticCurveTo(0, -r * 0.12, -r * 0.34, r * 0.10);
  ctx.quadraticCurveTo(-r * 0.36, r * 0.38, -r * 0.46, r * 0.42);
  ctx.lineTo(-r * 0.66, r * 0.46);
  ctx.quadraticCurveTo(-r * 0.98, r * 0.46, -r, r * 0.18);
  ctx.closePath();
  ctx.fill();
  ctx.restore();
}

function drawIncomingCall(ctx, state, t, images, g) {
  const I = CHAIN.incoming;
  const caller = state.caller || {};
  const callerId = caller.id ?? state.from ?? state.calls?.[0]?.from ?? state.calls?.[0]?.to;
  const callerName = tz(caller, 'name') ?? tz(state, 'thread') ?? state.calls?.[0]?.name ?? callerId ?? '';
  const statusText = caller.status ?? state.statusText ?? I.statusText;
  const callerImg = images.avatars?.[callerId] || images.callerAvatar || null;

  // 深色毛玻璃背景
  const grd = ctx.createLinearGradient(0, g.sy, 0, g.sy + g.visH);
  grd.addColorStop(0, '#181e2c');
  grd.addColorStop(1, '#090c12');
  ctx.fillStyle = grd;
  ctx.fillRect(g.sx, g.sy, g.sw, g.visH);

  const blurSrc = images.wallpaper || images.background || callerImg;
  if (blurSrc) {
    ctx.save();
    ctx.filter = `blur(${I.bgBlur}px) brightness(${I.bgBright})`;
    cover(ctx, blurSrc, g.sx - 40, g.sy - 40, g.sw + 80, g.visH + 80);
    ctx.filter = 'none';
    ctx.restore();
  }
  ctx.fillStyle = I.overlay;
  ctx.fillRect(g.sx, g.sy, g.sw, g.visH);

  // 柔和顶部光氛
  const cx = g.sx + g.sw / 2;
  const avCy = g.sy + Math.round(g.visH * I.avatarYRatio);
  const halo = ctx.createRadialGradient(cx, avCy, I.avatar * 0.4, cx, avCy, I.avatar * 1.9);
  halo.addColorStop(0, `rgba(${I.pulseColor},.16)`);
  halo.addColorStop(1, `rgba(${I.pulseColor},0)`);
  ctx.fillStyle = halo;
  ctx.fillRect(g.sx, g.sy, g.sw, g.visH);

  // 呼吸光环（1.6s 周期，双波纹错相）
  const baseR = I.avatar / 2;
  for (let i = 0; i < I.pulseRings; i++) {
    const phase = ((t / I.pulsePeriod) + i / I.pulseRings) % 1;
    const ringR = baseR + 4 + I.pulseMaxExpand * easeOut(phase);
    const alpha = Math.pow(1 - phase, 1.5) * 0.6;
    ctx.save();
    ctx.beginPath();
    ctx.arc(cx, avCy, ringR, 0, Math.PI * 2);
    ctx.strokeStyle = `rgba(${I.pulseColor},${alpha.toFixed(3)})`;
    ctx.lineWidth = 3.5;
    ctx.stroke();
    ctx.fillStyle = `rgba(${I.pulseColor},${(alpha * 0.14).toFixed(3)})`;
    ctx.fill();
    ctx.restore();
  }

  // 中间大头像 220 + 白环描边
  avatar(ctx, callerImg, cx - baseR, avCy - baseR, I.avatar);
  ctx.save();
  ctx.beginPath(); ctx.arc(cx, avCy, baseR + 1.5, 0, Math.PI * 2);
  ctx.strokeStyle = 'rgba(255,255,255,.38)'; ctx.lineWidth = I.avatarRingW;
  ctx.stroke();
  ctx.restore();

  // 名字 52px + 「着信中…」
  ctx.textAlign = 'center'; ctx.textBaseline = 'top';
  ctx.fillStyle = '#ffffff';
  ctx.font = `700 ${I.nameSize}px ${CHAIN.font}`;
  const nameY = avCy + baseR + I.nameGap;
  ctx.fillText(ellipsize(ctx, callerName, g.sw - 120), cx, nameY);

  ctx.fillStyle = 'rgba(255,255,255,.78)';
  ctx.font = `500 ${I.statusSize}px ${CHAIN.font}`;
  ctx.fillText(statusText, cx, nameY + I.statusGap);

  // 下方红/绿圆形按钮
  const btnY = g.sy + g.visH - I.btnBottomGap;
  const buttons = [
    { x: cx - I.btnSpread, color: CHAIN.callRed, label: I.declineLabel, rot: 0 },
    { x: cx + I.btnSpread, color: CHAIN.callGreen, label: I.acceptLabel, rot: -Math.PI * 0.72 },
  ];
  for (const b of buttons) {
    ctx.save();
    ctx.shadowColor = 'rgba(0,0,0,.38)'; ctx.shadowBlur = 24; ctx.shadowOffsetY = 8;
    ctx.beginPath(); ctx.arc(b.x, btnY, I.btnR, 0, Math.PI * 2);
    ctx.fillStyle = b.color; ctx.fill();
    ctx.restore();

    drawPhoneHandsetIcon(ctx, b.x, btnY, I.btnR * 0.96, b.rot);

    ctx.fillStyle = 'rgba(255,255,255,.84)';
    ctx.font = `500 ${I.btnLabelSize}px ${CHAIN.font}`;
    ctx.textAlign = 'center'; ctx.textBaseline = 'top';
    ctx.fillText(b.label, b.x, btnY + I.btnR + I.btnLabelGap);
  }
}

// 绘制单张锁屏通知卡片（dim > 0 为堆叠后层，仅绘干净卡片底板避免透印重影）
function drawLockCard(ctx, n, x, y, w, h, dark, dim = 0) {
  const L = CHAIN.lock;
  ctx.save();
  ctx.shadowColor = 'rgba(0,0,0,.22)'; ctx.shadowBlur = 22; ctx.shadowOffsetY = 8;
  rr(ctx, x, y, w, h, L.noteR);
  const alpha = dim === 0 ? (dark ? 0.94 : 0.95) : Math.max(0.68, (dark ? 0.82 : 0.84) - dim * 0.09);
  ctx.fillStyle = dark ? `rgba(235,238,245,${alpha})` : `rgba(255,255,255,${alpha})`;
  ctx.fill();
  ctx.restore();

  if (dim > 0) {
    rr(ctx, x, y, w, h, L.noteR);
    ctx.fillStyle = `rgba(18,22,32,${(dim * 0.14).toFixed(3)})`;
    ctx.fill();
    ctx.strokeStyle = dark ? 'rgba(255,255,255,.18)' : 'rgba(0,0,0,.06)';
    ctx.lineWidth = 1.5;
    ctx.stroke();
    return;
  }

  rr(ctx, x + 26, y + 24, 46, 46, 12); ctx.fillStyle = CHAIN.cyan; ctx.fill();
  ctx.fillStyle = '#fff'; ctx.font = `800 13px ${CHAIN.font}`; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
  ctx.fillText('CHAIN', x + 49, y + 47);
  ctx.textAlign = 'left'; ctx.fillStyle = '#555'; ctx.font = `600 24px ${CHAIN.font}`;
  ctx.fillText('CHAIN', x + 88, y + 48);
  ctx.textAlign = 'right'; ctx.fillStyle = '#777'; ctx.font = `500 24px ${CHAIN.font}`;
  ctx.fillText(n.time || '', x + w - 30, y + 48);
  ctx.textAlign = 'left'; ctx.textBaseline = 'top'; ctx.fillStyle = '#2f2f2f'; ctx.font = `700 34px ${CHAIN.font}`;
  ctx.fillText(ellipsize(ctx, tz(n, 'from') || '', w - 100), x + 30, y + 80);
  ctx.font = `500 31px ${CHAIN.font}`; ctx.fillStyle = '#444';
  const wl = wrapJa(ctx, tz(n, 'text') || '', w - 100);
  const line = wl[0] + (wl.length > 1 ? '…' : '');
  ctx.fillText(line, x + 30, y + 124);
  if (n.unread !== false) {
    ctx.beginPath(); ctx.arc(x + w - 32, y + 98, 10, 0, Math.PI * 2);
    ctx.fillStyle = CHAIN.unreadRed; ctx.fill();
  }
}

function drawLock(ctx, state, t, images, g) {
  const L = CHAIN.lock;
  const dark = state.theme === 'dark';
  const grd = ctx.createLinearGradient(0, g.sy, 0, g.sy + g.visH);
  if (dark) { grd.addColorStop(0, '#1d2230'); grd.addColorStop(1, '#0b0d13'); }
  else { grd.addColorStop(0, '#9fdcea'); grd.addColorStop(1, '#f3e9d2'); }
  ctx.fillStyle = grd; ctx.fillRect(g.sx, g.sy, g.sw, g.visH);

  const wp = images.wallpaper || images.background;
  if (wp) {
    ctx.save(); ctx.globalAlpha = dark ? 0.75 : 0.6;
    ctx.filter = images.wallpaper ? 'none' : `blur(10px) brightness(${dark ? 0.55 : 0.95})`;
    cover(ctx, wp, g.sx - 20, g.sy - 20, g.sw + 40, g.visH + 20);
    ctx.filter = 'none'; ctx.restore();
  }

  const sb = state.statusBar || {}, cx = g.sx + g.sw / 2;
  ctx.fillStyle = 'rgba(255,255,255,.92)'; ctx.textAlign = 'center'; ctx.textBaseline = 'alphabetic';
  ctx.font = `600 ${L.dateSize}px ${CHAIN.font}`; ctx.fillText(sb.date || '', cx, g.sy + L.dateY);
  ctx.font = `300 ${L.timeSize}px ${CHAIN.font}`; ctx.fillText(sb.time || '20:03', cx, g.sy + L.timeY);

  // 按出现时间排列，最新的放在最上面（idx = 0）
  const visible = (state.notifications || [])
    .map((n, i) => ({ n, i, at: n.appearAt ?? 0 }))
    .filter((item) => item.at <= t)
    .sort((a, b) => (b.at - a.at) || (b.i - a.i));
  if (!visible.length) return;

  const x = g.sx + L.noteX, w = g.sw - L.noteX * 2, h = L.noteH;
  const startY = g.sy + L.noteStartY;
  const newest = visible[0];
  const kNew = easeOut((t - newest.at) / L.noteDur);

  if (visible.length < L.stackThreshold) {
    // 1–2 条通知：正常纵向展开，最新在最上面
    for (let idx = visible.length - 1; idx >= 0; idx--) {
      const item = visible[idx];
      const k = easeOut((t - item.at) / L.noteDur);
      const y = startY + idx * (h + L.noteGap);
      ctx.save();
      ctx.globalAlpha = k;
      ctx.translate(0, (1 - k) * -L.noteDrop);
      drawLockCard(ctx, item.n, x, y, w, h, dark, 0);
      ctx.restore();
    }
    return;
  }

  // 3 条及以上：下方卡片按每层 0.94 缩小、上移叠在一起，最新的在最上面
  const maxLayer = Math.min(visible.length - 1, L.stackMaxBack);
  for (let idx = maxLayer; idx >= 0; idx--) {
    const item = visible[idx];
    const scale = Math.pow(L.stackScaleStep, idx);
    // 刚切入第 3 条时，旧卡片从展开位平滑收敛到堆叠位
    const targetBottom = startY + h + idx * L.stackStepY;
    let drawBottom = targetBottom;
    let drawScale = scale;
    if (visible.length === L.stackThreshold && idx > 0 && kNew < 1) {
      const expandedBottom = startY + h + (idx - 1) * (h + L.noteGap);
      drawBottom = expandedBottom + (targetBottom - expandedBottom) * kNew;
      drawScale = 1 + (scale - 1) * kNew;
    }

    ctx.save();
    if (idx === 0) {
      ctx.globalAlpha = kNew;
      ctx.translate(0, (1 - kNew) * -L.noteDrop);
    }
    // 以卡片底边中心为基准缩放，确保下层卡片清晰露出底部圆角叠边
    ctx.translate(cx, drawBottom);
    ctx.scale(drawScale, drawScale);
    ctx.translate(-cx, -drawBottom);
    drawLockCard(ctx, item.n, x, drawBottom - h, w, h, dark, idx);
    ctx.restore();
  }

  // 超过 3 条时在堆叠底部显示简洁件数提示
  if (visible.length > L.stackThreshold) {
    const hintText = LABELS[LANG].more(visible.length - 1);
    const hintY = startY + h + maxLayer * L.stackStepY + L.stackHintGap;
    ctx.save();
    ctx.globalAlpha = 0.85 * kNew;
    ctx.font = `500 ${L.stackHintSize}px ${CHAIN.font}`;
    const pillW = Math.ceil(ctx.measureText(hintText).width) + 38;
    const pillH = 40;
    rr(ctx, cx - pillW / 2, hintY, pillW, pillH, pillH / 2);
    ctx.fillStyle = dark ? 'rgba(20,24,34,.62)' : 'rgba(0,0,0,.30)';
    ctx.fill();
    ctx.fillStyle = 'rgba(255,255,255,.90)';
    ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
    ctx.fillText(hintText, cx, hintY + pillH / 2 + 1);
    ctx.restore();
  }
}

// 地图界面 mode: "map" 或 subtype: "map"（圆香查商场路线等场景）
function drawMap(ctx, state, t, g) {
  const top = g.sy + CHAIN.header;
  const view = g.sy + g.visH - top;
  const items = (state.mapItems || []).filter((it) => (it.appearAt ?? 0) <= t);

  // 浅色地图底板 + 街道/绿地/区块网格
  ctx.fillStyle = '#eef2ea';
  ctx.fillRect(g.sx, top, g.sw, view);
  ctx.save();
  ctx.beginPath(); ctx.rect(g.sx, top, g.sw, view); ctx.clip();

  // 街区浅色地块
  ctx.fillStyle = '#dce8d5';
  rr(ctx, g.sx + 54, top + 240, 260, 210, 24); ctx.fill();
  rr(ctx, g.sx + 700, top + 160, 280, 170, 24); ctx.fill();
  ctx.fillStyle = '#dfe7f2';
  rr(ctx, g.sx + 380, top + 430, 310, 240, 22); ctx.fill();

  // 道路网
  ctx.strokeStyle = '#ffffff'; ctx.lineCap = 'round'; ctx.lineJoin = 'round';
  ctx.lineWidth = 22;
  ctx.beginPath();
  ctx.moveTo(g.sx - 20, top + 340); ctx.lineTo(g.sx + g.sw + 20, top + 310);
  ctx.moveTo(g.sx + 350, top); ctx.lineTo(g.sx + 330, top + view);
  ctx.moveTo(g.sx + 740, top); ctx.lineTo(g.sx + 760, top + view);
  ctx.moveTo(g.sx - 20, top + 660); ctx.lineTo(g.sx + g.sw + 20, top + 640);
  ctx.stroke();
  ctx.strokeStyle = '#f8e6b8'; ctx.lineWidth = 10;
  ctx.beginPath();
  ctx.moveTo(g.sx - 20, top + 510); ctx.lineTo(g.sx + g.sw + 20, top + 490);
  ctx.stroke();

  const searchItem = items.find((i) => i.kind === 'search');
  const histItems = items.filter((i) => i.kind === 'history');
  const pinItem = items.find((i) => i.kind === 'pin');
  const routeItem = items.find((i) => i.kind === 'route');

  // 路线折线（蓝点定位出现后高亮路径）
  if (routeItem || pinItem) {
    const kRoute = easeOut((t - (routeItem?.appearAt ?? pinItem?.appearAt ?? 0)) / 0.35);
    ctx.save(); ctx.globalAlpha = kRoute;
    ctx.strokeStyle = '#3399e6'; ctx.lineWidth = 11; ctx.lineCap = 'round'; ctx.lineJoin = 'round';
    ctx.setLineDash([18, 12]);
    ctx.beginPath();
    ctx.moveTo(g.sx + 210, top + 650);
    ctx.lineTo(g.sx + 340, top + 650);
    ctx.lineTo(g.sx + 344, top + 498);
    ctx.lineTo(g.sx + 560, top + 494);
    ctx.stroke();
    ctx.setLineDash([]);
    // 起点蓝点
    ctx.beginPath(); ctx.arc(g.sx + 210, top + 650, 18, 0, Math.PI * 2);
    ctx.fillStyle = 'rgba(51,153,230,.24)'; ctx.fill();
    ctx.beginPath(); ctx.arc(g.sx + 210, top + 650, 10, 0, Math.PI * 2);
    ctx.fillStyle = '#2589e6'; ctx.fill();
    ctx.lineWidth = 3; ctx.strokeStyle = '#fff'; ctx.stroke();
    ctx.restore();
  }

  // 顶部搜索框 + 下拉搜索历史
  const sx = g.sx + 36, sw = g.sw - 72;
  let curY = top + 28;
  if (searchItem) {
    const k = easeOut((t - (searchItem.appearAt ?? 0)) / CHAIN.pop);
    ctx.save(); ctx.globalAlpha = k;
    ctx.save();
    ctx.shadowColor = 'rgba(0,0,0,.14)'; ctx.shadowBlur = 18; ctx.shadowOffsetY = 6;
    rr(ctx, sx, curY, sw, 82, 41); ctx.fillStyle = '#ffffff'; ctx.fill();
    ctx.restore();
    rr(ctx, sx, curY, sw, 82, 41); ctx.strokeStyle = '#cfd8dc'; ctx.lineWidth = 2; ctx.stroke();
    // 放大镜图标
    ctx.strokeStyle = CHAIN.cyanDeep; ctx.lineWidth = 4;
    ctx.beginPath(); ctx.arc(sx + 44, curY + 39, 13, 0, Math.PI * 2); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(sx + 54, curY + 49); ctx.lineTo(sx + 65, curY + 60); ctx.stroke();
    ctx.fillStyle = CHAIN.ink; ctx.font = `600 30px ${CHAIN.font}`;
    ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
    ctx.fillText(ellipsize(ctx, tz(searchItem, 'text') || '', sw - 110), sx + 84, curY + 42);
    ctx.restore();
    curY += 96;
  }

  if (histItems.length) {
    const rowH = 74;
    const boxH = histItems.length * rowH + 12;
    ctx.save();
    ctx.shadowColor = 'rgba(0,0,0,.12)'; ctx.shadowBlur = 16; ctx.shadowOffsetY = 6;
    rr(ctx, sx + 12, curY, sw - 24, boxH, 22); ctx.fillStyle = 'rgba(255,255,255,.96)'; ctx.fill();
    ctx.restore();
    histItems.forEach((item, idx) => {
      const k = easeOut((t - (item.appearAt ?? 0)) / CHAIN.pop);
      const ry = curY + 6 + idx * rowH;
      ctx.save(); ctx.globalAlpha = k;
      if (idx === 0) {
        rr(ctx, sx + 22, ry + 4, sw - 44, rowH - 8, 14);
        ctx.fillStyle = 'rgba(116,210,229,.18)'; ctx.fill();
      }
      ctx.fillStyle = idx === 0 ? CHAIN.cyanDeep : CHAIN.inkSoft;
      ctx.font = `600 26px ${CHAIN.font}`; ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
      ctx.fillText('⏱', sx + 42, ry + rowH / 2);
      ctx.fillStyle = CHAIN.ink; ctx.font = `${idx === 0 ? 700 : 500} 28px ${CHAIN.font}`;
      ctx.fillText(ellipsize(ctx, tz(item, 'text') || '', sw - 260), sx + 86, ry + rowH / 2);
      const st = tz(item, 'status');
      if (st) {
        ctx.textAlign = 'right'; ctx.fillStyle = idx === 0 ? CHAIN.cyanDeep : CHAIN.inkSoft;
        ctx.font = `500 22px ${CHAIN.font}`;
        ctx.fillText(st, sx + sw - 42, ry + rowH / 2);
      }
      ctx.restore();
    });
  }

  // 红色地图图钉 + 展开信息卡
  if (pinItem) {
    const k = clamp((t - (pinItem.appearAt ?? 0)) / CHAIN.pop);
    const s = 0.85 + 0.15 * easeBack(k);
    const px = g.sx + 560, py = top + 494;
    ctx.save(); ctx.globalAlpha = easeOut(k);
    ctx.translate(px, py); ctx.scale(s, s); ctx.translate(-px, -py);
    // 红钉
    ctx.fillStyle = CHAIN.callRed;
    ctx.beginPath(); ctx.arc(px, py - 34, 22, Math.PI * 0.8, Math.PI * 0.2, false);
    ctx.lineTo(px, py); ctx.closePath(); ctx.fill();
    ctx.beginPath(); ctx.arc(px, py - 34, 9, 0, Math.PI * 2);
    ctx.fillStyle = '#ffffff'; ctx.fill();
    // 信息泡
    const cardW = 760, cardH = 128;
    const cx = Math.max(sx, Math.min(g.sx + g.sw - 36 - cardW, px - cardW / 2));
    const cy = py - 186;
    ctx.save();
    ctx.shadowColor = 'rgba(0,0,0,.18)'; ctx.shadowBlur = 20; ctx.shadowOffsetY = 8;
    rr(ctx, cx, cy, cardW, cardH, 24); ctx.fillStyle = '#ffffff'; ctx.fill();
    ctx.restore();
    rr(ctx, cx, cy, cardW, cardH, 24); ctx.strokeStyle = CHAIN.callRed; ctx.lineWidth = 2.5; ctx.stroke();
    ctx.textAlign = 'left'; ctx.textBaseline = 'top';
    const rawText = tz(pinItem, 'text') || '';
    const parts = rawText.split(/[｜|]/).map((p) => p.trim()).filter(Boolean);
    ctx.fillStyle = CHAIN.ink; ctx.font = `700 30px ${CHAIN.font}`;
    ctx.fillText(ellipsize(ctx, parts[0] || rawText, cardW - 56), cx + 28, cy + 22);
    if (parts[1]) {
      ctx.fillStyle = CHAIN.inkSoft; ctx.font = `500 25px ${CHAIN.font}`;
      ctx.fillText(ellipsize(ctx, parts.slice(1).join(' · '), cardW - 56), cx + 28, cy + 70);
    }
    ctx.restore();
  }

  // 底部路线规划卡（留出底部安全区不压字幕）
  if (routeItem) {
    const k = easeOut((t - (routeItem.appearAt ?? 0)) / 0.32);
    const rh = 112, ry = top + 580 + (1 - k) * 28;
    ctx.save(); ctx.globalAlpha = k;
    ctx.save();
    ctx.shadowColor = 'rgba(0,0,0,.18)'; ctx.shadowBlur = 22; ctx.shadowOffsetY = 8;
    rr(ctx, sx, ry, sw, rh, 28); ctx.fillStyle = '#ffffff'; ctx.fill();
    ctx.restore();
    rr(ctx, sx, ry, sw, rh, 28); ctx.strokeStyle = CHAIN.cyanDeep; ctx.lineWidth = 2.5; ctx.stroke();
    // 左侧导航圆标
    ctx.beginPath(); ctx.arc(sx + 54, ry + rh / 2, 26, 0, Math.PI * 2);
    ctx.fillStyle = '#2589e6'; ctx.fill();
    ctx.fillStyle = '#ffffff'; ctx.font = `700 26px ${CHAIN.font}`;
    ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
    ctx.fillText('➤', sx + 55, ry + rh / 2 + 1);
    ctx.textAlign = 'left'; ctx.textBaseline = 'top';
    ctx.fillStyle = '#2589e6'; ctx.font = `700 23px ${CHAIN.font}`;
    ctx.fillText(LABELS[LANG].mapRoute, sx + 98, ry + 20);
    ctx.fillStyle = CHAIN.ink; ctx.font = `700 30px ${CHAIN.font}`;
    ctx.fillText(ellipsize(ctx, tz(routeItem, 'text') || '', sw - 130), sx + 98, ry + 56);
    ctx.restore();
  }

  ctx.restore();
  header(ctx, g.sx, g.sy, g.sw, tz(state, 'thread') || LABELS[LANG].mapTitle);
}

function drawScreenContent(ctx, state, t, images, g, th) {
  if (state.mode === 'map' || state.subtype === 'map') drawMap(ctx, state, t, g);
  else if (state.mode === 'lockscreen') drawLock(ctx, state, t, images, g);
  else if (state.mode === 'list') drawList(ctx, state, t, images, g);
  else if (state.mode === 'call-log') drawCallLog(ctx, state, t, g);
  else if (state.mode === 'incoming-call') drawIncomingCall(ctx, state, t, images, g);
  else drawChat(ctx, state, t, images, g, th);
}

// 暗房手持特写 frame: "handheld"（离屏渲染 + 2D setTransform 斜切旋转 + 冷白外发光 + 深色边框）
function drawHandheld(ctx, state, t, images, kIn, th) {
  const H = CHAIN.handheld;
  const off = getOffscreen(H.screenW, H.screenH);
  const octx = off.getContext('2d');
  octx.clearRect(0, 0, H.screenW, H.screenH);
  const offG = { sx: 0, sy: 0, sw: H.screenW, sh: H.screenH, visH: H.screenH, sr: H.screenR };
  octx.save();
  rr(octx, 0, 0, H.screenW, H.screenH, H.screenR);
  octx.clip();
  drawScreenContent(octx, state, t, images, offG, th);
  octx.restore();

  const tx = H.cx;
  const ty = H.cy + (1 - kIn) * H.enterShift;

  // 暗房环境冷白溢光（画在手机后方背景上）
  ctx.save();
  ctx.globalAlpha = kIn;
  const amb = ctx.createRadialGradient(tx, ty, 60, tx, ty, H.ambientRadius);
  amb.addColorStop(0, `rgba(${H.glowRgb},${H.ambientAlpha})`);
  amb.addColorStop(1, `rgba(${H.glowRgb},0)`);
  ctx.fillStyle = amb;
  ctx.fillRect(0, 0, CHAIN.canvasW, CHAIN.canvasH);
  ctx.restore();

  // 2D 透视近似：setTransform（斜切 + -6° 旋转 + 缩放）
  const rad = (H.angleDeg * Math.PI) / 180;
  const cos = Math.cos(rad), sin = Math.sin(rad);
  const k00 = H.scaleX, k01 = H.skewX * H.scaleY;
  const k10 = H.skewY * H.scaleX, k11 = H.scaleY;
  const a = cos * k00 - sin * k10;
  const b = sin * k00 + cos * k10;
  const c = cos * k01 - sin * k11;
  const d = sin * k01 + cos * k11;

  const fw = H.screenW + H.bezel * 2;
  const fh = H.screenH + H.bezel * 2;
  const fr = H.screenR + H.bezel * 0.7;

  ctx.save();
  ctx.globalAlpha = kIn;
  const base = ctx.getTransform ? ctx.getTransform() : null;
  if (base && typeof DOMMatrix !== 'undefined') {
    const m = base.multiply(new DOMMatrix([a, b, c, d, tx, ty]));
    ctx.setTransform(m.a, m.b, m.c, m.d, m.e, m.f);
  } else {
    ctx.setTransform(a, b, c, d, tx, ty);
  }

  // 深色手机边框轮廓 + 屏幕四周冷白外发光（60px，透明度 0.35）
  ctx.save();
  ctx.shadowColor = `rgba(${H.glowRgb},${H.glowAlpha})`;
  ctx.shadowBlur = H.glowBlur;
  ctx.shadowOffsetX = 0; ctx.shadowOffsetY = 0;
  rr(ctx, -fw / 2, -fh / 2, fw, fh, fr);
  ctx.fillStyle = H.frameFill;
  ctx.fill();
  ctx.restore();

  rr(ctx, -fw / 2, -fh / 2, fw, fh, fr);
  ctx.lineWidth = H.frameLineW;
  ctx.strokeStyle = H.frameStroke;
  ctx.stroke();

  // 贴入离屏屏幕内容
  ctx.save();
  rr(ctx, -H.screenW / 2, -H.screenH / 2, H.screenW, H.screenH, H.screenR);
  ctx.clip();
  ctx.drawImage(off, -H.screenW / 2, -H.screenH / 2, H.screenW, H.screenH);
  // 极淡玻璃微反光
  const gloss = ctx.createLinearGradient(-H.screenW / 2, -H.screenH / 2, H.screenW / 2, H.screenH * 0.25);
  gloss.addColorStop(0, 'rgba(235,245,255,.06)');
  gloss.addColorStop(0.5, 'rgba(235,245,255,0)');
  ctx.fillStyle = gloss;
  ctx.fillRect(-H.screenW / 2, -H.screenH / 2, H.screenW, H.screenH);
  ctx.restore();

  // 屏幕内沿极细冷白边
  rr(ctx, -H.screenW / 2, -H.screenH / 2, H.screenW, H.screenH, H.screenR);
  ctx.lineWidth = 2;
  ctx.strokeStyle = `rgba(${H.glowRgb},.24)`;
  ctx.stroke();

  ctx.restore();
}

export function drawChainPhone(ctx, state, t, images = {}) {
  applyLang(state.lang);
  const th = THEMES[state.theme === 'dark' ? 'dark' : 'light'];
  const kIn = easeOut(t / CHAIN.enter);
  const isHandheld = state.frame === 'handheld';

  drawBackdrop(ctx, state, images, kIn, th, isHandheld);

  if (isHandheld) {
    drawHandheld(ctx, state, t, images, kIn, th);
    return;
  }

  ctx.save(); ctx.translate(0, (1 - kIn) * CHAIN.phone.enterShift);
  const g = phoneGeom();
  drawBody(ctx, g);
  ctx.save(); rr(ctx, g.sx, g.sy, g.sw, g.sh, g.sr); ctx.clip();
  drawScreenContent(ctx, state, t, images, g, th);
  ctx.restore(); ctx.restore();
}

function isImageUrl(v) {
  return typeof v === 'string' && /^(https?:|\/|\.{1,2}\/|data:)/.test(v);
}

export async function preloadChain(state, loadImage) {
  const images = { avatars: {} };
  const jobs = [];
  if (state.background) jobs.push(loadImage(state.background).then((im) => { images.background = im; }).catch(() => {}));
  if (state.wallpaper) jobs.push(loadImage(state.wallpaper).then((im) => { images.wallpaper = im; }).catch(() => {}));
  for (const [id, url] of Object.entries(state.avatars || {})) {
    if (url) jobs.push(loadImage(url).then((im) => { images.avatars[id] = im; }).catch(() => {}));
  }
  for (const item of state.list || []) {
    if (item?.id && isImageUrl(item.avatar) && !images.avatars[item.id]) {
      jobs.push(loadImage(item.avatar).then((im) => { images.avatars[item.id] = im; }).catch(() => {}));
    }
  }
  if (isImageUrl(state.caller?.avatar)) {
    jobs.push(loadImage(state.caller.avatar).then((im) => {
      images.callerAvatar = im;
      if (state.caller?.id) images.avatars[state.caller.id] = im;
    }).catch(() => {}));
  }
  await Promise.all(jobs);
  return images;
}
