/* 纯逻辑保持在顶部，Node 可直接导入，无需 DOM。 */
export function formatTime(value, tenths = false) {
  const seconds = Math.max(0, Number(value) || 0);
  const whole = Math.floor(seconds);
  const hours = Math.floor(whole / 3600);
  const base = `${String(Math.floor(whole / 60) % 60).padStart(2, '0')}:${String(whole % 60).padStart(2, '0')}`;
  return (hours ? `${hours}:` : '') + base + (tenths ? `.${Math.floor(seconds * 10) % 10}` : '');
}
export function locateTime(scenes, lines, time) {
  const t = Math.max(0, Number(time) || 0);
  const scene = scenes.find(s => t >= Number(s.start) && t < Number(s.end)) || null;
  const line = lines.find(l => t >= Number(l.start) && t < Number(l.end)) || null;
  return { scene, line };
}
const GUARD_STALE_CODES = new Set(['cues-invalidated', 'acting-cues-invalidated']);
const findingCodeNames = {
  'outfit-missing-action': '衣装缺动作',
  'cues-invalidated': '演出已作废',
  'acting-cues-invalidated': '演出已作废',
};
export function findingCodeLabel(code) {
  return findingCodeNames[code] || code || '检查问题';
}
export function hasCuesInvalidated(row, findings = []) {
  if (!row) return false;
  if (row.cuesInvalidated) return true;
  return Array.isArray(findings) && findings.some(f => f?.line === row.id && GUARD_STALE_CODES.has(f.code));
}
export function hasOutfitMissingAction(row, findings = []) {
  if (!row) return false;
  return Array.isArray(findings) && findings.some(f => f?.line === row.id && f.code === 'outfit-missing-action');
}
export function hasGuardIssue(row, findings = []) {
  return hasOutfitMissingAction(row, findings) || hasCuesInvalidated(row, findings);
}
export function filterLines(lines, filters = {}, findings = []) {
  const query = String(filters.query || '').trim().toLocaleLowerCase();
  return lines.filter(row => {
    if (filters.scene !== '' && filters.scene != null && String(row.sceneIndex) !== String(filters.scene)) return false;
    if (filters.speaker && row.speaker !== filters.speaker) return false;
    const verdict = row.mark?.verdict;
    const status = filters.status || '';
    if (status === 'failed' && row.audit?.passed !== false) return false;
    if (status === 'pending' && !['redo', 'rewrite', 'hold'].includes(verdict)) return false;
    if (['ok', 'redo', 'rewrite', 'hold'].includes(status) && verdict !== status) return false;
    if (status === 'unmarked' && verdict) return false;
    if (status === 'missing' && row.audio && row.state !== 'missing') return false;
    if (status === 'stale' && row.state !== 'stale') return false;
    if (status === 'findings' && !findings.some(f => f.line === row.id || (!f.line && String(f.scene) === String(row.sceneIndex)))) return false;
    if (status === 'guards' && !hasGuardIssue(row, findings)) return false;
    return !query || [row.text, row.translation, row.mark?.note, row.id].some(v => String(v || '').toLocaleLowerCase().includes(query));
  });
}
export function timelineSegments(scenes, lines, seconds) {
  const total = Math.max(0, Number(seconds) || 0);
  return scenes.map(scene => {
    const start = Math.max(0, Math.min(total, Number(scene.start) || 0));
    const end = Math.max(start, Math.min(total, Number(scene.end) || 0));
    const duration = end - start;
    return {
      scene, left: total ? start / total * 100 : 0, width: total ? duration / total * 100 : 0,
      lines: lines.filter(row => row.sceneId === scene.id || String(row.sceneIndex) === String(scene.index)).map(row => {
        const a = Math.max(start, Math.min(end, Number(row.start) || 0));
        const b = Math.max(a, Math.min(end, Number(row.end) || 0));
        return { row, left: duration ? (a - start) / duration * 100 : 0, width: duration ? (b - a) / duration * 100 : 0 };
      })
    };
  });
}

const issueNames = { 'text-mismatch': '文本不符', 'vocal-sound': '台本外发声', 'ellipsis-without-pause': '省略号无停顿' };
const verdictNames = { ok: '通过', redo: '重录', rewrite: '改词', hold: '待定' };
const actionNames = { mark: '更新标记', patch: '修改台词或演出', check: '运行检查', redo: '生成候选录音', choose: '采用候选录音', render: '渲染预览', finding: '更新问题', rollback: '回退工程', export: '导出资料' };
const state = {
  projectId: '', data: null, generation: 0, selected: null, detail: null, detailToken: 0, detailDirty: false, detailDrafts: new Map(),
  filters: { scene: '', speaker: '', status: '', query: '' }, visible: [], rows: new Map(), sceneNodes: new Map(),
  drafts: new Map(), editing: null, deferredRows: new Set(), mutations: new Set(), detailPending: false,
  t: 0, playing: false, rate: 1, volume: .8, source: 'auto', mode: 'audio', sourceKey: '', sourceBase: 0,
  anchorTime: 0, anchorNow: 0, audioKey: '', audioExpected: false, audioWasPlaying: false, mediaEpoch: 0, audioSnapshot: null, sourceSnapshot: null,
  badMedia: new Set(), solo: null, dragging: null, currentId: null, sceneId: null, follow: true, filteredOnly: false,
  video: null, audio: null, bgm: null, bgmKey: '', bgmReady: false, raf: 0, uiStamp: 0,
  seq: 0, logs: [], polling: false, pollTimer: null, jobs: new Map(), mock: false, mockData: null, mockAudio: '',
  modalFocus: null, tab: 'line', loading: false, checking: false, hiddenAt: 0,
  pictureMode: 'compact', pictureSize: 'compact'
};
const $ = selector => document.querySelector(selector);
const el = (tag, className = '', value) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (value !== undefined) node.textContent = String(value ?? '');
  return node;
};
function button(text, title, action) {
  const node = el('button', '', text); node.type = 'button'; node.title = title;
  if (action) node.dataset.action = action;
  return node;
}
function showNotice(message, info = false) {
  if (typeof document === 'undefined') return;
  $('#notice-text').textContent = message; $('#notice').classList.toggle('info', info); $('#notice').hidden = false;
}
async function guarded(fn) { try { return await fn(); } catch (error) { showNotice(error.message || '操作未完成，请重试。'); } }
const clone = value => value == null ? value : JSON.parse(JSON.stringify(value));
function numeric(value, fallback = 0) { return Number.isFinite(Number(value)) ? Number(value) : fallback; }
function totalTime() { return Math.max(0, numeric(state.data?.project?.seconds), ...((state.data?.scenes || []).map(s => numeric(s.end)))); }
function rowById(id) { return state.data?.lines.find(row => row.id === id); }
function sceneByRow(row) { return state.data?.scenes.find(s => s.id === row?.sceneId || String(s.index) === String(row?.sceneIndex)); }
function stamp(value) { if (!value) return '时间未知'; const date = new Date(value); return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString('zh-CN', { hour12: false }); }
function issueText(issue) { const code = typeof issue === 'string' ? issue : issue?.code || issue?.type; return issueNames[code] || code || issue?.message || '自检问题'; }
function pretty(value) { if (value == null || value === '') return '暂无记录'; return typeof value === 'string' ? value : JSON.stringify(value, null, 2); }
function safeURL(value) {
  if (!value) return '';
  try { const url = new URL(value, location.href); return ['http:', 'https:', 'blob:'].includes(url.protocol) || (state.mock && /^data:(image|audio|video)\//.test(url.href)) ? url.href : ''; } catch { return ''; }
}
function mediaURL(value) { return typeof value === 'string' ? safeURL(value) : ''; }

/* Presentation-only palette helpers; no changes to project or playback data. */
function speakerTone(value) {
  const hex = /^#[\da-f]{6}$/i.test(value || '') ? value : /^#[\da-f]{3}$/i.test(value || '') ? '#' + value.slice(1).split('').map(c => c + c).join('') : '#8fa3bf';
  let rgb = hex.slice(1).match(/../g).map(c => parseInt(c, 16));
  const luminance = channels => channels.map(c => c / 255).map(c => c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4).reduce((sum, c, i) => sum + c * [.2126, .7152, .0722][i], 0);
  // Keep very pale / dark character swatches visible on both paper and navy.
  for (let i = 0; i < 60 && (luminance(rgb) < .22 || luminance(rgb) > .58); i++) {
    const target = luminance(rgb) < .22 ? 255 : 0;
    rgb = rgb.map(c => Math.round(c * .95 + target * .05));
  }
  const light = luminance(rgb);
  return { color: '#' + rgb.map(c => c.toString(16).padStart(2, '0')).join(''), ink: (light + .05) / .05 >= 1.05 / (light + .05) ? '#000000' : '#ffffff' };
}
function tintSpeaker(node, id) {
  const tone = speakerTone(state.data?.speakers[id]?.color);
  node.style.setProperty('--speaker', tone.color);
  node.style.setProperty('--speaker-color', tone.color);
  node.style.setProperty('--speaker-ink', tone.ink);
}
function speakerAvatar(id, name) {
  const url = mediaURL(state.data?.speakers[id]?.avatar);
  const node = el(url ? 'img' : 'span', 'speaker-dot speaker-avatar', url ? undefined : [...String(name || '旁')][0]);
  if (url) { node.src = url; node.alt = ''; node.loading = 'lazy'; }
  else node.setAttribute('aria-hidden', 'true');
  tintSpeaker(node, id); return node;
}
const appearanceGroups = [
  ['illumination STARS', 'stars', ['mano','hiori','meguru']],
  ['L’Antica', 'antica', ['kogane','mamimi','sakuya','yuika','kiriko']],
  ['放课后CLIMAX GIRLS', 'climax', ['kaho','chiyoko','juri','rinze','natsuha']],
  ['ALSTROEMERIA', 'alstroemeria', ['amana','tenka','chiyuki']],
  ['Straylight', 'straylight', ['asahi','fuyuko','mei']],
  ['noctchill', 'noctchill', ['toru','madoka','koito','hinana']],
  ['SHHis', 'shhis', ['nichika','mikoto']],
  ['CoMETIK', 'cometik', ['luca','hana','haruki']],
  ['事务所', 'office', ['producer','president','hazuki','narrator']]
];
function scenePalette(scene) {
  const named = appearanceGroups.find(([name]) => String(scene.group || scene.name || '').replaceAll("'", '’').toLowerCase().includes(name.toLowerCase()));
  const cast = (scene.cast || []).map(c => typeof c === 'string' ? c : c.character);
  const speakers = cast.length ? cast : (state.data?.lines || []).filter(row => row.sceneId === scene.id || String(row.sceneIndex) === String(scene.index)).map(row => row.speaker);
  return named || appearanceGroups.slice(0, -1).map(group => ({ group, n: speakers.filter(id => group[2].includes(id)).length })).sort((a, b) => b.n - a.n).find(item => item.n)?.group || appearanceGroups.at(-1);
}
function tintScene(node, scene) { node.style.setProperty('--group', `var(--group-${scenePalette(scene)[1]})`); }

/* 所有 HTTP 请求统一从这里进入，包括演示数据和任务轮询。 */
async function api(path, data) {
  try {
    if (state.mock && path !== '/review.mock.json') {
      if (!state.mockData) { state.mockData = await api('/review.mock.json'); prepareMock(); }
      const result = mockAPI(path, data);
      if (data !== undefined) showNotice('演示模式，未保存', true);
      return clone(result);
    }
    const url = new URL(path, location.origin);
    if (url.pathname.startsWith('/api/review/') && url.pathname !== '/api/review/projects' && data === undefined && !url.searchParams.has('project')) url.searchParams.set('project', state.projectId);
    const options = data === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ project: state.projectId, by: 'human', ...data }) };
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 45000);
    let response;
    try { response = await fetch(url.href, { ...options, signal: controller.signal }); }
    catch { throw new Error('制作台服务没有响应（7863）'); }
    finally { clearTimeout(timeout); }
    let result;
    try { result = await response.json(); } catch { throw new Error(`制作台返回无法读取的数据（${response.status}），请检查审片接口。`); }
    if (!response.ok) throw new Error(result?.error ? '操作失败：' + result.error : `操作失败（${response.status}）`);
    return result;
  } catch (error) { showNotice(error.message); throw error; }
}

