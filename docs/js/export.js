// 导出：台本、字幕、配音表、导演表。全部在浏览器里生成，不上传。
import { cast, CAST, UNITS } from './cast.js';
import { EMOTIONS, zhLen } from './script.js';
import { MOODS, SOUNDS, PLACES } from './director.js';

export function save(name, text, type = 'text/plain') { const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([text], { type: type + ';charset=utf-8' })); a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 4000); }
export const safe = s => String(s || '未命名').replace(/[\\/:*?"<>|\s]+/g, '_').slice(0, 60);
const stamp = t => { const ms = Math.max(0, Math.round(t * 1000)), p = (v, n = 2) => String(v).padStart(n, '0'); return `${p(ms / 3600000 | 0)}:${p((ms / 60000 | 0) % 60)}:${p((ms / 1000 | 0) % 60)},${p(ms % 1000, 3)}`; };
export const srt = (plan, both) => plan.lines.map((e, i) => `${i + 1}\n${stamp(e.voiceAt)} --> ${stamp(Math.min(e.end, e.silent ? e.end : e.voiceAt + e.voice + .6))}\n${e.src.zh || e.src.ja}${both && e.src.zh && e.src.ja ? '\n' + e.src.ja : ''}\n`).join('\n');
// 以 = + - @ 开头的格子会被表格软件当公式，前面补一个单引号
const csv = rows => '﻿' + rows.map(r => r.map(v => { let s = String(v ?? ''); if (/^[=+\-@\t]/.test(s)) s = "'" + s; return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; }).join(',')).join('\r\n') + '\r\n';
export const number = i => String(i + 1).padStart(3, '0');
export const voiceSheet = plan => csv([['文件名', '角色', '日文', '中文', '情绪', '演法', '估算秒数'], ...plan.lines.map((e, i) => e.silent ? null : [number(i) + '.wav', cast(e.speaker).name, e.src.ja, e.src.zh, EMOTIONS[e.emotion].zh, e.src.words.filter(w => w !== EMOTIONS[e.emotion].zh).join('·'), e.voice.toFixed(1)]).filter(Boolean)]);
export const SHOTS = { two: '双人', wide: '全景', close: '近景', punch: '推近·重音', push: '慢推', shake: '震动' };
export const cueSheet = plan => csv([['编号', '开始', '结束', '场', '角色', '字幕', '情绪', '同框（左→右）', '镜头', '句后留白', '音效', '配乐'], ...plan.lines.map((e, i) => {
  const s = plan.sfx.filter(x => x.line === e.id).map(x => SOUNDS[x.id]), stop = plan.drops.some(d => d.line === e.id), m = plan.music.find(x => e.voiceAt >= x.start && e.voiceAt < x.end);
  return [number(i), e.start.toFixed(2), e.end.toFixed(2), plan.scenes.find(x => x.index === e.si).title, cast(e.speaker).zh, e.src.zh || e.src.ja, EMOTIONS[e.emotion].zh, e.cast.map(c => cast(c.name).zh).join(' / '), SHOTS[e.shot], e.gap.toFixed(2), s.join(' / '), stop ? '停乐' : m ? MOODS[m.mood] : ''];
})]);

/** 写稿提示词：把 v5 的台本规则打包，贴给任意一个模型，拿回来直接粘进台本。 */
export function prompt({ idea, names, count }) {
  const who = names.map(n => CAST.find(c => c.id === n)).filter(Boolean);
  return `你是《偶像大师 闪耀色彩》同人「怪文书」短剧的编剧。请按下面的要求写一份日中对照台本。

【梗】${idea || '（写一句话：谁误会了什么，物证是什么）'}
【出场】${who.map(c => `${c.name}（${c.zh}，${UNITS[c.unit]}）`).join('、') || '自选 2–4 人'}
【长度】约 ${count} 句，分 2–4 场

【先过四问】导火索够不够生活化；前 60 秒有没有甩出一件悬念物证；每场有没有一个爆点；结尾有没有一句「回不去了」。

【节奏】
- 中文字幕每句 8–10 字最好，不要超过 20 字。长解释拆成 2–4 句，让对方插话。
- 45–70% 的字幕里带「……」，用在句首迟疑和句中气口。
- 3–9% 是只有「……」的沉默行，放在震惊、看呆、被戳中的地方。
- 换人率 55–85%：允许同一个人连说两三句，不要四句以上。
- 下一场的前两句要咬住上一场的结尾（同一件东西、一句回声、一次撞门）。

【写法】
- 不写旁白，不解说气氛。动作靠台词、音效和别人的反应带出来。
- 自称、称呼、口癖照官方设定；没把握的设定不要编。
- 日文用规范汉字和假名，数字写汉字，句末必须有「。！？……」，不用 ♡ ★ ♪，不在台词里写括号说明。
- 中文是口语字幕，不逐字直译。不要「总而言之」「不由得」「悄然」这类腔调。

【格式】只输出台本，不要解释：
# 片名
== 场名 | 背景=${PLACES.office.zh} | BGM=${MOODS.daily} | 卡=地点/时间
角色名（情绪）: 日文。 || 中文。
@音效 ${SOUNDS.door}
@停乐 2
- 背景可选：${Object.values(PLACES).map(p => p.zh).join('、')}
- BGM 可选：${Object.values(MOODS).join('、')}
- 情绪可选：${Object.values(EMOTIONS).map(e => e.zh).join('、')}；还可以加 营业、本音、低语、独白、喊
- 音效可选：${Object.values(SOUNDS).join('、')}。@音效 和 @停乐 写在要触发的那句前一行
- 物证写在那句末尾：[道具:标题|上面的字]，消息写 [手机消息:发件人|内容]
`;
}
export const longest = (film, n = 8) => film.scenes.flatMap(s => s.lines).map(l => ({ l, n: zhLen(l.zh || l.ja) })).sort((a, b) => b.n - a.n).slice(0, n);
