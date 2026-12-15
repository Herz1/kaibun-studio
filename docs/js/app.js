import { CAST, cast, find } from './cast.js';
import { EMOTIONS, WORD2EMO, parse, dump, newLine, newScene, emotionOf, setEmotion, isSilent, zhLen } from './script.js';
import { measure, notes, split, autofix, beat, canSplit } from './doctor.js';
import { plan as direct, pace, MOODS, SOUNDS, PLACES, guessPlace, moodId, soundId } from './director.js';
import { frame, at } from './stage.js';
import { Player, decode } from './audio.js';
import { save, safe, srt, voiceSheet, cueSheet, prompt, longest, number, SHOTS } from './export.js';

const $ = s => document.querySelector(s), esc = s => String(s ?? '').replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const KEY = 'kaibun-studio-script', stage = $('#stage').getContext('2d'), strip = $('#line');
let film = { title: '', head: [], scenes: [] }, P = null, marks = new Map(), cur = 0, tab = 'doctor', undo = [], last = '', fresh = new Set(), slot = null;
const lib = { voice: new Map(), music: new Map(), sfx: new Map(), stand: new Map(), bg: new Map() };
const idea = { text: '', names: ['asahi', 'fuyuko', 'mei', 'producer'], count: 40 };
const lines = () => film.scenes.flatMap(s => s.lines), where = id => { for (const s of film.scenes) { const i = s.lines.findIndex(l => l.id === id); if (i >= 0) return [s, i, s.lines[i]]; } return []; };
const time = t => `${t / 60 | 0}:${String(t % 60 | 0).padStart(2, '0')}`;
function toast(text) { const e = $('#toast'); e.textContent = text; e.classList.add('on'); clearTimeout(toast.id); toast.id = setTimeout(() => e.classList.remove('on'), 2600); }

// ---- 状态 ----
const assets = { stand: (name, emo) => { const id = cast(name).id; return lib.stand.get(id + '/' + emo) || lib.stand.get(id) || null; }, bg: id => lib.bg.get(id) || null };
function compute() { P = direct(film, new Map([...lib.voice].map(([k, v]) => [k, { dur: v.dur }]))); marks = notes(film); }
function commit({ render = true } = {}) {
  const now = dump(film); if (now !== last) { if (last) undo.push(last); if (undo.length > 80) undo.shift(); last = now; try { localStorage.setItem(KEY, now); } catch {} }
  if (player.on) { player.stop(); playing(); }
  compute(); if (render) drawScript(); else refreshRows(); drawPanel(); cur = Math.min(cur, Math.max(0, P.lines.length - 1)); show(Math.min(player.t, P.total)); $('#undo').disabled = !undo.length;
}
function load(text, { keep = false } = {}) {
  const r = parse(text); if (!r.film.scenes.some(s => s.lines.length)) { toast('没认出台词。试试「角色: 日文 || 中文」的写法'); return false; }
  film = r.film; $('#title').value = film.title; if (!keep) { lib.voice.clear(); lib.bg.clear(); } player.stop(); playing(); cur = 0; player.t = 0; commit(); select(0); if (r.errors.length) toast(`有 ${r.errors.length} 行没认出来，从第 ${r.errors[0].line} 行开始看`); return true;
}

