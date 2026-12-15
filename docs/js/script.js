// 台本格式：和本地工作台共用 .kbs.txt 轻标记；也认反重力常写的编号稿（**名（情绪）**：日文 / > 中文）。
import { find } from './cast.js';

export const EMOTIONS = Object.fromEntries(Object.entries({ calm: '平静', happy: '笑', gentle: '温柔', excited: '兴奋', angry: '怒', sad: '悲', cry: '哭', surprised: '惊', shy: '羞', cold: '冷', tsun: '傲娇', puzzled: '困惑', serious: '认真', nervous: '紧张', confident: '自信', yandere: '病娇', dark: '黑化' }).map(([k, zh]) => [k, { zh }]));

export const WORD2EMO = Object.fromEntries(Object.entries(EMOTIONS).map(([k, v]) => [v.zh, k]));
Object.assign(WORD2EMO, { 慌张: 'nervous', 震惊: 'surprised', 惊讶: 'surprised', 害羞: 'shy', 生气: 'angry', 开心: 'happy', 疑惑: 'puzzled', 得意: 'confident', 难过: 'sad', 冷淡: 'cold', 炸毛: 'angry', 无语: 'cold' });
export const STYLE_WORDS = ['低语', '独白', '喊', '营业', '本音', '看别处', '看你', '低头', '看左', '看右'];
const PUNCT = /[\s　-〿＀-／：-＠［-｀｛-･…—―\-~～・·「」『』（）()"'“”‘’!?！？。、，,.：:；;]/gu;
export const bare = s => String(s || '').replace(PUNCT, '');
export const zhLen = s => [...bare(s)].length;
export const isSilent = l => !bare(l.ja || l.zh);

// 拍数：假名逐字数，拗音小字不计；汉字按平均 1.9 拍估（只用来排时间，配好音后按真实时长走）
export function mora(text) {
  let n = 0;
  for (const ch of bare(text)) {
    if ('ゃゅょぁぃぅぇぉゎャュョァィゥェォヮ'.includes(ch)) continue;
    if (/[぀-ヿー]/.test(ch)) n += 1; else if (/[一-鿿々]/.test(ch)) n += 1.9; else n += 1.4;
  }
  return n;
}

const tag = /[\[【](CG|道具|特效|停乐|音效|BGM|低语|独白|对|通知|手机消息|手机通话|片头举牌|转场|时间卡|地点卡|黑底白字|景别|镜头|调度|面|空镜|留白)[:：]?([^\]】]*)[\]】]/g;
let seq = 0;
export const newLine = (o = {}) => ({ id: 'n' + (++seq), speaker: '', words: [], ja: '', zh: '', sfx: [], stop: 0, tags: [], ...o });
export const newScene = (o = {}) => ({ id: 's' + (++seq), title: '新的一场', bg: '', bgm: '', trans: '', card: '', extra: [], lines: [], ...o });

function pull(line, text) {
  return text.replace(tag, (_, k, v) => {
    v = v.trim();
    if (k === '停乐') line.stop = +v || 1.8; else if (k === '音效') line.sfx.push(v); else if (k === '低语' || k === '独白') line.words.push(k); else if (k === '留白') line.pre = Math.min(5, +v || 0);
    else line.tags.push([k, v]);
    return '';
  }).trim();
}

