import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { parse, dump, newLine, isSilent, zhLen } from '../docs/js/script.js';
import { measure, notes, split, autofix } from '../docs/js/doctor.js';
import { plan, pace, guessPlace } from '../docs/js/director.js';
import { srt, voiceSheet, cueSheet, prompt } from '../docs/js/export.js';
import { CAST, find } from '../docs/js/cast.js';

const read = n => readFileSync(new URL(`../docs/samples/${n}.kbs.txt`, import.meta.url), 'utf8');
const open = n => { const r = parse(read(n)); assert.deepEqual(r.errors, []); return r.film; };

test('示例台本四项全达标，没有红笔', () => {
  const f = open('panel'), d = measure(f);
  assert.equal(d.passed, 4); assert.equal(notes(f).size, 0);
});
test('台本读写往返不丢内容', () => {
  for (const n of ['panel', 'draft']) { const a = dump(open(n)); assert.equal(dump(parse(a).film), a); }
});
test('编号稿和单语草稿也能读', () => {
  const f = parse('## 第一幕\n* **001**\n  **日花（认真·抬头）**：はい。\n  > 好。\n真乃：呼哇……\n').film;
  assert.equal(f.scenes[0].lines.length, 2); assert.equal(f.scenes[0].lines[0].zh, '好。'); assert.deepEqual(f.scenes[0].lines[0].words, ['认真', '抬头']); assert.equal(f.scenes[0].lines[1].zh, '呼哇……');
});
test('拆句：中日一起切，一个字都不丢', () => {
  for (const s of open('draft').scenes) for (const l of s.lines) { const p = split(l); assert.equal(p.map(x => x.ja).join(''), l.ja); assert.equal(p.map(x => x.zh).join(''), l.zh); assert.ok(p.every(x => x.ja && x.zh && x.speaker === l.speaker)); }
});
test('拆句不切断引号，没有标点就原样返回', () => {
  const q = split(newLine({ speaker: 'P', ja: 'えっ、なにこれ。「冬優子、今夜、処分」って書いてあるけど、どういう意味？', zh: '诶，这是什么。上面写着“冬优子，今晚，处理掉”，这到底是什么意思啊？' }));
  assert.ok(q.length > 1); for (const x of q) assert.equal((x.zh.match(/“/g) || []).length, (x.zh.match(/”/g) || []).length);
  const l = newLine({ speaker: 'P', ja: 'ながいながいぶん', zh: '没有任何标点的一整句话也不能乱切' }); assert.deepEqual(split(l), [l]);
});
test('一键修让初稿变短，并补上沉默', () => {
  const f = open('draft'), a = measure(f).m; autofix(f); const b = measure(f).m;
  assert.ok(b.zhMedian <= 12 && a.zhMedian > 20); assert.ok(b.silent > 0);
});
test('时间轴首尾相接，停乐和换曲都在', () => {
  const p = plan(open('panel')); for (let i = 1; i < p.lines.length; i++) assert.ok(p.lines[i].start >= p.lines[i - 1].end - 1e-9);
  assert.equal(p.scenes.length, 3); assert.equal(p.music.length, 3); assert.ok(p.drops.length >= 3); assert.ok(p.music[1].start - p.music[0].end > 1); assert.ok(pace(p)[0].ok);
});
test('放进真配音就按真实时长排', () => {
  const f = open('panel'), id = f.scenes[0].lines[0].id, p = plan(f, new Map([[id, { dur: 9 }]])); assert.equal(p.lines[0].voice, 9); assert.ok(p.lines[1].start > 13);
});
test('给本地工作台的台本用中文短名，音效写成注释', () => {
  const t = dump(open('panel'), 'local'); assert.match(t, /^朝日（困惑）: /m); assert.doesNotMatch(t, /^@音效/m); assert.match(t, /^\/\/ 音效：开门/m); assert.doesNotMatch(t, /BGM=/); assert.match(t, /^\/\/ 道具：/m); assert.doesNotMatch(t, /\[道具/);
});
test('导出表格防公式注入，字幕时间递增', () => {
  const f = open('panel'); f.scenes[0].lines[0].zh = '=1+1，测试'; const p = plan(f); assert.match(cueSheet(p), /'=1\+1/); assert.equal(voiceSheet(p).trim().split('\r\n').length, 1 + p.lines.filter(e => !e.silent).length);
  const t = [...srt(p).matchAll(/(\d+):(\d+):(\d+),(\d+) -->/g)].map(m => +m[1] * 3600 + +m[2] * 60 + +m[3] + +m[4] / 1000); assert.ok(t.every((v, i) => !i || v > t[i - 1]));
});
test('名单：30 人，各种写法都找得到', () => {
  assert.equal(CAST.length, 30); for (const c of CAST) for (const n of [c.id, c.name, c.zh, ...c.alias]) assert.equal(find(n), c); assert.equal(guessPlace('天台·黄昏'), 'rooftop'); assert.match(prompt({ idea: 'x', names: ['asahi'], count: 20 }), /芹|あさひ/);
});
test('空台本和只有沉默的台本不报错', () => {
  for (const t of ['', '# x\n== a\nP: …… || ……\n']) { const f = parse(t).film; plan(f); measure(f); notes(f); } assert.ok(isSilent({ ja: '……', zh: '……' })); assert.equal(zhLen('……好，走。'), 2);
});