// ---- 台本 ----
const options = (map, v, empty) => (empty != null ? `<option value="">${empty}</option>` : '') + Object.entries(map).map(([k, x]) => `<option value="${k}"${k === v ? ' selected' : ''}>${x.zh || x}</option>`).join('');
const flags = l => [l.stop ? `停乐 ${l.stop} 秒` : '', ...l.sfx.map(s => '音效 ' + (SOUNDS[soundId(s)] || s)), ...l.tags.map(([k, v]) => `${k}${v ? '：' + v : ''}`)].filter(Boolean);
const redPen = l => (marks.get(l.id) || []).map(n => `<span>${esc(n.msg)}${n.fix ? ` <button data-do="${n.fix}">${{ split: '拆开', beat: '补一拍', dots: '改掉' }[n.fix]}</button>` : ''}</span>`).join('');
function drawScript() {
  let i = 0; const box = $('#script');
  box.innerHTML = film.scenes.map((s, n) => `<div class="scene" data-scene="${s.id}"><b>${n + 1}</b><input class="name" value="${esc(s.title)}" aria-label="场名"><input class="label" value="${esc(s.card)}" placeholder="时间地点卡：地点/时间" aria-label="时间地点卡"><select class="place" aria-label="场景">${options(PLACES, guessPlace(s.bg || s.title))}</select><select class="mood" aria-label="配乐">${options(MOODS, moodId(s.bgm), '配乐自动')}</select></div>` + s.lines.map(l => {
    const k = i++, e = P.lines[k], sil = isSilent(l);
    return `<div class="row${fresh.has(l.id) ? ' fresh' : ''}" data-id="${l.id}" data-k="${k}" style="--c:${cast(l.speaker).color}"><span class="no">${number(k)}</span><span class="who"><input value="${esc(find(l.speaker)?.zh || l.speaker)}" list="cast" aria-label="角色"></span><span class="say"><textarea class="zh" rows="1" aria-label="中文" placeholder="中文字幕">${esc(l.zh)}</textarea><textarea class="ja" rows="1" aria-label="日文" lang="ja" placeholder="日文台词">${esc(l.ja)}</textarea><span class="cue">${flags(l).map(esc).join('<i></i>')}</span><span class="red">${redPen(l)}</span></span><span><select class="emo" aria-label="情绪">${options(EMOTIONS, emotionOf(l), '自动')}</select></span><span class="sec">${sil ? '留白' : e.voice.toFixed(1)}</span><span class="tools"><button data-do="add">下面加一句</button>${canSplit(l) && zhLen(l.zh || l.ja) > 10 ? '<button data-do="split">拆开</button>' : ''}<button data-do="quiet">加沉默</button><button data-do="up">上移</button><button data-do="del">删</button></span></div>`;
  }).join('')).join('');
  fresh.clear(); refreshRows(); fit();
}
function fit() { if (CSS.supports('field-sizing', 'content')) return; for (const t of document.querySelectorAll('.row textarea')) { t.style.height = 'auto'; t.style.height = t.scrollHeight + 'px'; } }
function refreshRows() {
  for (const r of document.querySelectorAll('.row')) { const e = P.lines[+r.dataset.k], n = marks.get(r.dataset.id) || []; if (!e) continue; r.classList.toggle('bad', n.some(x => x.level === 2)); r.classList.toggle('now', +r.dataset.k === cur); r.querySelector('.red').innerHTML = redPen(e.src); const s = r.querySelector('.sec'); s.textContent = e.silent ? '留白' : e.voice.toFixed(1); s.classList.toggle('real', e.real); r.style.setProperty('--c', cast(e.speaker).color); }
}
function select(k, { seek = true, scroll = true } = {}) {
  const e = P.lines[k]; if (!e) return; cur = k; document.querySelector('.row.now')?.classList.remove('now'); const r = document.querySelector(`.row[data-k="${k}"]`); r?.classList.add('now');
  if (scroll && r) { const b = $('.script'), y = r.offsetTop - b.offsetTop; if (getComputedStyle(b).overflowY === 'auto' && (y < b.scrollTop + 40 || y + r.offsetHeight > b.scrollTop + b.clientHeight - 30)) b.scrollTo({ top: y - b.clientHeight * .35, behavior: player.on ? 'smooth' : 'auto' }); }
  if (seek) { const on = player.on; player.stop(); player.t = e.start + (on ? 0 : Math.min(.9, e.end - e.start - .05)); if (on) player.play(P, lib); show(player.t); } if (tab === 'direct') drawPanel();
}
const edit = {
  add(s, i) { const l = newLine({ speaker: s.lines[i + 1]?.speaker || s.lines[i - 1]?.speaker || s.lines[i].speaker }); s.lines.splice(i + 1, 0, l); fresh.add(l.id); return l; },
  split(s, i, l) { const p = split(l); s.lines.splice(i, 1, ...p); p.forEach(x => fresh.add(x.id)); if (p.length < 2) toast('这句没有合适的切点，手动改一下吧'); },
  quiet(s, i) { const b = beat(s.lines[i + 1]?.speaker || s.lines[i].speaker); s.lines.splice(i + 1, 0, b); fresh.add(b.id); },
  beat(s, i) { edit.quiet(s, i); },
  dots(s, i, l) { l.ja = l.ja.replace(/\.{3,}|・{3,}/g, '……'); },
  up(s, i) { if (i) s.lines.splice(i - 1, 0, ...s.lines.splice(i, 1)); },
  del(s, i) { s.lines.splice(i, 1); if (!s.lines.length && film.scenes.length > 1) film.scenes.splice(film.scenes.indexOf(s), 1); else if (!s.lines.length) s.lines.push(newLine({ speaker: 'P' })); },
};
$('#script').addEventListener('click', ev => {
  const row = ev.target.closest('.row'); if (!row) return; const b = ev.target.closest('[data-do]');
  if (b) { const made = edit[b.dataset.do](...where(row.dataset.id)); commit(); if (made) document.querySelector(`[data-id="${made.id}"] .zh`)?.focus(); return; }
  select(+row.dataset.k, { scroll: false });
});
let typing;
$('#script').addEventListener('input', ev => {
  const row = ev.target.closest('.row'), t = ev.target; if (!row) { const s = film.scenes.find(x => x.id === t.closest('.scene')?.dataset.scene); if (s && t.matches('.name')) s.title = t.value; if (s && t.matches('.label')) s.card = t.value; clearTimeout(typing); typing = setTimeout(() => commit({ render: false }), 400); return; }
  const [, , l] = where(row.dataset.id); if (t.matches('.zh')) l.zh = t.value.replace(/\n/g, ''); else if (t.matches('.ja')) l.ja = t.value.replace(/\n/g, ''); else if (t.closest('.who')) l.speaker = find(t.value)?.name || t.value.trim(); else return;
  if (t.matches('.ja') && lib.voice.delete(l.id)) toast('日文改了，这句的配音已取下'); fit(); clearTimeout(typing); typing = setTimeout(() => commit({ render: false }), 350);
});
$('#script').addEventListener('change', ev => {
  const t = ev.target, s = film.scenes.find(x => x.id === t.closest('.scene')?.dataset.scene); if (t.matches('.emo')) { setEmotion(where(t.closest('.row').dataset.id)[2], t.value); commit({ render: false }); }
  if (s && t.matches('.place')) { s.bg = PLACES[t.value].zh; commit({ render: false }); } if (s && t.matches('.mood')) { s.bgm = MOODS[t.value] || ''; commit({ render: false }); }
});