/* 演示适配器：GET 只读样本，POST 仅修改内存。提示音不访问其它媒体。 */
function prepareMock() {
  const audio = state.mockAudio || (state.mockAudio = mockTone());
  for (const row of state.mockData.table.lines) if (row.audio) row.audio = audio;
  for (const revision of state.mockData.revisions || []) for (const row of revision.snapshot?.lines || []) if (row.audio) row.audio = audio;
  for (const detail of Object.values(state.mockData.details || {})) {
    for (const candidate of detail.candidates || []) candidate.audio = audio;
  }
}
function mockTone() {
  const rate = 8000, seconds = 6, buffer = new ArrayBuffer(44 + rate * seconds * 2), view = new DataView(buffer);
  const word = (offset, text) => { for (let i = 0; i < text.length; i++) view.setUint8(offset + i, text.charCodeAt(i)); };
  word(0, 'RIFF'); view.setUint32(4, buffer.byteLength - 8, true); word(8, 'WAVE'); word(12, 'fmt '); view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true); view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true); word(36, 'data'); view.setUint32(40, buffer.byteLength - 44, true);
  for (let i = 0; i < rate * seconds; i++) { const t = i / rate, phase = t % 1; view.setInt16(44 + i * 2, phase < .36 ? Math.sin(t * 440 * Math.PI * 2) * Math.sin(phase / .36 * Math.PI) * 2600 : 0, true); }
  return URL.createObjectURL(new Blob([buffer], { type: 'audio/wav' }));
}
function mockLog(action, row, data) {
  const table = state.mockData.table;
  const entry = { seq: ++table.seq, at: new Date().toISOString(), by: 'human', action, line: row?.id, scene: row?.sceneIndex, after: clone(data) };
  state.mockData.logs.push(entry);
  if (action === 'patch' || action === 'choose') state.mockData.revisions.unshift({ id: `demo-${table.seq}`, at: entry.at, by: entry.by, summary: actionNames[action], changes: clone(data), snapshot: clone(table) });
}
function mockAPI(path, data) {
  const url = new URL(path, location.origin), name = url.pathname.split('/').pop();
  const mock = state.mockData, table = mock.table;
  const id = data?.line || url.searchParams.get('line'), row = table.lines.find(r => r.id === id);
  if (data === undefined) {
    if (name === 'projects') return [{ ...table.project, lines: table.lines.length, scenes: table.scenes.length, voiced: table.lines.filter(r => r.audio).length, flagged: table.lines.filter(r => r.audit?.passed === false).length }];
    if (name === 'table') return table;
    if (name === 'line') { if (!row) throw new Error('找不到这句演示台词。'); return { ...(mock.details[row.id] || {}), row, history: mock.logs.filter(l => l.line === row.id) }; }
    if (name === 'log') return { seq: table.seq, items: mock.logs.filter(l => l.seq > numeric(url.searchParams.get('since'))) };
    if (name === 'revisions') return mock.revisions.map(({ snapshot, ...revision }) => revision);
    if (name === 'job') return { status: 'completed', progress: 100, log: ['演示任务完成，未访问语音或渲染服务。'], result: {} };
    throw new Error('演示数据没有这个接口。');
  }
  if (['mark', 'patch', 'choose'].includes(name) && !row) throw new Error('找不到要修改的句子。');
  if (name === 'mark') { row.mark = { verdict: data.verdict ?? null, note: data.note ?? row.mark?.note ?? '', by: 'human', at: new Date().toISOString() }; mockLog(name, row, row.mark); return { row }; }
  if (name === 'patch') {
    mockLog(name, row, data.fields);
    const oldGap = numeric(row.preGap) + numeric(row.postGap);
    Object.assign(row, data.fields);
    if ('preGap' in data.fields || 'postGap' in data.fields) {
      const delta = numeric(row.preGap) + numeric(row.postGap) - oldGap;
      row.duration = Math.max(0, numeric(row.duration) + delta); row.end = numeric(row.start) + row.duration;
      for (const following of table.lines) if (following.n > row.n) { following.start += delta; following.end += delta; }
      for (const scene of table.scenes) { const rows = table.lines.filter(line => line.sceneId === scene.id); if (rows.length) { scene.start = rows[0].start; scene.end = rows[rows.length - 1].end; } }
      table.project.seconds += delta;
    }
    if ('text' in data.fields) row.state = 'stale';
    if ('translation' in data.fields) row.cues = [{ start: 0, end: row.duration, text: row.translation }];
    return { row, revision: 'demo-' + table.seq };
  }
  if (name === 'finding') { table.findings = table.findings.filter(f => f.id !== data.remove); mockLog(name, row, data); return { findings: table.findings }; }
  if (name === 'check') { mockLog(name, null, {}); return { findings: table.findings, stats: table.stats }; }
  if (name === 'rollback') { const revision = mock.revisions.find(r => r.id === data.revision); if (revision?.snapshot) mock.table = clone(revision.snapshot); mock.table.seq = ++table.seq; prepareMock(); return { project: mock.table.project, revision: data.revision }; }
  if (name === 'export') {
    const content = JSON.stringify(table, null, 2);
    return { folder: '演示目录（仅内存，文件未写入本机）', files: [{ name: '演示审片数据.json', bytes: new Blob([content]).size, url: URL.createObjectURL(new Blob([content], { type: 'application/json' })) }] };
  }
  if (name === 'redo') {
    for (const lineId of data.lines || []) {
      const target = table.lines.find(r => r.id === lineId), detail = mock.details[lineId] ||= { candidates: [] };
      for (let i = 0; i < 2; i++) detail.candidates.push({ file: `demo-${table.seq}-${i}.wav`, audio: table.lines.find(r => r.audio).audio, take: detail.candidates.length + 1, variant: 'break', speed: .9, audit: { passed: true, issues: [], similarity: .99 }, chosen: false, at: new Date().toISOString() });
      target.candidates = detail.candidates.length; mockLog(name, target, {});
    }
  } else if (name === 'choose') {
    const candidates = mock.details[id]?.candidates || [];
    mockLog(name, row, { file: data.file });
    candidates.forEach(c => { c.chosen = c.file === data.file; });
    const chosen = candidates.find(c => c.chosen);
    if (chosen) { row.audio = chosen.audio; row.audit = chosen.audit; row.state = 'voiced'; }
  } else if (name === 'render') { mockLog(name, null, {}); }
  else throw new Error('演示模式暂不支持此操作。');
  return { jobId: `demo-${table.seq}` };
}