export function parse(text) {
  const film = { title: '', head: [], scenes: [] }, errors = [];
  let scene = null, last = null, stop = 0, sfx = [];
  const ensure = () => scene || film.scenes.push(scene = newScene({ title: '第一场' })) && scene;
  const push = (who, words, ja, zh) => {
    const l = newLine({ speaker: who, words: words.filter(Boolean), stop, sfx }); stop = 0; sfx = [];
    l.ja = pull(l, ja); l.zh = pull(l, zh); ensure().lines.push(l); last = l; return l;
  };
  String(text || '').replace(/^﻿/, '').split(/\r?\n/).forEach((raw, i) => {
    const s = raw.trim();
    if (!s || s.startsWith('//') || s.startsWith('<!--')) return;
    let m;
    if ((m = s.match(/^# (.+)/))) { if (!film.title) film.title = m[1].trim(); return; }
    if ((m = s.match(/^(?:==|#{2,3})\s*(.+)/))) {
      const [title, ...opts] = m[1].replace(/=+$/, '').split('|').map(x => x.trim());
      film.scenes.push(scene = newScene({ title })); last = null;
      for (const o of opts) { const k = o.indexOf('='), key = o.slice(0, k).trim(), v = o.slice(k + 1).trim(); if (key === '背景') scene.bg = v; else if (key === 'BGM') scene.bgm = v; else if (key === '转场') scene.trans = v; else if (key === '卡') scene.card = v; else if (o) scene.extra.push(o); }
      return;
    }
    if ((m = s.match(/^@停乐\s*([\d.]*)/))) { stop = +m[1] || 1.8; return; }
    if ((m = s.match(/^@音效\s+(.+)/))) { sfx = [...sfx, m[1].trim()]; return; }
    if (s.startsWith('@')) { (scene ? scene.extra : film.head).push(s); return; }
    if ((m = s.match(/^([^\s#=/@>*\-][^：:|]{0,24}?)\s*[：:]\s*(.*?)\s*\|\|\s*(.*)$/))) {
      const n = m[1].match(/^([^（(]+?)(?:[（(]([^）)]*)[）)])?$/) || [0, m[1], ''];
      push(n[1].trim(), (n[2] || '').split(/[·・、,，\s]+/), m[2], m[3]); return;
    }
    if ((m = s.match(/^(?:[-*]\s*)?\*\*([^*]{1,30}?)\*\*\s*[：:]\s*(.+)$/)) && !/[【】]|^\d+$/.test(m[1])) {
      const n = m[1].match(/^([^（(]+?)(?:[（(]([^）)]*)[）)])?$/) || [0, m[1], ''];
      push(n[1].trim(), (n[2] || '').split(/[·・、,，\s]+/), m[2], ''); return;
    }
    if ((m = s.match(/^>\s*(.+)/)) && last && !last.zh) { last.zh = pull(last, m[1]); return; }
    if (/^(?:[-*]\s*)?\*\*\d+\w?\*\*$/.test(s) || /^-{3,}$/.test(s)) return;
    // 只有一种语言的草稿：名：台词
    if ((m = s.match(/^([^\s：:]{1,12}(?:[（(][^）)]*[）)])?)\s*[：:]\s*(.+)$/))) {
      const n = m[1].match(/^([^（(]+?)(?:[（(]([^）)]*)[）)])?$/); const kana = /[぀-ヿ]/.test(m[2]);
      push(n[1].trim(), (n[2] || '').split(/[·・、,，\s]+/), kana ? m[2] : '', kana ? '' : m[2]); return;
    }
    errors.push({ line: i + 1, text: s.slice(0, 40) });
  });
  film.scenes = film.scenes.filter(x => x.lines.length || x.title);
  return { film, errors };
}

export function emotionOf(l) { for (const w of l.words) if (WORD2EMO[w]) return WORD2EMO[w]; return null; }
export function setEmotion(l, emo) { l.words = l.words.filter(w => !WORD2EMO[w]); if (emo) l.words.push(EMOTIONS[emo].zh); }

/** target: 'web' 原样；'local' 给本地工作台用，那边按素材库 id 查音效和曲目，所以先写成注释提示。 */
export function dump(film, target = 'web') {
  const local = target === 'local', out = ['# ' + (film.title || '未命名'), ...film.head];
  if (local && !film.head.some(x => x.startsWith('@模式'))) out.push('@模式 semi');
  for (const s of film.scenes) {
    const opt = [];
    if (s.bg) opt.push('背景=' + s.bg); if (s.bgm && !local) opt.push('BGM=' + s.bgm); if (s.trans) opt.push('转场=' + s.trans); if (s.card) opt.push('卡=' + s.card);
    out.push('', ['== ' + s.title, ...(local ? opt.filter(o => !o.startsWith('背景')) : opt), ...s.extra.filter(x => !x.startsWith('@'))].join(' | '), ...s.extra.filter(x => x.startsWith('@')));
    if (local && (s.bg || s.bgm)) out.push(`// 背景：${s.bg || '自选'}；配乐：${s.bgm || '自选'}（在工作台里换成素材库的文件）`);
    for (const l of s.lines) {
      if (l.stop) out.push('@停乐 ' + l.stop);
      for (const x of l.sfx) out.push((local ? '// 音效：' : '@音效 ') + x);
      const who = local ? find(l.speaker)?.zh || l.speaker : l.speaker;      // 工作台认中文短名，不认「あさひ」这种日文短名
      const words = local ? [...new Set(l.words.map(w => WORD2EMO[w] ? EMOTIONS[WORD2EMO[w]].zh : w))].filter(w => WORD2EMO[w] || STYLE_WORDS.includes(w)) : l.words;
      const tags = local ? l.tags.filter(([k]) => k !== '道具') : l.tags;        // 工作台的道具要填素材图，网页里的文字道具写成注释
      if (local) for (const [k, v] of l.tags) if (k === '道具') out.push('// 道具：' + v);
      const t = tags.map(([k, v]) => `[${k}${v ? ':' + v : ''}]`).join('') + (l.pre ? `[留白:${l.pre}]` : '');
      out.push(`${who}${words.length ? `（${words.join('·')}）` : ''}: ${l.ja} || ${l.zh}${t}`);
    }
  }
  return out.join('\n') + '\n';
}