// ---- 右侧面板 ----
const num = (r, v = r.value) => v == null ? '—' : r.pct ? Math.round(v * 100) + '%' : (Number.isInteger(v) ? v : v.toFixed(1)) + (r.unit || '');
const panels = {
  doctor() {
    const d = measure(film), n = [...marks.values()].flat(), hard = n.filter(x => x.level === 2).length, fix = n.filter(x => x.fix).length, long = longest(film).filter(x => x.n > 15);
    return `<div class="verdict"><strong>${d.passed}<small> / ${d.graded}</small></strong><span>${n.length ? `${n.length} 处红笔${hard ? `，${hard} 处必须改` : ''}` : '没有红笔，可以去配音了'}</span>${fix ? `<button id="fix" class="main">一键修 ${fix} 处</button>` : ''}</div>` +
      d.rows.map(r => `<div class="gauge${r.status === 'ok' ? '' : ' off'}"><b>${r.zh}</b><span class="track"><i class="band" style="left:${r.lo / r.max * 100}%;width:${(r.hi - r.lo) / r.max * 100}%"></i><i class="pin" style="left:${Math.min(100, (r.value || 0) / r.max * 100)}%"></i></span><output>${num(r)}</output>${r.status === 'ok' ? '' : `<small>目标 ${num(r, r.lo)}–${num(r, r.hi)}。${r.hint}</small>`}</div>`).join('') +
      (long.length ? `<h3>最长的几句，先拆这些</h3><ul class="long">${long.map(x => `<li><button data-go="${x.l.id}"><b>${x.n} 字</b><span>${esc(cast(x.l.speaker).zh)}：${esc(x.l.zh || x.l.ja)}</span></button></li>`).join('')}</ul>` : '');
  },
  direct() {
    const e = P.lines[cur]; if (!e) return ''; const l = e.src, shot = Object.fromEntries(l.tags)['镜头'] || '', s = P.sfx.filter(x => x.line === e.id).map(x => SOUNDS[x.id] + (x.by === 'auto' ? '（自动）' : ''));
    return `<h2>第 ${number(cur)} 句</h2><p>${esc(cast(e.speaker).zh)}：${esc(l.zh || l.ja)}</p><div class="form">
      <label>情绪</label><select id="d-emo">${options(EMOTIONS, emotionOf(l), `自动（${EMOTIONS[e.emotion].zh}）`)}</select>
      <label>镜头</label><select id="d-shot">${options({ 近景: '近景', 全景: '全景', 推近: '推近', 震动: '震动' }, shot, `自动（${SHOTS[e.shot]}）`)}</select>
      <label>前一行音效</label><select id="d-sfx">${options(SOUNDS, soundId(l.sfx[0] || ''), '不指定')}</select>
      <label>停乐（秒）</label><input id="d-stop" type="number" min="0" max="20" step="0.5" value="${l.stop || ''}" placeholder="不停">
      <label>句前留白（秒）</label><input id="d-pre" type="number" min="0" max="5" step="0.1" value="${l.pre || ''}" placeholder="0"></div>
      <h3>这句会怎么演</h3><div class="facts"><div><b>${e.cast.map(c => esc(cast(c.name).zh)).join(' · ')}</b>同框，从左到右</div><div><b>${e.gap.toFixed(2)} 秒</b>句后留白</div><div><b>${s.join('、') || '无'}</b>音效</div></div>
      <h3>全片节奏</h3><div class="facts">${pace(P).map(r => `<div class="${r.ok ? '' : 'off'}"><b>${r.v == null ? '—' : r.v.toFixed(2)}</b>${r.zh}，目标 ${r.lo}–${r.hi}${r.unit}</div>`).join('')}</div>`;
  },
  assets() {
    const need = P.lines.filter(e => !e.silent), who = [...new Set(P.lines.map(e => cast(e.speaker)))], slots = (kind, list) => `<div class="slots">${list.map(([id, name]) => { const v = lib[kind].get(id); return `<button data-slot="${kind}:${id}" class="${v ? 'has' : ''}">${esc(name)}<small>${v ? esc(v.name || '已放入') : '选一个文件'}</small></button>`; }).join('')}</div>`;
    return `<h2>配音和素材</h2><p>文件只在这个浏览器页面里用，不会上传。关掉页面后要重新放。</p><h3>配音：${lib.voice.size} / ${need.length} 句</h3><p>先下载配音表，按表里的文件名（001.wav、002.wav……）录好或合成好，再一次全选放进来。时间轴会改用真实时长。</p><div class="row-btn"><button data-save="voice">下载配音表</button><button data-slot="voice:" class="main">放入配音</button></div>
      <h3>立绘</h3>${slots('stand', who.map(c => [c.id, c.zh]))}<p style="margin-top:8px">要按情绪换图，一次选多张，文件名里带上情绪，比如「冬优子_怒.png」。</p>
      <h3>背景</h3>${slots('bg', P.scenes.map(s => [s.id, s.title]))}<h3>配乐</h3>${slots('music', [...new Set(P.music.map(m => m.mood))].map(m => [m, MOODS[m]]))}<h3>音效</h3>${slots('sfx', [...new Set(P.sfx.map(s => s.id))].map(s => [s, SOUNDS[s]]))}`;
  },
  write() {
    return `<h2>让 AI 写初稿</h2><p>填一句梗，复制提示词，贴给你常用的模型，再把它写的台本粘回来体检。这里不联网，也不要你的密钥。</p><div class="form"><label for="w-idea">一句话梗</label><input id="w-idea" value="${esc(idea.text)}" placeholder="例：一张「今晚处理掉」的便签被误会了"><label for="w-count">大约几句</label><input id="w-count" type="number" min="10" max="400" value="${idea.count}"></div><h3>出场</h3><div class="chips">${CAST.map(c => `<label style="--c:${c.color}"><input type="checkbox" value="${c.id}"${idea.names.includes(c.id) ? ' checked' : ''}><span>${c.zh}</span></label>`).join('')}</div><div class="row-btn"><button id="w-copy" class="main">复制提示词</button><button data-open="paste">粘贴写好的台本</button></div>`;
  },
};
function drawPanel() { const p = $('#panel'), y = p.scrollTop; p.innerHTML = panels[tab](); p.scrollTop = y; for (const b of document.querySelectorAll('[data-tab]')) b.setAttribute('aria-selected', b.dataset.tab === tab); }
$('.tabs').addEventListener('click', e => { const b = e.target.closest('[data-tab]'); if (b) { tab = b.dataset.tab; $('#panel').scrollTop = 0; drawPanel(); } });
$('#panel').addEventListener('click', async e => {
  const b = e.target.closest('button'); if (!b) return;
  if (b.id === 'fix') { const log = autofix(film); log.forEach(x => (x.ids || [x.id]).forEach(i => fresh.add(i))); commit(); toast(`改了 ${log.length} 处，不满意可以撤销`); }
  if (b.dataset.go) select(lines().findIndex(l => l.id === b.dataset.go));
  if (b.dataset.slot) { slot = b.dataset.slot.split(':'); const m = $('#media'); m.accept = ['stand', 'bg'].includes(slot[0]) ? 'image/*' : 'audio/*'; m.multiple = ['voice', 'stand'].includes(slot[0]); m.value = ''; m.click(); }
  if (b.id === 'w-copy') { const text = prompt({ idea: idea.text, names: idea.names, count: idea.count }); try { await navigator.clipboard.writeText(text); toast('提示词已复制'); } catch { save('写稿提示词.txt', text); } }
});
$('#panel').addEventListener('change', e => {
  const t = e.target, l = P.lines[cur]?.src; if (t.closest('.chips')) { idea.names = [...document.querySelectorAll('.chips input:checked')].map(x => x.value); return; }
  if (t.id === 'w-idea') idea.text = t.value; else if (t.id === 'w-count') idea.count = Math.max(10, +t.value || 40);
  else if (t.id === 'd-emo') setEmotion(l, t.value); else if (t.id === 'd-shot') { l.tags = l.tags.filter(([k]) => k !== '镜头'); if (t.value) l.tags.push(['镜头', t.value]); } else if (t.id === 'd-sfx') l.sfx = t.value ? [SOUNDS[t.value]] : []; else if (t.id === 'd-stop') l.stop = Math.max(0, +t.value || 0); else if (t.id === 'd-pre') l.pre = Math.min(5, Math.max(0, +t.value || 0)); else return;
  if (t.id.startsWith('d-')) commit();
});
$('#panel').addEventListener('input', e => { if (e.target.id === 'w-idea') idea.text = e.target.value; });