/* 工程载入、行级合并及协作同步。 */
function normalizeTable(data) {
  if (!data?.project || !Array.isArray(data.lines) || !Array.isArray(data.scenes)) throw new Error('审片表缺少工程、场景或台词数据。');
  return { ...data, speakers: data.speakers || {}, findings: data.findings || [], stats: data.stats || {} };
}
async function loadProject(id) {
  pause(); state.generation++; const generation = state.generation;
  state.loading = true; state.projectId = id; state.data = null; state.seq = 0; state.logs = []; state.selected = null;
  $('#pane-line').replaceChildren(el('p', 'empty', '正在读取工程…')); $('#pane-findings').replaceChildren(); $('#pane-log').replaceChildren(); $('#stats').replaceChildren();
  state.detailToken++; state.detail = null; state.detailDirty = false; state.editing = null;
  state.drafts.clear(); state.detailDrafts.clear(); state.deferredRows.clear(); state.badMedia.clear(); state.mutations.clear();
  $('#lines').replaceChildren(el('p', 'empty', '正在读取工程…')); $('#play').disabled = true;
  state.video.hidden = true; $('#fallback-stage').hidden = false; $('#background').hidden = true; $('#avatar').hidden = true; $('.stage-placeholder').hidden = false; $('#stage-scene').textContent = '正在读取工程…'; $('#stage-speaker').textContent = ''; $('#caption-zh').textContent = ''; $('#caption-ja').textContent = ''; $('#clock').textContent = '00:00 / 00:00'; $('#segments').replaceChildren(); $('#scene-ticks').replaceChildren(); $('#playhead').style.left = '0%'; $('#stale-badge').hidden = true;
  try {
    const data = normalizeTable(await api(`/api/review/table?project=${encodeURIComponent(id)}`));
    if (generation !== state.generation) return;
    state.data = data; state.t = 0; state.currentId = null; state.sceneId = null; state.sourceKey = ''; state.audioKey = ''; state.bgmKey = '';
    state.seq = numeric(data.seq); state.filters = { scene: '', speaker: '', status: '', query: '' };
    for (const id of ['filter-scene', 'filter-speaker', 'filter-status', 'search']) $('#' + id).value = '';
    const url = new URL(location.href); url.searchParams.set('project', id); history.replaceState(null, '', url);
    $('#project').value = id; updateStudioLinks(); buildFilterOptions(); renderStats(); renderTable(); renderTimeline(); renderFindings(); renderLogs();
    $('#play').disabled = !state.data.lines.length; refreshFrame(true);
    const requested = new URL(location.href).searchParams.get('line');
    const first = rowById(requested) || state.data.lines[0];
    if (first) selectRow(first.id, { seek: true }); else $('#pane-line').replaceChildren(el('p', 'empty', '这个工程还没有台词。'));
    try {
      const activity = await api(`/api/review/log?project=${encodeURIComponent(id)}&since=0`);
      if (generation === state.generation) { state.logs = (activity.items || []).slice(-400); renderLogs(); }
    } catch { /* 日志不可读时仍保留已经载入的工程，下一轮重试。 */ }
  } catch (error) { if (generation === state.generation) $('#lines').replaceChildren(el('p', 'empty', '工程载入失败：' + error.message)); throw error; }
  finally { if (generation === state.generation) state.loading = false; }
}
function updateStudioLinks() { $('#studio').href = '/?project=' + encodeURIComponent(state.projectId); }
function addOption(select, value, label) { const option = el('option', '', label); option.value = String(value); select.append(option); }
function projectOptionLabel(project) {
  return `${project.id} · ${project.title || '未命名工程'} · ${numeric(project.lines)} 句 / ${numeric(project.flagged)} 未过`;
}
function setPictureMode(mode, remember = true) {
  state.pictureMode = ['compact', 'expanded', 'hidden'].includes(mode) ? mode : 'compact';
  if (state.pictureMode !== 'hidden') state.pictureSize = state.pictureMode;
  $('.player-panel').dataset.pictureMode = state.pictureMode;
  $('#stage').hidden = state.pictureMode === 'hidden';
  const expanded = state.pictureMode === 'expanded', hidden = state.pictureMode === 'hidden';
  $('#picture-size').textContent = expanded ? '收起画面' : '放大画面';
  $('#picture-size').title = expanded ? '收起画面（F）' : '放大画面（F）';
  $('#picture-size').setAttribute('aria-pressed', String(expanded));
  $('#picture-hide').textContent = hidden ? '显示画面' : '隐藏画面';
  $('#picture-hide').title = hidden ? '恢复隐藏前的画面大小' : '隐藏画面，只保留时间轴与控制条';
  $('#picture-hide').setAttribute('aria-pressed', String(hidden));
  if (remember) { try { localStorage.setItem('review.picture', JSON.stringify({ mode: state.pictureMode, size: state.pictureSize })); } catch { /* 禁用存储时仍可切换。 */ } }
}
function restorePictureMode() {
  try {
    const saved = JSON.parse(localStorage.getItem('review.picture'));
    if (saved?.size === 'expanded') state.pictureSize = 'expanded';
    setPictureMode(saved?.mode, false);
  } catch { setPictureMode('compact', false); }
}
function togglePictureSize() { setPictureMode(state.pictureMode === 'expanded' ? 'compact' : 'expanded'); }
function buildFilterOptions() {
  $('#filter-scene').replaceChildren(); addOption($('#filter-scene'), '', '全部场景');
  for (const scene of state.data.scenes) addOption($('#filter-scene'), scene.index, scene.name || `场景 ${scene.index + 1}`);
  $('#filter-speaker').replaceChildren(); addOption($('#filter-speaker'), '', '全部说话人');
  const speakers = new Map(state.data.lines.map(r => [r.speaker, r.speakerName || state.data.speakers[r.speaker]?.name || r.speaker]));
  for (const [id, name] of speakers) addOption($('#filter-speaker'), id, name);
}
function renderStats() {
  const rows = state.data.lines, stats = state.data.stats;
  const values = [ ['句数', rows.length], ['已配音', rows.filter(r => r.audio).length], ['自检未过', rows.filter(r => r.audit?.passed === false).length, 'failed'], ['待处理标记', rows.filter(r => ['redo', 'rewrite', 'hold'].includes(r.mark?.verdict)).length, 'pending'], ['总时长', formatTime(totalTime())], ['语速中位 / 目标 4.6', stats.medianMoraPerSecond == null ? '暂无' : numeric(stats.medianMoraPerSecond).toFixed(2), null, stats.medianMoraPerSecond, 4.6], ['停顿中位 / 目标 0.9', stats.medianPause == null ? '暂无' : numeric(stats.medianPause).toFixed(2) + ' 秒', null, stats.medianPause, .9] ];
  const option = [...$('#project').options].find(option => option.value === state.projectId);
  if (option) option.textContent = projectOptionLabel({ ...state.data.project, id: state.projectId, lines: rows.length, flagged: rows.filter(row => row.audit?.passed === false).length });
  $('#stats').replaceChildren(...values.map(([label, value, filter, raw, target]) => {
    const node = filter ? button(label, `筛选${label}`) : el('span', '', label); node.className = 'stat';
    if (filter) { node.dataset.filterStatus = filter; node.setAttribute('aria-pressed', String(state.filters.status === filter)); }
    if (raw != null && Number.isFinite(Number(raw)) && Math.abs(Number(raw) / target - 1) > .15 + Number.EPSILON) {
      node.classList.add('warn'); node.title = `${label}：偏离目标 ${(Math.abs(Number(raw) / target - 1) * 100).toFixed(1)}%`;
      node.append(el('span', 'deviation-arrow', Number(raw) > target ? '↑' : '↓'));
    }
    node.append(el('strong', '', value)); return node;
  }));
}
function rowProtected(id) { return state.editing?.id === id || state.drafts.has(id) || state.mutations.has(id) || state.rows.get(id)?.contains(document.activeElement); }
function replaceRow(row, remote = false) {
  const old = state.rows.get(row.id);
  if (!old) return;
  if (rowProtected(row.id)) {
    // 只更新未编辑的单元格；保留原输入节点、焦点、光标及尚未保存的文字。
    const fresh = buildRow(row), active = document.activeElement;
    for (const index of [0, 1, 2]) {
      if ((index !== 1 || state.editing?.id !== row.id) && !old.children[index].contains(active)) old.children[index].replaceWith(fresh.children[index].cloneNode(true));
    }
    for (const mark of old.querySelectorAll('[data-verdict]')) mark.setAttribute('aria-pressed', String(row.mark?.verdict === mark.dataset.verdict));
    const note = old.querySelector('[data-note]');
    if (note && !state.drafts.has(row.id) && note !== active) note.value = row.mark?.note || '';
    const by = old.querySelector('.mark-by');
    if (row.mark?.by && row.mark.by !== 'human') { if (by) by.textContent = '标记者：' + row.mark.by; else old.querySelector('.line-marks').append(el('small', 'mark-by', '标记者：' + row.mark.by)); }
    else by?.remove();
    old.classList.toggle('selected', row.id === state.selected); old.classList.toggle('current', row.id === state.currentId);
    if (remote) { old.classList.remove('remote-change'); void old.offsetWidth; old.classList.add('remote-change'); }
    state.deferredRows.add(row.id); return;
  }
  const node = buildRow(row); if (remote) node.classList.add('remote-change'); old.replaceWith(node); state.rows.set(row.id, node); state.deferredRows.delete(row.id);
}
function flushRow(id) { setTimeout(() => { if (!rowProtected(id)) { const row = rowById(id); if (row) replaceRow(row); } }, 0); }
function applyRow(row) {
  if (!row) return;
  const index = state.data.lines.findIndex(r => r.id === row.id);
  if (index < 0) return;
  state.data.lines[index] = row; replaceRow(row); refreshVisible(false); renderStats(); renderTimeline(); refreshSceneHeaders(); refreshFrame(true);
}
async function refreshData({ remote = false, detail = false } = {}) {
  const generation = state.generation, id = state.projectId;
  const fresh = normalizeTable(await api(`/api/review/table?project=${encodeURIComponent(id)}`));
  if (generation !== state.generation) return;
  const old = state.data;
  // 每行比较并替换；保留输入、播放用的媒体及主时间点。
  state.data = fresh;
  const sameShape = old.lines.length === fresh.lines.length && old.lines.every((row, i) => row.id === fresh.lines[i]?.id && row.sceneId === fresh.lines[i]?.sceneId);
  if (!sameShape && !state.editing && !state.drafts.size && !$('#lines').contains(document.activeElement)) renderTable();
  else for (const row of fresh.lines) {
    const previous = old.lines.find(r => r.id === row.id);
    const guardChanged =
      hasOutfitMissingAction(previous, old.findings) !== hasOutfitMissingAction(row, fresh.findings) ||
      hasCuesInvalidated(previous, old.findings) !== hasCuesInvalidated(row, fresh.findings);
    if (guardChanged || JSON.stringify(previous) !== JSON.stringify(row)) replaceRow(row, remote);
  }
  refreshVisible(false); renderStats(); renderTimeline(); refreshSceneHeaders(); renderFindings();
  if (detail && state.selected && !state.detailDirty && !$('#pane-line').contains(document.activeElement)) await loadDetail(state.selected);
  refreshFrame(true);
}
async function pollLog() {
  if (document.hidden || state.polling || state.loading || !state.data) return;
  state.polling = true; const generation = state.generation;
  try {
    const result = await api(`/api/review/log?project=${encodeURIComponent(state.projectId)}&since=${state.seq}`);
    if (generation !== state.generation) return;
    if ((result.items || []).length) {
      const known = new Set(state.logs.map(l => l.seq));
      state.logs.push(...result.items.filter(l => !known.has(l.seq))); state.logs = state.logs.slice(-400); renderLogs();
      await refreshData({ remote: true, detail: true });
    }
    // 只有表同步成功才前进游标，失败后仍可重试。
    state.seq = Math.max(state.seq, numeric(result.seq));
  } finally { state.polling = false; }
}

/* 台词表：所有用户内容通过 textContent/value，表内统一事件委托。 */
function auditBadges(audit) {
  const wrap = el('div', 'badges');
  if (!audit) wrap.append(el('span', 'badge', '未自检'));
  else if (audit.passed) wrap.append(el('span', 'badge pass', '✓ 自检通过'));
  else { for (const issue of audit.issues || []) wrap.append(el('span', 'badge fail', issueText(issue))); if (!wrap.children.length) wrap.append(el('span', 'badge fail', '自检未过')); }
  return wrap;
}
function buildRow(row) {
  const node = el('article', 'line-row'); node.dataset.id = row.id; node.tabIndex = 0; node.setAttribute('aria-label', `第${row.n}句，${row.speakerName || row.speaker}`);
  tintSpeaker(node, row.speaker);
  node.classList.toggle('selected', row.id === state.selected); node.classList.toggle('current', row.id === state.currentId);
  const who = el('div'); who.append(el('span', 'line-number', String(row.n).padStart(3, '0')));
  const name = el('strong', 'speaker-name'); const label = row.speakerName || state.data.speakers[row.speaker]?.name || row.speaker || '旁白'; name.append(speakerAvatar(row.speaker, label), document.createTextNode(label));
  const idCopy = button(row.id, `点击复制台词 id：${row.id}`, 'copy-id'); idCopy.className = 'line-id'; idCopy.setAttribute('aria-label', `复制台词 id ${row.id}`); who.append(name, idCopy);
  const texts = el('div', 'line-copy');
  for (const [field, className, title] of [['text', 'line-text', '日文台词'], ['translation', 'line-translation', '中文字幕']]) {
    const cell = el('div', className, row[field] || '（空）'); cell.dataset.edit = field; cell.title = `双击编辑${title}；Enter 保存，Esc 取消`; if (field === 'text') cell.lang = 'ja'; texts.append(cell);
  }
  const listening = el('div', 'line-audio'); listening.title = `${numeric(row.audioDuration || row.duration).toFixed(2)} 秒 · ${row.audit?.moraPerSecond == null ? '暂无语速' : numeric(row.audit.moraPerSecond).toFixed(2) + ' 拍/秒'}`;
  const audition = button('▶ 试听', '只播放本句录音；' + listening.title, 'listen'); audition.disabled = !row.audio; listening.append(audition, el('small', '', listening.title), auditBadges(row.audit));
  if (!row.audio || row.state === 'missing') listening.append(el('span', 'badge warn', '未配音'));
  if (row.state === 'stale') listening.append(el('span', 'badge warn', '文本已改未重录'));
  if (row.state === 'locked') listening.append(el('span', 'badge', '固定预录音'));
  if (hasOutfitMissingAction(row, state.data?.findings)) listening.append(el('span', 'badge missing', '衣装缺动作'));
  if (hasCuesInvalidated(row, state.data?.findings)) listening.append(el('span', 'badge stale', '演出已作废'));
  const marking = el('div', 'line-marks'), marks = el('div', 'mark-buttons');
  for (const [verdict, title] of Object.entries(verdictNames)) { const control = button(title, `标记${title}；再次点击清除`, 'mark'); control.dataset.verdict = verdict; control.setAttribute('aria-pressed', String(row.mark?.verdict === verdict)); marks.append(control); }
  const note = el('input'); note.type = 'text'; note.value = state.drafts.get(row.id) ?? row.mark?.note ?? ''; note.placeholder = '备注（失焦或回车保存）'; note.dataset.note = row.id; note.setAttribute('aria-label', `第${row.n}句备注`); note.title = '备注失焦或回车保存';
  marking.append(marks, note);
  if (row.mark?.by && row.mark.by !== 'human') marking.append(el('small', 'mark-by', '标记者：' + row.mark.by));
  node.append(who, texts, listening, marking); return node;
}
function sceneHeader(scene, rows) {
  const head = el('header', 'scene-heading'); head.dataset.scene = scene.id;
  tintScene(head, scene); head.append(el('span', 'group-tag', scenePalette(scene)[0]));
  head.append(el('h3', '', scene.name || `场景 ${scene.index + 1}`), el('small', 'scene-summary', `${formatTime(scene.start)}–${formatTime(scene.end)} · ${rows.length} 句 · ${rows.filter(r => r.audit?.passed === false).length} 句未过 · ${scene.clip ? scene.clip.stale ? '预览片已过期' : '预览片可用' : '无预览片'}`));
  const control = button('渲染本场', '渲染这个场景的预览片', 'render'); control.dataset.sceneIndex = scene.index; head.append(control); return head;
}
function renderTable() {
  state.rows.clear(); state.sceneNodes.clear(); const fragment = document.createDocumentFragment();
  for (const scene of state.data.scenes) {
    const rows = state.data.lines.filter(r => r.sceneId === scene.id || String(r.sceneIndex) === String(scene.index));
    const section = el('section', 'scene-group'); section.append(sceneHeader(scene, rows));
    for (const row of rows) { const node = buildRow(row); state.rows.set(row.id, node); section.append(node); }
    state.sceneNodes.set(scene.id, section); fragment.append(section);
  }
  fragment.append(el('p', 'empty no-results', '没有符合筛选条件的台词。')); $('#lines').replaceChildren(fragment); refreshVisible(false);
}
function refreshSceneHeaders() {
  for (const scene of state.data.scenes) {
    const section = state.sceneNodes.get(scene.id); if (!section) continue;
    const rows = state.data.lines.filter(r => r.sceneId === scene.id || String(r.sceneIndex) === String(scene.index));
    const old = section.querySelector('.scene-heading'); if (!old.contains(document.activeElement)) old.replaceWith(sceneHeader(scene, rows));
  }
}
function refreshVisible(update = true) {
  if (!state.data) return;
  if (update) state.filters = { scene: $('#filter-scene').value, speaker: $('#filter-speaker').value, status: $('#filter-status').value, query: $('#search').value };
  state.visible = filterLines(state.data.lines, state.filters, state.data.findings);
  const ids = new Set(state.visible.map(r => r.id));
  for (const [id, node] of state.rows) node.hidden = !ids.has(id) && !rowProtected(id);
  for (const section of state.sceneNodes.values()) section.hidden = ![...section.querySelectorAll('.line-row')].some(row => !row.hidden);
  const empty = $('#lines .no-results'); if (empty) empty.hidden = !!state.visible.length;
  $('#filter-count').textContent = `${state.visible.length} / ${state.data.lines.length} 句`;
  for (const node of $('#stats').querySelectorAll('[data-filter-status]')) node.setAttribute('aria-pressed', String(node.dataset.filterStatus === state.filters.status));
}
function selectRow(id, { seek = true, open = false } = {}) {
  const row = rowById(id); if (!row) return;
  const old = state.rows.get(state.selected); if (old) old.classList.remove('selected');
  state.selected = id; state.rows.get(id)?.classList.add('selected');
  if (seek) { pause(); seekTo(numeric(row.start)); }
  if (open) { $('#sidebar').classList.add('open'); $('#drawer-toggle').setAttribute('aria-expanded', 'true'); }
  if (state.tab === 'line' || open) guarded(() => loadDetail(id));
}
async function saveMark(id, verdict, note) {
  if (state.mutations.has(id)) return;
  const row = rowById(id); if (!row) return;
  const generation = state.generation;
  const draft = note ?? state.drafts.get(id) ?? row.mark?.note ?? '';
  state.mutations.add(id);
  try {
    const result = await api('/api/review/mark', { project: state.projectId, line: id, verdict, note: draft });
    if (generation !== state.generation) return;
    if (state.drafts.get(id) === draft) state.drafts.delete(id);
    applyRow(result.row);
  } catch (error) { if (generation === state.generation) { state.drafts.set(id, draft); const input = state.rows.get(id)?.querySelector('[data-note]'); if (input) input.title = '保存失败，按回车重试：' + error.message; } throw error; }
  finally { if (generation === state.generation) { state.mutations.delete(id); flushRow(id); } }
}
function beginEdit(cell, id, field) {
  if (state.editing || !rowById(id)) return;
  const row = rowById(id), original = row[field] || '';
  state.editing = { id, field, original, saving: false };
  const input = el('textarea', 'inline-edit'); input.value = original; input.setAttribute('aria-label', field === 'text' ? '编辑日文台词' : '编辑中文字幕');
  cell.replaceChildren(input, el('small', 'edit-hint', 'Enter 保存 · Shift+Enter 换行 · Esc 取消')); input.focus(); input.setSelectionRange(input.value.length, input.value.length);
  input.addEventListener('keydown', event => {
    if (event.isComposing || event.keyCode === 229) return;
    if (event.key === 'Escape') { event.preventDefault(); if (!state.editing?.saving) finishEdit(id); }
    if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); guarded(() => commitEdit(id, field, input.value)); }
  });
}
function finishEdit(id) { state.editing = null; document.activeElement?.blur(); replaceRow(rowById(id)); refreshVisible(false); }
async function commitEdit(id, field, value) {
  if (!state.editing || state.editing.saving) return;
  if (value === state.editing.original) { finishEdit(id); return; }
  state.editing.saving = true; const generation = state.generation;
  try { const result = await api('/api/review/patch', { line: id, fields: { [field]: value }, note: `人工编辑${field === 'text' ? '日文台词' : '中文字幕'}` }); if (generation === state.generation) { applyRow(result.row); finishEdit(id); if (state.selected === id) await loadDetail(id); } }
  catch (error) { if (generation === state.generation) finishEdit(id); throw error; }
}