// ---- 素材 ----
const image = async f => { const b = await createImageBitmap(f); b.name = f.name; return b; };
async function take(kind, id, files) {
  let ok = 0, skip = 0;
  for (const f of files) try {
    if (kind === 'voice') { const n = +(f.name.match(/\d+/)?.[0] || 0), e = P.lines[n - 1]; if (!e || e.silent) { skip++; continue; } lib.voice.set(e.id, await decode(f)); }
    else if (kind === 'stand') { const w = Object.keys(WORD2EMO).find(k => f.name.includes(k)); lib.stand.set(w ? id + '/' + WORD2EMO[w] : id, await image(f)); if (w && !lib.stand.has(id)) lib.stand.set(id, lib.stand.get(id + '/' + WORD2EMO[w])); }
    else if (kind === 'bg') lib.bg.set(id, await image(f)); else lib[kind].set(id, await decode(f)); ok++;
  } catch { skip++; }
  commit({ render: false }); toast(`放入 ${ok} 个文件${skip ? `，${skip} 个没对上或打不开` : ''}`);
}
$('#media').addEventListener('change', e => take(slot[0], slot[1], [...e.target.files]));

// ---- 播放和时间轴 ----
const player = new Player(t => { const k = at(P, t); if (k >= 0 && k !== cur) select(k, { seek: false }); show(t); }, () => playing());
function playing() { $('#play').textContent = player.on ? '暂停' : '播放'; }
function show(t) { frame(stage, P, t, assets); $('#clock').textContent = `${time(t)} / ${time(P.total)}`; drawStrip(t); }
function toggle() { if (player.on) player.stop(); else player.play(P, lib); playing(); }
$('#play').onclick = $('#stage').onclick = toggle; $('#prev').onclick = () => select(Math.max(0, cur - 1)); $('#next').onclick = () => select(Math.min(P.lines.length - 1, cur + 1));
function drawStrip(t) {
  const r = strip.getBoundingClientRect(), d = devicePixelRatio || 1; if (!r.width) return; if (strip.width !== Math.round(r.width * d) || strip.height !== Math.round(r.height * d)) { strip.width = Math.round(r.width * d); strip.height = Math.round(r.height * d); }
  const g = strip.getContext('2d'); g.setTransform(d, 0, 0, d, 0, 0); g.clearRect(0, 0, r.width, r.height); const pad = 22, X = v => pad + v / P.total * (r.width - pad * 2), small = r.height < 90, y = small ? 18 : 24, h = small ? 26 : 38;
  g.font = `700 12px "Noto Sans SC","Microsoft YaHei",sans-serif`; g.textBaseline = 'middle';
  P.scenes.forEach(s => { g.fillStyle = '#b9c9ea'; g.save(); g.beginPath(); g.rect(X(s.start), 0, X(s.end) - X(s.start) - 8, y); g.clip(); g.fillText(s.title, X(s.start), y / 2 + 1); g.restore(); g.fillStyle = 'rgba(255,255,255,.22)'; g.fillRect(X(s.start) - 4, 4, 1, r.height - 8); });
  for (const [k, e] of P.lines.entries()) { const a = X(e.voiceAt), w = Math.max(2, X(e.silent ? e.end : e.voiceAt + e.voice) - a); if (e.silent) { g.strokeStyle = '#fff'; g.lineWidth = 1; g.setLineDash([3, 3]); g.strokeRect(a + .5, y + 6.5, w - 1, h - 13); g.setLineDash([]); } else { g.fillStyle = cast(e.speaker).color; g.globalAlpha = k === cur ? 1 : .78; g.fillRect(a, y + (k === cur ? 0 : 4), w, h - (k === cur ? 0 : 8)); g.globalAlpha = 1; if ((marks.get(e.id) || []).length) { g.fillStyle = '#ff5468'; g.fillRect(a, y + h + 1, w, 3); } } }
  const my = y + h + 8, mh = small ? 10 : 17; for (const m of P.music) { let a = m.start; const cut = P.drops.filter(x => x.end > m.start && x.start < m.end), seg = (p, q) => { if (q > p) { g.fillStyle = lib.music.has(m.mood) ? '#6db3e8' : '#34508f'; g.fillRect(X(p), my, X(q) - X(p), mh); } }; for (const c of cut) { seg(a, c.start); a = c.end; } seg(a, m.end); if (!small) { g.save(); g.beginPath(); g.rect(X(m.start), my, X(m.end) - X(m.start), mh); g.clip(); g.fillStyle = '#e8f0ff'; g.fillText(MOODS[m.mood], X(m.start) + 7, my + mh / 2 + 1); g.restore(); } }
  if (!small) for (const s of P.sfx) { g.fillStyle = lib.sfx.has(s.id) ? '#ffd54d' : '#9d8a4c'; g.beginPath(); g.arc(X(s.t), my + mh + 10, 3.5, 0, 7); g.fill(); }
  g.fillStyle = '#ffd54d'; g.fillRect(X(t) - 1, 0, 2, r.height);
}
const scrub = ev => { const r = strip.getBoundingClientRect(), t = Math.max(0, Math.min(P.total, (ev.clientX - r.left - 22) / (r.width - 44) * P.total)), on = player.on; player.stop(); player.t = t; const k = at(P, t); if (k >= 0 && k !== cur) select(k, { seek: false }); show(t); if (on && ev.type === 'pointerup') player.play(P, lib); playing(); };
let wasOn = false; strip.onpointerdown = e => { wasOn = player.on; strip.setPointerCapture(e.pointerId); scrub(e); }; strip.onpointermove = e => { if (e.buttons) scrub(e); }; strip.onpointerup = () => { if (wasOn) { player.play(P, lib); playing(); } };
addEventListener('resize', () => P && drawStrip(player.t));

// ---- 打开、导出、快捷键 ----
async function sample(name) { const r = await fetch(`samples/${name}.kbs.txt`); if (!r.ok) throw Error(r.status); return r.text(); }
document.addEventListener('click', async e => {
  const b = e.target.closest('button'); for (const m of document.querySelectorAll('.menu[open]')) if (!m.contains(e.target) || b) m.open = false; if (!b) return; const o = b.dataset.open, s = b.dataset.save;
  if (o === 'file') { $('#file').value = ''; $('#file').click(); } else if (o === 'paste') { $('#paste-text').value = ''; $('#paste').showModal(); } else if (o === 'blank') load('# 新的怪文书\n== 第一场 | 背景=事务所·白天\nP: …… || ……\n'); else if (o) { try { load(await sample(o)); tab = 'doctor'; drawPanel(); } catch { toast('示例没读到，请刷新再试'); } }
  if (s) { const n = safe(film.title); if (s === 'kbs') save(n + '.kbs.txt', dump(film)); if (s === 'local') save(n + '.local.kbs.txt', dump(film, 'local')); if (s === 'srt') save(n + '.srt', srt(P)); if (s === 'srt2') save(n + '.双语.srt', srt(P, true)); if (s === 'voice') save(n + '_配音表.csv', voiceSheet(P), 'text/csv'); if (s === 'cue') save(n + '_导演表.csv', cueSheet(P), 'text/csv'); toast('已导出'); }
});
$('#file').addEventListener('change', async e => { const f = e.target.files[0]; if (f) load(await f.text()); });
$('#paste').addEventListener('close', () => { if ($('#paste').returnValue === 'ok' && load($('#paste-text').value)) { tab = 'doctor'; drawPanel(); } });
$('#title').addEventListener('change', e => { film.title = e.target.value.trim(); commit({ render: false }); });
$('#add-scene').onclick = () => { const l = newLine({ speaker: film.scenes.at(-1)?.lines.at(-1)?.speaker || 'P' }); film.scenes.push(newScene({ title: '新的一场', lines: [l] })); commit(); document.querySelector(`[data-id="${l.id}"] .zh`).focus(); };
$('#undo').onclick = () => { const t = undo.pop(); if (!t) return; last = ''; const keep = undo; undo = []; load(t, { keep: true }); undo = keep; $('#undo').disabled = !undo.length; };
addEventListener('keydown', e => { const typing = e.target.matches('input,textarea,select'); if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z' && !typing) { e.preventDefault(); $('#undo').click(); } if (typing || e.target.matches('button,summary')) return; if (e.code === 'Space') { e.preventDefault(); toggle(); } if (e.key === 'ArrowDown') { e.preventDefault(); $('#next').click(); } if (e.key === 'ArrowUp') { e.preventDefault(); $('#prev').click(); } });
document.body.insertAdjacentHTML('beforeend', `<datalist id="cast">${CAST.map(c => `<option value="${c.zh}">`).join('')}</datalist>`);

let saved = ''; try { saved = localStorage.getItem(KEY) || ''; } catch {}
await document.fonts.load('900 40px "KB Serif"').catch(() => {});
if (!saved || !load(saved)) load(await sample('panel'));
document.documentElement.dataset.ready = '1';