/* 播放器：视频用 currentTime；字幕模式用 performance.now，当前录音校正同一时钟。 */
function anchor(time = state.t) { state.anchorTime = time; state.anchorNow = performance.now(); }
function sourceChoice(t) {
  const { scene } = locateTime(state.data.scenes, state.data.lines, t);
  if (state.source === 'adv' && !state.solo) return { mode: 'audio', key: 'adv:' + (scene?.id || ''), url: '', base: 0, stale: false, adv: true };
  const film = state.data.project.film;
  // 协作改动不替换正在播放的媒体；当前片段播完或主动 seek 后再采用新来源。
  const pinned = state.sourceSnapshot;
  if (state.playing && pinned && pinned.mode !== 'audio' && !state.badMedia.has(pinned.key) && (pinned.mode === 'film' ? t < pinned.end : scene?.id === pinned.sceneId && t < pinned.end)) return { ...pinned, stale: pinned.stale || (pinned.mode === 'film' ? film?.stale : scene?.clip?.stale) };
  const filmURL = mediaURL(film?.url), clipURL = mediaURL(scene?.clip?.url);
  const filmOK = filmURL && !state.badMedia.has('film:' + filmURL) && (!film.seconds || t < numeric(film.seconds));
  const clipOK = clipURL && !state.badMedia.has('clip:' + clipURL) && (!scene.clip.seconds || t - numeric(scene.start) < numeric(scene.clip.seconds));
  const wanted = state.solo ? 'audio' : state.source;
  if ((wanted === 'auto' || wanted === 'film') && filmOK) return { mode: 'film', key: 'film:' + filmURL, url: filmURL, base: 0, stale: film.stale };
  if ((wanted === 'auto' || wanted === 'clip') && clipOK) return { mode: 'clip', key: 'clip:' + clipURL, url: clipURL, base: numeric(scene.start), stale: scene.clip.stale };
  return { mode: 'audio', key: 'audio', url: '', base: 0, stale: false, unavailable: wanted !== 'auto' && wanted !== 'audio' };
}
function startMedia(media) {
  const epoch = state.mediaEpoch;
  const result = media.play();
  if (result?.catch) result.catch(error => {
    if (epoch !== state.mediaEpoch || !state.playing || error.name === 'AbortError') return;
    pause(); showNotice('浏览器未能播放媒体，请点播放重试。' + (error.name === 'NotAllowedError' ? '需要先与页面交互。' : '请检查媒体格式及文件是否可读。'));
  });
}
function useSource(forceSeek = false) {
  if (!state.data) return;
  const choice = sourceChoice(state.t), changed = state.sourceKey !== choice.key;
  if (changed) {
    state.mediaEpoch++; state.video.pause(); state.audio.pause(); state.bgm.pause();
    state.audioKey = ''; state.sourceKey = choice.key; state.mode = choice.mode; state.sourceBase = choice.base;
    anchor(); $('#buffering').hidden = true;
    state.sourceSnapshot = choice.mode === 'audio' ? null : { ...choice, sceneId: locateTime(state.data.scenes, state.data.lines, state.t).scene?.id, end: choice.mode === 'film' ? numeric(state.data.project.film?.seconds, totalTime()) || totalTime() : numeric(locateTime(state.data.scenes, state.data.lines, state.t).scene?.end) };
    state.video.hidden = choice.mode === 'audio'; $('#fallback-stage').hidden = choice.mode !== 'audio';
    if (choice.mode !== 'audio') {
      state.video.src = choice.url; state.video.playbackRate = state.rate; state.video.volume = state.volume;
      state.video.load();
    }
  }
  state.mode = choice.mode;
  const adv = $('#adv-view');
  if (adv) { adv.hidden = !choice.adv; if (!choice.adv && adv.hasAttribute('src')) { adv.removeAttribute('src'); delete adv.dataset.sceneKey; } }
  if (choice.adv) { state.video.hidden = true; $('#fallback-stage').hidden = true; syncAdv(); }
  if (choice.mode !== 'audio' && !state.sourceSnapshot) state.sourceSnapshot = { ...choice, sceneId: locateTime(state.data.scenes, state.data.lines, state.t).scene?.id, end: choice.mode === 'film' ? numeric(state.data.project.film?.seconds, totalTime()) || totalTime() : numeric(locateTime(state.data.scenes, state.data.lines, state.t).scene?.end) };
  $('#source-label').textContent = { film: '成片', clip: '分场预览片', audio: state.solo ? '本句录音试听' : '声音＋字幕' }[state.mode];
  if (choice.adv) $('#source-label').textContent = '游戏 ADV';
  $('#stale-badge').hidden = !choice.stale;
  $('#stale-badge').textContent = state.mode === 'film' ? '成片早于最新修改' : '预览片已过期';
  $('#source-label').title = choice.unavailable ? '当前位置没有所锁定的可用媒体，暂用声音＋字幕。' : state.mode === 'audio' ? '按工程时间播放逐句录音与字幕，句间留白照常计时。' : '当前使用' + (state.mode === 'film' ? '成片' : '分场预览片') + '的时间；切换来源保留播放位置。';
  if (choice.adv) $('#source-label').title = '游戏原样 ADV 画面；需要联网取游戏素材，录音按审片时间轴播放。';
  if (state.mode !== 'audio' && (changed || forceSeek)) {
    state.videoTarget = Math.max(0, state.t - state.sourceBase);
    if (state.video.readyState >= 1) alignVideo();
  }
  if (state.mode === 'audio') syncAudio(forceSeek || changed);
}
function syncAdv() {
  if (state.source !== 'adv' || state.solo || state.dragging || !state.data) return;
  const frame = $('#adv-view'); if (!frame) return;
  const { scene } = locateTime(state.data.scenes, state.data.lines, state.t);
  if (!scene) return;
  const key = [state.projectId, scene.index, state.data.project.updatedAt || ''].join(':');
  if (frame.dataset.sceneKey !== key) {
    frame.dataset.sceneKey = key;
    frame.src = '/adv-preview.html?' + new URLSearchParams({ project: state.projectId, scene: scene.index });
    frame.onload = () => { if (frame.dataset.sceneKey === key) frame.contentWindow?.postMessage({ messageType: 'gwsAdvSeek', time: state.t }, location.origin); };
  }
  frame.contentWindow?.postMessage({ messageType: 'gwsAdvSeek', time: state.t }, location.origin);
}
function alignVideo() {
  if (state.mode === 'audio') return;
  const target = state.videoTarget ?? Math.max(0, state.t - state.sourceBase);
  try { state.video.currentTime = Math.max(0, Math.min(Number.isFinite(state.video.duration) ? state.video.duration : target, target)); } catch { return; }
  state.videoTarget = null;
  if (state.playing) startMedia(state.video);
}
function audioAt(t) {
  const pinned = state.audioSnapshot;
  if (state.playing && pinned && t >= numeric(pinned.start) && t < numeric(pinned.start) + Math.min(numeric(pinned.audioDuration, numeric(pinned.duration)), numeric(pinned.end) - numeric(pinned.start))) return pinned;
  const { line } = locateTime(state.data.scenes, state.data.lines, t);
  if (!line || !line.audio || !mediaURL(line.audio)) return null;
  const duration = Math.min(numeric(line.audioDuration, numeric(line.duration)), numeric(line.end) - numeric(line.start));
  return t < numeric(line.start) + duration ? line : null;
}
function syncAudio(force = false) {
  if (state.mode !== 'audio') return;
  const row = audioAt(state.t), url = mediaURL(row?.audio), key = row ? row.id + ':' + url : '';
  if (!row || state.badMedia.has('audio:' + url)) {
    if (state.audioKey) state.audio.pause(); state.audioKey = ''; state.audioSnapshot = null; state.audioExpected = false; state.audioWasPlaying = false;
  } else {
    const changed = state.audioKey !== key;
    state.audioExpected = true;
    if (changed) { state.audio.pause(); state.audioKey = key; state.audioSnapshot = clone(row); state.audioWasPlaying = false; state.audio.src = url; state.audio.load(); }
    if (changed || force) {
      state.audioTarget = Math.max(0, state.t - numeric(row.start));
      if (state.audio.readyState >= 1) alignAudio();
    }
    state.audio.playbackRate = state.rate; state.audio.volume = state.volume;
  }
  syncBgm(force);
}
function alignAudio() {
  if (state.mode !== 'audio' || !state.audioKey) return;
  const row = audioAt(state.t); if (!row || !state.audioKey.startsWith(row.id + ':')) return;
  const target = Math.max(0, state.t - numeric(row.start));
  try { state.audio.currentTime = Math.min(target, Number.isFinite(state.audio.duration) ? state.audio.duration : target); } catch { return; }
  state.audioTarget = null;
  if (state.playing) startMedia(state.audio);
}
function syncBgm(force = false) {
  const { scene } = locateTime(state.data.scenes, state.data.lines, state.t), url = !state.solo ? mediaURL(scene?.bgm) : '';
  if (!url || state.badMedia.has('bgm:' + url)) { state.bgm.pause(); state.bgmKey = ''; return; }
  const key = scene.id + ':' + url;
  if (state.bgmKey !== key) {
    state.bgm.pause(); state.bgmKey = key; state.bgm.src = url; state.bgmReady = false; state.bgm.load();
  }
  if (state.bgm.readyState >= 1 && (force || !state.bgmReady)) {
    const duration = state.bgm.duration;
    try { state.bgm.currentTime = duration > 0 && Number.isFinite(duration) ? (state.t - numeric(scene.start)) % duration : 0; state.bgmReady = true; } catch { /* 待元数据事件重试 */ }
    if (state.playing) startMedia(state.bgm);
  }
  state.bgm.playbackRate = state.rate; state.bgm.volume = state.volume * .18;
}
function pause(clearSolo = true) {
  if (state.playing && state.data) readClock();
  state.playing = false; state.mediaEpoch++; state.sourceSnapshot = null; state.audioSnapshot = null;
  state.video?.pause(); state.audio?.pause(); state.bgm?.pause();
  if (clearSolo) state.solo = null;
  if (typeof document !== 'undefined') { $('#play').textContent = '▶ 播放'; $('#play').title = '播放（空格）'; $('#buffering').hidden = true; }
  anchor();
}
function readClock() {
  if (!state.playing) return;
  if (state.mode !== 'audio') {
    if (state.videoTarget == null && !state.video.seeking && state.video.readyState >= 2) state.t = state.sourceBase + state.video.currentTime;
  } else {
    const clock = state.anchorTime + (performance.now() - state.anchorNow) / 1000 * state.rate;
    state.t = Math.max(0, clock);
    const row = audioAt(state.t);
    if (row && state.audioKey.startsWith(row.id + ':') && state.audioWasPlaying && !state.audio.paused && !state.audio.ended && state.audio.readyState >= 2 && !state.audio.seeking) {
      const corrected = numeric(row.start) + state.audio.currentTime;
      if (Math.abs(corrected - state.t) > .08) { state.t = corrected; anchor(); }
    }
  }
}
function seekTo(value, { keepPlaying = true } = {}) {
  if (!state.data) return;
  const wasPlaying = state.playing && keepPlaying;
  state.sourceSnapshot = null; state.audioSnapshot = null;
  state.t = Math.max(0, Math.min(totalTime(), numeric(value))); anchor();
  state.playing = wasPlaying; useSource(true); refreshFrame(true);
}
function playbackRows() { return state.filteredOnly ? state.visible : state.data.lines; }
function enforceFilter(previous) {
  if (!state.filteredOnly || state.solo) return true;
  const rows = playbackRows();
  if (!rows.length) { pause(); showNotice('当前筛选没有可播放的台词。', true); return false; }
  const { line } = locateTime(state.data.scenes, state.data.lines, state.t);
  if (line && !rows.some(r => r.id === line.id)) {
    const next = rows.find(r => numeric(r.start) >= state.t);
    if (!next) { pause(); return false; }
    seekTo(next.start); return true;
  }
  // 只跳过被排除的句子，保留相邻入选句之间原有的停顿。
  if (!line && previous) {
    const crossing = state.data.lines.find(r => numeric(r.start) > previous && numeric(r.start) <= state.t && !rows.some(v => v.id === r.id));
    if (crossing) { const next = rows.find(r => numeric(r.start) >= state.t); if (next) seekTo(next.start); else { pause(); return false; } }
  }
  return true;
}
function play() {
  if (!state.data?.lines.length) return;
  if (!enforceFilter()) return;
  if (state.t >= totalTime() - .02) seekTo(playbackRows()[0]?.start || 0);
  for (const media of document.querySelectorAll('.candidate audio')) media.pause();
  state.playing = true; anchor(); useSource(true);
  if (state.mode !== 'audio' && state.video.readyState >= 1) startMedia(state.video);
  else if (state.mode === 'audio') { if (state.audioExpected && state.audio.readyState >= 1) startMedia(state.audio); if (state.bgmKey && state.bgm.readyState >= 1) startMedia(state.bgm); }
  $('#play').textContent = '❚❚ 暂停'; $('#play').title = '暂停（空格）';
}
function togglePlay() { if (state.playing) { pause(); useSource(); } else play(); }
function jumpLine(delta) {
  if (!state.data) return;
  const rows = playbackRows(); if (!rows.length) return;
  const at = rows.findIndex(r => state.t >= numeric(r.start) && state.t < numeric(r.end));
  let index = at >= 0 ? at + delta : delta > 0 ? rows.findIndex(r => numeric(r.start) > state.t) : rows.map(r => numeric(r.start) < state.t).lastIndexOf(true);
  if (index < 0) index = delta > 0 ? rows.length - 1 : 0;
  index = Math.max(0, Math.min(rows.length - 1, index)); state.solo = null;
  const row = rows[index]; selectRow(row.id, { seek: false }); seekTo(row.start);
}
function listenLine(id) {
  const row = rowById(id); if (!row?.audio) { showNotice('本句还没有录音。', true); return; }
  pause(); selectRow(id, { seek: false }); state.solo = id; seekTo(row.start); play();
}
function refreshFrame(force = false) {
  if (!state.data) return;
  syncAdv();
  const { scene, line } = locateTime(state.data.scenes, state.data.lines, state.t);
  if (!state.dragging) paintPlayhead(state.t);
  $('#clock').textContent = `${formatTime(state.dragging?.preview ?? state.t, true)} / ${formatTime(totalTime())}`;
  if (force || state.sceneId !== scene?.id) {
    state.sceneId = scene?.id || null; $('#stage-scene').textContent = scene?.name || '场间留白';
    const url = mediaURL(scene?.background), image = $('#background'); image.hidden = !url;
    if (url && image.getAttribute('src') !== url) image.src = url;
    $('.stage-placeholder').hidden = !!url;
    $('#render-current').disabled = !scene; $('#render-current').title = scene ? '渲染：' + scene.name : '当前位置没有场景';
  }
  if (force || state.currentId !== line?.id) {
    const old = state.rows.get(state.currentId); old?.classList.remove('current');
    state.currentId = line?.id || null; const node = state.rows.get(state.currentId); node?.classList.add('current');
    if (node && state.playing && state.follow && !state.dragging && !state.editing && !$('#lines').contains(document.activeElement)) followRow(node);
    const speaker = state.data.speakers[line?.speaker] || {};
    $('#stage-speaker').textContent = line?.speakerName || speaker.name || line?.speaker || '';
    tintSpeaker($('#fallback-stage'), line?.speaker);
    const avatar = $('#avatar'), url = mediaURL(speaker.avatar); avatar.hidden = !url; if (url && avatar.getAttribute('src') !== url) avatar.src = url;
    $('#unvoiced').hidden = !line || !!line.audio; $('#caption-ja').textContent = line?.text || '';
  }
  let caption = '';
  if (line) {
    const offset = state.t - numeric(line.start), cues = line.cues || [];
    const cue = cues.find(c => offset >= numeric(c.start) && offset < numeric(c.end));
    caption = cue ? cue.text : cues.length ? '' : line.translation || '';
  }
  $('#caption-zh').textContent = caption;
}
function followRow(node, center = false) {
  if (node.hidden) return;
  const container = $('#lines'), box = node.getBoundingClientRect(), viewport = container.getBoundingClientRect();
  const top = viewport.top + container.clientTop, bottom = top + container.clientHeight;
  if (center || box.top < top || box.bottom > bottom) container.scrollTop += box.top - top - (center ? Math.max(0, (container.clientHeight - box.height) / 2) : 0);
}
function tick(now) {
  if (state.playing && state.data) {
    const previous = state.t; readClock();
    const solo = rowById(state.solo), end = solo ? numeric(solo.start) + Math.min(numeric(solo.audioDuration, numeric(solo.duration)), numeric(solo.duration)) : totalTime();
    if (state.t >= end) { pause(); state.t = end; anchor(); useSource(true); }
    else if (enforceFilter(previous)) useSource();
    if (now - state.uiStamp > 45) { refreshFrame(); state.uiStamp = now; }
  }
  state.raf = requestAnimationFrame(tick);
}

/* 全片时间轴：拖动只改变视觉预览，松手才提交一次 seek。 */
function sceneTickLabel(scene) {
  const name = String(scene.name || '').trim();
  if (/^(?:\d+\s*[·・.、:/：-]\s*)?(序|プロローグ|prologue)/i.test(name)) return '序';
  if (/^(?:\d+\s*[·・.、:/：-]\s*)?(尾|終|终|エピローグ|epilogue)/i.test(name)) return '尾';
  const number = name.match(/^(\d+)(?:\s|[·・.、:/：-]|$)/);
  return String(number ? Number(number[1]) : numeric(scene.index) + 1).padStart(2, '0');
}
function renderTimeline() {
  if (!state.data) return;
  const fragments = document.createDocumentFragment(), ticks = document.createDocumentFragment();
  for (const segment of timelineSegments(state.data.scenes, state.data.lines, totalTime())) {
    const group = el('div', 'timeline-scene' + (segment.scene.clip ? ' has-clip' : '')); group.style.left = segment.left + '%'; group.style.width = segment.width + '%';
    tintScene(group, segment.scene);
    for (const part of segment.lines) {
      const row = part.row, node = el('div', 'timeline-line' + (!row.audio ? ' missing' : '') + (row.audit?.passed === false ? ' failed' : ''));
      const guardMissing = hasOutfitMissingAction(row, state.data?.findings);
      const guardStale = hasCuesInvalidated(row, state.data?.findings);
      if (guardMissing) {
        node.classList.add('guard-missing');
        if (row.audit?.passed !== false) node.style.borderTop = '2px solid var(--failed)';
      } else if (guardStale) {
        node.classList.add('guard-stale');
        if (row.audit?.passed !== false) node.style.borderTop = '2px dashed var(--warning)';
      }
      tintSpeaker(node, row.speaker);
      node.title = `${row.speakerName || row.speaker || '旁白'} · ${!row.audio ? '未配音' : '已配音'}${row.audit?.passed === false ? ' · 自检未过' : ''}${guardMissing ? ' · 衣装缺动作' : ''}${guardStale ? ' · 演出已作废' : ''}${row.mark?.verdict ? ' · ' + verdictNames[row.mark.verdict] : ''}`;
      node.style.left = part.left + '%'; node.style.width = part.width + '%'; node.dataset.verdict = row.mark?.verdict || ''; group.append(node);
    }
    fragments.append(group);
    const title = `${segment.scene.name || '未命名场景'} · ${formatTime(segment.scene.start)}，跳到本场`;
    const mark = button(sceneTickLabel(segment.scene), title); mark.setAttribute('aria-label', title); mark.className = 'scene-tick'; mark.style.left = segment.left + '%'; mark.style.width = segment.width + '%'; mark.dataset.start = segment.scene.start; mark.dataset.scene = segment.scene.id; ticks.append(mark);
    tintScene(mark, segment.scene); mark.classList.toggle('has-clip', !!segment.scene.clip);
  }
  $('#segments').replaceChildren(fragments); $('#scene-ticks').replaceChildren(ticks); $('#timeline').setAttribute('aria-valuemax', String(totalTime())); paintPlayhead(state.dragging?.preview ?? state.t);
}
function paintPlayhead(t) {
  $('#playhead').style.left = `${totalTime() ? Math.min(100, t / totalTime() * 100) : 0}%`;
  $('#playhead').setAttribute('aria-label', formatTime(t, true));
  $('#playhead').style.setProperty('--bubble-offset', `${totalTime() ? -10 - Math.min(1, t / totalTime()) * 80 : -10}%`);
  $('#timeline').setAttribute('aria-valuenow', numeric(t).toFixed(2)); $('#timeline').setAttribute('aria-valuetext', formatTime(t));
  const scene = state.data && locateTime(state.data.scenes, state.data.lines, t).scene;
  for (const mark of $('#scene-ticks').querySelectorAll('.scene-tick')) {
    const current = mark.dataset.scene === scene?.id; mark.classList.toggle('current', current);
    if (current) mark.setAttribute('aria-current', 'step'); else mark.removeAttribute('aria-current');
  }
}
function pointerTime(event) { const rect = $('#timeline').getBoundingClientRect(); return Math.max(0, Math.min(1, (event.clientX - rect.left) / Math.max(1, rect.width))) * totalTime(); }
function timelineTip(event, t) {
  if (!state.data) return;
  const { scene, line } = locateTime(state.data.scenes, state.data.lines, t), tip = $('#timeline-tip');
  const heading = el('div', 'tip-heading'); heading.append(el('strong', '', scene?.name || '场间留白'), el('time', '', formatTime(t, true)));
  const person = el('div', 'tip-person');
  if (line) person.append(speakerAvatar(line.speaker, line.speakerName || line.speaker), el('strong', '', line.speakerName || state.data.speakers[line.speaker]?.name || line.speaker || '旁白'));
  tip.replaceChildren(heading, person, el('p', 'tip-copy', [...String(line?.translation || line?.text || '')].slice(0, 20).join('')));
  const rect = $('#timeline').getBoundingClientRect(); tip.style.left = Math.max(0, Math.min(rect.width - Math.min(360, rect.width), event.clientX - rect.left - 120)) + 'px'; tip.hidden = false;
}
function bindTimeline() {
  const track = $('#timeline');
  track.addEventListener('pointerdown', event => { if (!state.data || event.button !== 0) return; event.preventDefault(); track.focus(); const t = pointerTime(event); state.dragging = { preview: t, id: event.pointerId }; track.setPointerCapture(event.pointerId); paintPlayhead(t); timelineTip(event, t); });
  track.addEventListener('pointermove', event => { const t = pointerTime(event); if (state.dragging) { state.dragging.preview = t; paintPlayhead(t); $('#clock').textContent = `${formatTime(t, true)} / ${formatTime(totalTime())}`; } timelineTip(event, t); });
  const finish = (event, commit) => { if (!state.dragging || state.dragging.id !== event.pointerId) return; const t = state.dragging.preview; state.dragging = null; if (track.hasPointerCapture(event.pointerId)) track.releasePointerCapture(event.pointerId); $('#timeline-tip').hidden = true; if (commit) { state.solo = null; seekTo(t); } else paintPlayhead(state.t); };
  track.addEventListener('pointerup', event => finish(event, true)); track.addEventListener('pointercancel', event => finish(event, false)); track.addEventListener('lostpointercapture', event => finish(event, false)); track.addEventListener('pointerleave', () => { if (!state.dragging) $('#timeline-tip').hidden = true; });
  track.addEventListener('keydown', event => { if (['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) { event.preventDefault(); event.stopPropagation(); state.solo = null; seekTo(event.key === 'Home' ? 0 : event.key === 'End' ? totalTime() : state.t + (event.key === 'ArrowRight' ? 5 : -5)); } });
  $('#scene-ticks').addEventListener('click', event => { const node = event.target.closest('[data-start]'); if (node) { state.solo = null; seekTo(node.dataset.start); } });
}

/* 侧栏：详情、候选、问题及动态。表单草稿独立于轮询数据。 */
function detailItem(list, name, value) { list.append(el('dt', '', name), el('dd', '', pretty(value))); }
async function loadDetail(id) {
  const token = ++state.detailToken, generation = state.generation;
  if (state.detail?.row?.id !== id) $('#pane-line').replaceChildren(el('p', 'empty', '正在读取本句详情…'));
  const detail = await api(`/api/review/line?project=${encodeURIComponent(state.projectId)}&line=${encodeURIComponent(id)}`);
  if (token !== state.detailToken || generation !== state.generation || state.selected !== id) return;
  if (!detail?.row) throw new Error('本句详情缺少 row 数据。');
  state.detail = detail; state.detailDirty = state.detailDrafts.has(id); renderDetail(detail);
}
function renderDetail(detail) {
  const row = detail.row, fragment = document.createDocumentFragment();
  fragment.append(el('h2', 'detail-title', `第 ${row.n} 句 · ${row.speakerName || row.speaker}`), el('p', 'hint', row.id));
  const actions = el('div', 'detail-actions');
  const redo = button('再录 2 条', '使用免费 Fish 模型生成两个候选录音'); redo.disabled = row.state === 'locked'; redo.onclick = () => guarded(() => redoLine(row.id));
  const link = el('a', '', '在制作台打开 ↗'); link.href = `/?project=${encodeURIComponent(state.projectId)}&line=${encodeURIComponent(row.id)}`; link.title = '在制作台定位到本句';
  actions.append(redo, link); fragment.append(actions);
  const canon = el('details', 'canon-lines'), canonBody = el('div', 'canon-results');
  canon.append(el('summary', '', '原作里的说法'), canonBody); fragment.append(canon);
  canon.addEventListener('toggle', async () => {
    if (!canon.open || canon.dataset.loaded) return;
    canon.dataset.loaded = '1'; canonBody.textContent = '正在查找已缓存的日中台词…';
    try {
      const query = new URLSearchParams({ character: row.speaker, q: row.text || row.translation || '' });
      const result = await api('/api/review/canon?' + query);
      canonBody.replaceChildren();
      if (!result.items?.length) canonBody.append(el('p', 'hint', result.message || '没有相近的台词。'));
      for (const item of result.items || []) {
        const block = el('blockquote');
        const ja = el('p', '', item.ja); ja.lang = 'ja';
        block.append(ja, el('p', '', item.zh), el('small', 'hint', `${item.story} · ${item.id} · 译者：${item.translator || '未署名'}`)); canonBody.append(block);
      }
    } catch (error) { canonBody.textContent = error.message; delete canon.dataset.loaded; }
  });
  const info = el('dl', 'detail-info');
  detailItem(info, '送给 Fish 的请求', detail.request);
  detailItem(info, '语音识别转写', detail.transcript ?? row.audit?.transcript);
  detailItem(info, '停顿列表（秒）', row.audit?.pauses);
  detailItem(info, '相似度 / 录次', `${row.audit?.similarity == null ? '暂无' : numeric(row.audit.similarity).toFixed(3)} / ${row.audit?.take ?? '暂无'}`);
  detailItem(info, '导演说明', detail.direction); fragment.append(info, el('h3', '', '演出与停顿'));
  const form = el('form'), fields = el('div', 'detail-fields');
  const definitions = [ ['preGap', '句前留白（秒）', 'number'], ['postGap', '句后停顿（秒）', 'number'], ['voiceStyle', '语气', 'text'], ['emotion', '情绪', 'text'], ['motion', '动作', 'text'], ['face', '表情', 'text'], ['eyeDirection', '视线', 'text'], ['actingNotes', '演出备注', 'textarea'] ];
  const drafts = state.detailDrafts.get(row.id) || {};
  for (const [field, name, type] of definitions) {
    const label = el('label', field === 'actingNotes' ? 'wide' : '', name), input = el(type === 'textarea' ? 'textarea' : 'input');
    if (type !== 'textarea') input.type = type;
    if (type === 'number') { input.min = '0'; input.step = '.05'; }
    input.name = field; input.value = drafts[field] ?? row[field] ?? (type === 'number' ? 0 : ''); input.title = name;
    input.addEventListener('input', () => {
      const values = state.detailDrafts.get(row.id) || {};
      values[field] = input.value; state.detailDrafts.set(row.id, values); state.detailDirty = true; status.textContent = '有未保存的改动；保存后可从改动记录回退。';
    }); label.append(input); fields.append(label);
  }
  const status = el('p', 'hint', state.detailDirty ? '有未保存的改动；保存后可从改动记录回退。' : '编辑后点击保存；不会生成新的录音。');
  const save = button('保存本句改动', '保存演出字段与停顿'); save.type = 'submit';
  const reset = button('放弃本句草稿', '恢复为服务端已有值'); reset.onclick = () => { state.detailDrafts.delete(row.id); state.detailDirty = false; renderDetail(state.detail); };
  const footer = el('div', 'detail-actions'); footer.append(save, reset); form.append(fields, status, footer);
  form.addEventListener('submit', event => { event.preventDefault(); guarded(async () => {
    const changes = {}, draft = state.detailDrafts.get(row.id) || {};
    for (const [field, , type] of definitions) if (field in draft) {
      const value = type === 'number' ? Number(draft[field]) : draft[field];
      if (type === 'number' && (!Number.isFinite(value) || value < 0)) throw new Error('停顿必须是大于或等于零的秒数。');
      if (String(value) !== String(row[field] ?? (type === 'number' ? 0 : ''))) changes[field] = value;
    }
    if (!Object.keys(changes).length) { status.textContent = '没有需要保存的改动。'; return; }
    const generation = state.generation, snapshot = JSON.stringify(draft); save.disabled = true;
    try {
      const result = await api('/api/review/patch', { line: row.id, fields: changes, note: '人工调整演出或停顿' });
      if (generation !== state.generation) return;
      if (JSON.stringify(state.detailDrafts.get(row.id)) === snapshot) state.detailDrafts.delete(row.id);
      state.detailDirty = state.detailDrafts.has(state.selected); applyRow(result.row);
      if ('preGap' in changes || 'postGap' in changes) await refreshData();
      if (state.selected === row.id) await loadDetail(row.id);
    } finally { save.disabled = false; }
  }); });
  fragment.append(form, el('h3', '', `候选录音（${detail.candidates?.length || 0} 条）`));
  if (!detail.candidates?.length) fragment.append(el('p', 'hint', '暂无候选，可点击「再录 2 条」。'));
  for (const candidate of detail.candidates || []) {
    const card = el('div', 'candidate' + (candidate.chosen ? ' chosen' : ''));
    card.append(el('strong', '', `第 ${candidate.take ?? '?'} 次${candidate.chosen ? ' · 已采用' : ''}`), el('div', 'mark-by', `${candidate.variant || ''} · ${candidate.speed ?? '—'} 倍速 · ${stamp(candidate.at)}`), auditBadges(candidate.audit));
    const audio = el('audio'); audio.controls = true; audio.preload = 'none'; audio.src = mediaURL(candidate.audio); audio.setAttribute('aria-label', `第${candidate.take}次候选录音`);
    audio.addEventListener('play', () => { pause(); for (const other of document.querySelectorAll('.candidate audio')) if (other !== audio) other.pause(); });
    audio.addEventListener('error', () => showNotice('候选录音无法读取，请确认音频文件存在且格式可播放。'));
    const use = button(candidate.chosen ? '已采用' : '采用', '采用本条候选并重组这一句'); use.disabled = !!candidate.chosen;
    use.onclick = () => guarded(() => submitJob('/api/review/choose', { line: row.id, file: candidate.file }, `采用第 ${row.n} 句候选`, { line: row.id }));
    card.append(audio, el('small', 'hint', `相似度：${candidate.audit?.similarity ?? '暂无'} · ${candidate.file || ''}`), use); fragment.append(card);
  }
  fragment.append(el('h3', '', '本句改动历史'));
  if (!detail.history?.length) fragment.append(el('p', 'hint', '暂无改动记录。'));
  for (const item of [...(detail.history || [])].reverse()) fragment.append(logEntry(item, false));
  $('#pane-line').replaceChildren(fragment);
}
function renderFindings() {
  const items = state.data?.findings || []; $('#finding-count').textContent = items.length;
  const fragment = document.createDocumentFragment();
  for (const [severity, name] of [['error', '严重问题'], ['warn', '需要留意'], ['info', '提示']]) {
    const group = items.filter(item => (['error', 'warn', 'info'].includes(item.severity) ? item.severity : 'info') === severity);
    if (!group.length) continue;
    fragment.append(el('h3', '', `${name}（${group.length}）`));
    for (const item of group) {
      const card = el('div', 'finding ' + severity); card.append(el('div', 'finding-title', `${item.by || 'check'} · ${findingCodeLabel(item.code)} · ${stamp(item.at)}`), el('p', '', item.message || '未提供问题说明'));
      const actions = el('div', 'finding-actions'), jump = button('定位', '跳到对应句子或场景');
      jump.onclick = () => { if (item.line && rowById(item.line)) { selectRow(item.line, { seek: true }); const node = state.rows.get(item.line); if (node) followRow(node, true); } else { const scene = state.data.scenes.find(s => String(s.index) === String(item.scene) || s.id === item.scene); if (scene) seekTo(scene.start); else showNotice('这条问题没有可定位的句子或场景。', true); } };
      const remove = button('删除', '删除这条检查问题'); remove.onclick = () => guarded(async () => { const generation = state.generation; remove.disabled = true; try { const result = await api('/api/review/finding', { remove: item.id }); if (generation !== state.generation) return; state.data.findings = result.findings || []; renderFindings(); if (item.line) { const row = rowById(item.line); if (row) replaceRow(row); } renderTimeline(); refreshVisible(false); } finally { remove.disabled = false; } });
      actions.append(jump, remove); card.append(actions); fragment.append(card);
    }
  }
  if (!items.length) fragment.append(el('p', 'empty', '目前没有检查问题。')); $('#pane-findings').replaceChildren(fragment);
}
function logEntry(item, link = true) {
  const node = el('div', 'log-entry'); node.append(el('div', 'log-meta', `${item.by || '未知'} · ${stamp(item.at)} · #${item.seq ?? '—'}`), el('p', '', (actionNames[item.action] || item.action || '更新工程') + (item.note ? ' · ' + item.note : '')));
  if (item.line) {
    const row = rowById(item.line), label = row ? `第 ${row.n} 句 · ${row.speakerName || row.speaker}` : item.line;
    if (link && row) { const jump = button(label, '跳到这条动态对应的句子'); jump.onclick = () => selectRow(item.line, { seek: true, open: true }); node.append(jump); }
    else node.append(el('small', 'mark-by', label));
  }
  return node;
}
function renderLogs() {
  const pane = $('#pane-log'), logs = [...state.logs].sort((a, b) => numeric(b.seq) - numeric(a.seq));
  pane.replaceChildren(...(logs.length ? logs.map(item => logEntry(item)) : [el('p', 'empty', '暂无新动态；每五秒同步，切到后台时暂停轮询。')]));
}
function setTab(tab) {
  state.tab = tab;
  for (const name of ['line', 'findings', 'log']) { $('#tab-' + name).setAttribute('aria-selected', String(tab === name)); $('#tab-' + name).tabIndex = tab === name ? 0 : -1; $('#pane-' + name).hidden = tab !== name; }
  if (tab === 'line' && state.selected) guarded(() => loadDetail(state.selected));
}

/* 后台任务：每秒轮询，完成后只刷新相关数据。 */
async function submitJob(path, data, title, related = {}) {
  const project = state.projectId, generation = state.generation;
  const result = await api(path, { project, ...data });
  if (!result?.jobId) throw new Error('制作台没有返回任务编号，请检查后端任务接口。');
  const existing = state.jobs.get(result.jobId); if (existing) return;
  const task = { id: result.jobId, title, project, generation, related, status: 'running', progress: 0, log: '任务已提交', error: '', node: null, timer: null };
  state.jobs.set(task.id, task); renderJob(task); pollJob(task);
}
function renderJob(task) {
  const card = task.node || el('div', 'job'); card.className = 'job' + (task.status === 'failed' ? ' failed' : '');
  const heading = el('div', 'job-heading'); heading.append(el('strong', '', task.title));
  if (task.status !== 'running') { const close = button('关闭', '收起这个任务'); close.onclick = () => { clearTimeout(task.timer); card.remove(); state.jobs.delete(task.id); }; heading.append(close); }
  const progress = el('progress'); progress.max = 100; progress.value = task.progress; progress.setAttribute('aria-label', task.title + '进度');
  card.replaceChildren(heading, progress, el('span', '', task.status === 'completed' ? '已完成' : task.status === 'failed' ? '失败' : `${Math.round(task.progress)}%`), el('p', 'job-log', task.log));
  if (task.error) card.append(el('pre', 'job-error', task.error));
  if (!task.node) { task.node = card; $('#jobs').append(card); }
}
async function pollJob(task) {
  try {
    const result = await api('/api/job?id=' + encodeURIComponent(task.id));
    task.status = result.status || 'running';
    const progress = numeric(result.progress); task.progress = task.status === 'completed' ? 100 : Math.max(0, Math.min(100, progress <= 1 ? progress * 100 : progress));
    task.log = String((result.log || []).slice(-1)[0] || (task.status === 'completed' ? '任务完成' : task.status === 'failed' ? '任务失败' : '正在处理…'));
    task.error = result.error == null || result.error === '' ? '' : pretty(result.error); renderJob(task);
    // 失败卡不安排清理或轮询；完整错误保留到用户主动关闭。
    if (task.status === 'failed') { showNotice(task.title + '失败；完整错误保留在右下角任务卡中。'); return; }
    if (task.status === 'completed') {
      if (task.project === state.projectId && task.generation === state.generation) {
        await refreshData({ detail: false });
        if (task.related.line && state.selected === task.related.line) await loadDetail(task.related.line);
      }
      if (state.mock && task.related.scene != null) showNotice('演示模式，未保存；渲染任务已模拟完成，未生成预览片。', true);
      return;
    }
  } catch (error) { task.log = '任务状态暂不可读：' + error.message + '；继续重试。'; renderJob(task); }
  task.timer = setTimeout(() => pollJob(task), 1000);
}
function redoLine(id) { const row = rowById(id); if (!row) return; if (row.state === 'locked') { showNotice('本句为固定预录音，无法重录。', true); return; } return submitJob('/api/review/redo', { lines: [id], takes: 2 }, `重录第 ${row.n} 句（2 条候选）`, { line: id }); }
function renderScene(index) { const scene = state.data.scenes.find(s => String(s.index) === String(index)); if (scene) return submitJob('/api/review/render', { scenes: [scene.index] }, `渲染：${scene.name}`, { scene: scene.index }); }

/* 导出、改动记录、确认与快捷键对话框。 */
function openModal(title, content) {
  if ($('#modal').hidden) state.modalFocus = document.activeElement;
  $('#modal-title').textContent = title; $('#modal-body').replaceChildren(content); $('#modal').hidden = false; document.body.style.overflow = 'hidden'; $('#modal-close').focus();
}
function closeModal() { $('#modal').hidden = true; document.body.style.overflow = ''; if (state.modalFocus?.isConnected) state.modalFocus.focus(); }
function confirmModal(title, message, action) {
  const wrap = el('div'); wrap.append(el('p', 'detail-info', message));
  const actions = el('div', 'detail-actions'), cancel = button('取消', '取消这次回退'), confirm = button('确认回退', '回退到所选改动之前'); confirm.classList.add('primary');
  cancel.onclick = closeModal; confirm.onclick = () => guarded(async () => { confirm.disabled = true; try { await action(); closeModal(); } finally { confirm.disabled = false; } });
  actions.append(cancel, confirm); wrap.append(actions); openModal(title, wrap);
}
function showExport() {
  const form = el('form'), options = el('div', 'export-options');
  const kinds = [['table', '台词表'], ['review', '听审报告'], ['srt', '中日字幕'], ['script', '双语台本'], ['chapters', '章节列表'], ['audio', '逐句音频'], ['zip', '打包压缩文件']];
  for (const [kind, name] of kinds) { const label = el('label'), check = el('input'); check.type = 'checkbox'; check.name = 'kind'; check.value = kind; check.checked = !['audio', 'zip'].includes(kind); label.append(check, document.createTextNode(name)); if (['audio', 'zip'].includes(kind)) label.append(el('small', '', '体积大，按需选择')); options.append(label); }
  const submit = button('开始导出', '导出选中的资料'); submit.type = 'submit'; submit.classList.add('primary'); const results = el('div', 'export-files'); form.append(options, submit, results);
  form.addEventListener('submit', event => { event.preventDefault(); guarded(async () => {
    const selected = [...form.querySelectorAll('input:checked')].map(input => input.value); if (!selected.length) throw new Error('请至少选择一种导出资料。');
    const project = state.projectId; submit.disabled = true; results.replaceChildren(el('p', 'hint', '正在导出，请稍候…'));
    try {
      const result = await api('/api/review/export', { project, kinds: selected }); results.replaceChildren(el('p', '', '导出目录：'), el('p', 'export-folder', result.folder || '接口未返回目录路径'));
      for (const file of result.files || []) {
        const url = safeURL(file.url) || `/api/review/file?project=${encodeURIComponent(project)}&name=${encodeURIComponent(file.name)}`;
        const link = el('a', '', `${file.name} · ${formatBytes(file.bytes)} · 下载`); link.href = url; link.download = file.name; link.title = '下载：' + file.name; results.append(link);
      }
      if (!result.files?.length) results.append(el('p', 'hint', '接口没有返回可下载文件。'));
    } finally { submit.disabled = false; }
  }); }); openModal('导出审片资料', form);
}
function formatBytes(value) { const bytes = numeric(value); return bytes >= 1048576 ? (bytes / 1048576).toFixed(1) + ' MB' : bytes >= 1024 ? (bytes / 1024).toFixed(1) + ' KB' : bytes + ' 字节'; }
async function showRevisions() {
  const project = state.projectId, generation = state.generation;
  openModal('改动记录', el('p', 'hint', '正在读取改动记录…'));
  const revisions = await api(`/api/review/revisions?project=${encodeURIComponent(project)}`);
  if (generation !== state.generation || $('#modal').hidden) return;
  const wrap = el('div'); if (!revisions?.length) wrap.append(el('p', 'empty', '暂无可回退的工程改动。'));
  for (const revision of revisions || []) {
    const card = el('div', 'revision-entry'); card.append(el('div', 'log-meta', `${stamp(revision.at)} · ${revision.by || '未知'}`), el('p', '', revision.summary || '工程改动'));
    if (revision.changes) { const details = el('details'); details.append(el('summary', '', '查看改动字段'), el('pre', 'detail-info', pretty(revision.changes))); card.append(details); }
    const rollback = button('回退到这一步之前', '确认后恢复这次修改之前的工程');
    rollback.onclick = () => confirmModal('确认回退工程', `将工程恢复到「${revision.summary || revision.id}」这一步之前。之后的工程改动将被回退。`, async () => {
      await api('/api/review/rollback', { project, revision: revision.id }); await loadProject(project);
    }); card.append(rollback); wrap.append(card);
  }
  $('#modal-body').replaceChildren(wrap);
}
function showShortcuts() {
  const list = el('dl', 'shortcut-list');
  for (const [keys, action] of [['空格', '播放 / 暂停'], ['J / K', '下一句 / 上一句'], ['← / →', '后退 / 前进 5 秒'], ['F', '放大 / 收起画面（隐藏时恢复画面）'], ['1 / 2 / 3 / 4', '通过 / 重录 / 改词 / 待定'], ['0', '清除标记（保留备注）'], ['E', '编辑选中句的中文字幕'], ['R', '再录选中句的 2 条候选'], ['/', '聚焦搜索'], ['?', '显示快捷键表'], ['Esc', '取消编辑或关闭对话框']]) list.append(el('dt', '', keys), el('dd', '', action)); openModal('快捷键（输入时不触发）', list);
}

/* 事件绑定与启动。DOM 代码只有在 document 存在时执行。 */
function bindMedia() {
  state.video = $('#video'); state.audio = new Audio(); state.bgm = new Audio(); state.bgm.loop = true;
  state.video.addEventListener('loadedmetadata', alignVideo);
  state.video.addEventListener('waiting', () => { if (state.playing && state.mode !== 'audio') $('#buffering').hidden = false; });
  state.video.addEventListener('playing', () => { $('#buffering').hidden = true; });
  state.video.addEventListener('seeked', () => { if (state.playing && state.mode !== 'audio' && state.video.paused) startMedia(state.video); });
  state.video.addEventListener('error', () => {
    if (state.mode === 'audio') return;
    state.badMedia.add(state.sourceKey); showNotice('视频无法读取，已切换到当前位置可用的预览来源。'); useSource(true);
  });
  state.video.addEventListener('ended', () => {
    if (!state.playing || state.mode === 'audio') return;
    state.t = Math.min(totalTime(), state.sourceBase + numeric(state.video.duration, state.video.currentTime)); anchor();
    if (state.t >= totalTime() - .05) { pause(); state.t = totalTime(); refreshFrame(true); }
    else { state.badMedia.add(state.sourceKey); useSource(true); }
  });
  state.audio.addEventListener('loadedmetadata', alignAudio);
  state.audio.addEventListener('playing', () => { state.audioWasPlaying = true; $('#buffering').hidden = true; });
  state.audio.addEventListener('waiting', () => { if (state.playing && state.mode === 'audio') $('#buffering').hidden = false; });
  state.audio.addEventListener('ended', () => { state.audioWasPlaying = false; $('#buffering').hidden = true; anchor(); if (state.solo) { const row = state.audioSnapshot || rowById(state.solo), t = numeric(row?.start) + state.audio.currentTime; pause(); state.t = Math.min(totalTime(), t); anchor(); useSource(true); refreshFrame(true); } });
  state.audio.addEventListener('error', () => {
    if (!state.audioKey) return; state.badMedia.add('audio:' + state.audio.src); state.audioExpected = false; state.audioWasPlaying = false; $('#buffering').hidden = true; anchor();
    showNotice('本句录音无法读取，已按台词时长继续显示字幕。');
  });
  state.bgm.addEventListener('loadedmetadata', () => { if (state.mode === 'audio') syncBgm(true); });
  state.bgm.addEventListener('error', () => { if (!state.bgmKey) return; state.badMedia.add('bgm:' + state.bgm.src); state.bgm.pause(); showNotice('背景音乐无法读取，逐句录音仍可继续播放。'); });
  for (const id of ['background', 'avatar']) $('#' + id).addEventListener('error', event => { event.target.hidden = true; if (id === 'background') $('.stage-placeholder').hidden = false; });
}
async function copyLineId(id, control) {
  try {
    try { await navigator.clipboard.writeText(id); }
    catch {
      const input = el('textarea', 'clipboard-copy'); input.value = id; input.readOnly = true; input.setAttribute('aria-label', '待复制的台词 id');
      const active = document.activeElement; document.body.append(input);
      try { input.select(); if (!document.execCommand('copy')) throw new Error('浏览器没有允许访问剪贴板'); }
      finally { input.remove(); active?.focus({ preventScroll: true }); }
    }
    control.textContent = '已复制';
    setTimeout(() => { if (control.isConnected) control.textContent = id; }, 1200);
  } catch { showNotice(`无法复制台词 id，请手动复制：${id}`); }
}
function bindTable() {
  const root = $('#lines');
  root.addEventListener('click', event => {
    const control = event.target.closest('[data-action]');
    if (control) {
      const rowNode = control.closest('[data-id]'), id = rowNode?.dataset.id;
      if (control.dataset.action === 'render') guarded(() => renderScene(control.dataset.sceneIndex));
      if (control.dataset.action === 'listen') listenLine(id);
      if (control.dataset.action === 'copy-id') guarded(() => copyLineId(id, control));
      if (control.dataset.action === 'mark') { const row = rowById(id); if (row) { selectRow(id, { seek: false }); guarded(() => saveMark(id, row.mark?.verdict === control.dataset.verdict ? null : control.dataset.verdict)); } }
      return;
    }
    if (event.target.closest('input,textarea,select,a,button')) return;
    const row = event.target.closest('[data-id]'); if (row) selectRow(row.dataset.id, { seek: true });
  });
  root.addEventListener('dblclick', event => { const cell = event.target.closest('[data-edit]'), row = cell?.closest('[data-id]'); if (cell && row && !event.target.closest('textarea')) beginEdit(cell, row.dataset.id, cell.dataset.edit); });
  root.addEventListener('input', event => { if (event.target.matches('[data-note]')) state.drafts.set(event.target.dataset.note, event.target.value); });
  root.addEventListener('focusout', event => {
    const input = event.target, id = input.dataset.note;
    if (id && state.drafts.has(id)) {
      const mark = event.relatedTarget?.closest('[data-action=mark]'); if (mark?.closest('[data-id]')?.dataset.id === id) return;
      const row = rowById(id); if (row && input.value !== (row.mark?.note || '')) guarded(() => saveMark(id, row.mark?.verdict ?? null, input.value)); else state.drafts.delete(id);
    }
    const row = input.closest('[data-id]'); if (row) flushRow(row.dataset.id);
  });
  root.addEventListener('keydown', event => {
    if (event.isComposing || event.keyCode === 229) return;
    if (event.target.matches('[data-note]') && event.key === 'Enter') {
      event.preventDefault(); const id = event.target.dataset.note, row = rowById(id); if (row) guarded(() => saveMark(id, row.mark?.verdict ?? null, event.target.value)); event.target.blur();
    } else if (event.target.matches('.line-row') && event.key === 'Enter') { event.preventDefault(); selectRow(event.target.dataset.id, { seek: true, open: true }); }
  });
}
function bindKeyboard() {
  document.addEventListener('keydown', event => {
    if (event.isComposing || event.keyCode === 229 || event.ctrlKey || event.metaKey || event.altKey) return;
    if (!$('#modal').hidden) {
      if (event.key === 'Escape') { event.preventDefault(); closeModal(); }
      if (event.key === 'Tab') {
        const controls = [...$('#modal').querySelectorAll('button:not(:disabled),a[href],input:not(:disabled),select,textarea,[tabindex="0"]')].filter(n => !n.hidden);
        const first = controls[0], last = controls[controls.length - 1];
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
      }
      return;
    }
    if (event.target.closest('input,textarea,select,[contenteditable="true"],audio,video')) return;
    if (event.key === '?' || event.key === '/') { event.preventDefault(); if (event.key === '?') showShortcuts(); else $('#search').focus(); return; }
    if (event.key.toLowerCase() === 'f' && !event.repeat) { event.preventDefault(); togglePictureSize(); return; }
    if (!state.data) return;
    const key = event.key.toLowerCase();
    if (event.key === ' ' && !event.target.closest('button,a')) { event.preventDefault(); togglePlay(); }
    else if (key === 'j' || key === 'k') { event.preventDefault(); jumpLine(key === 'j' ? 1 : -1); }
    else if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') { event.preventDefault(); state.solo = null; seekTo(state.t + (event.key === 'ArrowRight' ? 5 : -5)); }
    else if (/^[0-4]$/.test(key) && state.selected) { event.preventDefault(); guarded(() => saveMark(state.selected, [null, 'ok', 'redo', 'rewrite', 'hold'][Number(key)])); }
    else if (key === 'e' && state.selected) {
      event.preventDefault(); const node = state.rows.get(state.selected); if (node && !node.hidden) beginEdit(node.querySelector('[data-edit=translation]'), state.selected, 'translation'); else showNotice('选中的句子被筛选隐藏，请先调整筛选。', true);
    } else if (key === 'r' && state.selected && !event.repeat) { event.preventDefault(); guarded(() => redoLine(state.selected)); }
  });
}
function bindUI() {
  $('#dismiss-notice').onclick = () => { $('#notice').hidden = true; };
  $('#project').onchange = event => guarded(() => loadProject(event.target.value));
  $('#picture-size').onclick = togglePictureSize;
  $('#picture-hide').onclick = () => setPictureMode(state.pictureMode === 'hidden' ? state.pictureSize : 'hidden');
  $('#stats').onclick = event => {
    const node = event.target.closest('[data-filter-status]'); if (!node || !state.data) return;
    $('#filter-status').value = node.dataset.filterStatus; refreshVisible(); $('#lines').scrollTop = 0;
  };
  $('#play').onclick = togglePlay; $('#previous').onclick = () => jumpLine(-1); $('#next').onclick = () => jumpLine(1);
  $('#rate').onchange = event => { if (state.playing) readClock(); state.rate = Number(event.target.value); anchor(); for (const media of [state.video, state.audio, state.bgm]) media.playbackRate = state.rate; };
  $('#volume').oninput = event => { state.volume = Number(event.target.value); state.video.volume = state.volume; state.audio.volume = state.volume; state.bgm.volume = state.volume * .18; };
  $('#source').onchange = event => { if (state.playing) readClock(); state.source = event.target.value; state.sourceSnapshot = null; state.audioSnapshot = null; state.solo = null; anchor(); useSource(true); refreshFrame(true); };
  $('#follow').onchange = event => { state.follow = event.target.checked; };
  $('#filtered-only').onchange = event => { state.filteredOnly = event.target.checked; if (state.playing) enforceFilter(); };
  for (const id of ['filter-scene', 'filter-speaker', 'filter-status']) $('#' + id).onchange = () => refreshVisible();
  $('#search').oninput = () => refreshVisible();
  $('#render-current').onclick = () => { if (!state.data) return; const scene = locateTime(state.data.scenes, state.data.lines, state.t).scene; if (scene) guarded(() => renderScene(scene.index)); };
  $('#check').onclick = () => guarded(async () => {
    if (!state.data || state.checking) return; state.checking = true; const generation = state.generation; $('#check').disabled = true; $('#check').textContent = '检查中…';
    try { const result = await api('/api/review/check', {}); if (generation !== state.generation) return; state.data.findings = result.findings || []; state.data.stats = result.stats || state.data.stats; renderFindings(); renderStats(); for (const row of state.data.lines) replaceRow(row); renderTimeline(); refreshVisible(false); setTab('findings'); showNotice(`检查完成，共 ${state.data.findings.length} 条问题。`, true); }
    finally { state.checking = false; $('#check').disabled = false; $('#check').textContent = '检查'; }
  });
  $('#export').onclick = () => { if (state.data) showExport(); }; $('#revisions').onclick = () => { if (state.data) guarded(showRevisions); }; $('#shortcuts').onclick = showShortcuts;
  for (const node of document.querySelectorAll('[data-tab]')) {
    node.onclick = () => setTab(node.dataset.tab);
    node.onkeydown = event => { if (['ArrowLeft', 'ArrowRight'].includes(event.key)) { event.preventDefault(); const tabs = ['line', 'findings', 'log'], i = tabs.indexOf(node.dataset.tab), tab = tabs[(i + (event.key === 'ArrowRight' ? 1 : 2)) % 3]; setTab(tab); $('#tab-' + tab).focus(); } };
  }
  $('#drawer-toggle').onclick = () => { const open = $('#sidebar').classList.toggle('open'); $('#drawer-toggle').setAttribute('aria-expanded', String(open)); if (open) $('#tab-' + state.tab).focus(); };
  $('#drawer-close').onclick = () => { $('#sidebar').classList.remove('open'); $('#drawer-toggle').setAttribute('aria-expanded', 'false'); $('#drawer-toggle').focus(); };
  $('#modal-close').onclick = closeModal; $('#modal').onclick = event => { if (event.target === $('#modal')) closeModal(); };
  document.addEventListener('visibilitychange', () => { if (!document.hidden) { guarded(pollLog); if (state.playing && state.mode === 'audio') { readClock(); useSource(); refreshFrame(true); } } });
  window.addEventListener('pagehide', () => { pause(); clearInterval(state.pollTimer); for (const task of state.jobs.values()) clearTimeout(task.timer); cancelAnimationFrame(state.raf); });
  window.addEventListener('pageshow', event => { if (!event.persisted) return; state.raf = requestAnimationFrame(tick); clearInterval(state.pollTimer); state.pollTimer = setInterval(() => guarded(pollLog), 5000); for (const task of state.jobs.values()) if (task.status === 'running') pollJob(task); guarded(pollLog); });
  bindTimeline(); bindTable(); bindKeyboard();
}
async function boot() {
  state.mock = new URL(location.href).searchParams.get('mock') === '1'; $('#demo-banner').hidden = !state.mock;
  restorePictureMode();
  bindMedia(); bindUI(); state.raf = requestAnimationFrame(tick);
  const projects = await api('/api/review/projects');
  if (!Array.isArray(projects) || !projects.length) { $('#project').replaceChildren(); addOption($('#project'), '', '没有可审片的工程'); $('#lines').replaceChildren(el('p', 'empty', '没有工程，请先在制作台建立工程。')); throw new Error('没有可审片的工程。'); }
  $('#project').replaceChildren();
  for (const [kind, label] of [['main', '正式工程'], ['test', '测试与样片']]) {
    const items = projects.filter(project => (project.kind === 'test' ? 'test' : 'main') === kind); if (!items.length) continue;
    const group = el('optgroup'); group.label = label;
    for (const project of items) addOption(group, project.id, projectOptionLabel(project));
    $('#project').append(group);
  }
  const requested = new URL(location.href).searchParams.get('project');
  await loadProject(projects.some(p => p.id === requested) ? requested : (projects.find(p => p.kind !== 'test') || projects[0]).id);
  state.pollTimer = setInterval(() => guarded(pollLog), 5000);
}
if (typeof document !== 'undefined') {
  window.addEventListener('unhandledrejection', event => { showNotice('操作未完成：' + (event.reason?.message || '发生未知错误，请刷新后重试。')); });
  window.addEventListener('error', event => { if (event.error) showNotice('页面发生错误：' + event.error.message); });
  guarded(boot);
}
