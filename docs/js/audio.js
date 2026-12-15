// 试听：只播放你拖进来的配音、配乐和音效；没有的就按估算时长静默走完，方便先看节奏。
let ctx = null;
export const context = () => ctx ||= new AudioContext();
export async function decode(file) { const buffer = await context().decodeAudioData(await file.arrayBuffer()); return { buffer, dur: buffer.duration, name: file.name }; }

export class Player {
  constructor(tick, done) { this.tick = tick; this.done = done; this.t = 0; this.on = false; this.nodes = []; }
  play(plan, lib) {
    this.stop(); const c = context(); c.resume(); this.plan = plan; if (this.t >= plan.total - .05) this.t = 0;
    const t0 = this.t, base = c.currentTime + .06, end = plan.total; this.base = base - t0; this.on = true;
    const at = t => Math.max(base, base + t - t0), add = n => { this.nodes.push(n); return n; };
    const out = add(c.createDynamicsCompressor()); out.threshold.value = -8; out.connect(c.destination);
    const clip = (b, t, vol) => { if (t + b.duration <= t0) return; const s = add(c.createBufferSource()), g = add(c.createGain()); s.buffer = b; g.gain.value = vol; s.connect(g).connect(out); s.start(at(t), Math.max(0, t0 - t)); };
    for (const e of plan.lines) { const v = lib.voice.get(e.id); if (v) clip(v.buffer, e.voiceAt, 1); }
    for (const s of plan.sfx) { const v = lib.sfx.get(s.id); if (v) clip(v.buffer, s.t, .5); }
    for (const m of plan.music) {          // 说话时让位 4.5 dB；停乐硬切；换曲先淡出
      const v = lib.music.get(m.mood); if (!v || m.end <= t0) continue; const s = add(c.createBufferSource()), g = add(c.createGain()), a = Math.max(t0, m.start); s.buffer = v.buffer; s.loop = true; s.connect(g).connect(out);
      const n = Math.max(2, Math.ceil((m.end - a) * 10)), curve = new Float32Array(n); let k = 0;
      for (let i = 0; i < n; i++) { const t = a + i / (n - 1) * (m.end - a), talk = plan.lines.some(e => !e.silent && lib.voice.has(e.id) && t > e.voiceAt - .12 && t < e.voiceAt + e.voice + .25); k += ((talk ? .27 : .45) - k) * (i ? .35 : 1); curve[i] = plan.drops.some(d => t >= d.start && t < d.end) ? 0 : k * Math.min(1, (t - m.start) / .5, (m.end - t) / .7); }
      g.gain.setValueAtTime(0, c.currentTime); g.gain.setValueCurveAtTime(curve, at(a), Math.max(.05, m.end - a - .01)); s.start(at(a), (a - m.start) % v.buffer.duration); s.stop(at(m.end));
    }
    const loop = () => { if (!this.on) return; this.t = Math.max(t0, c.currentTime - this.base); if (this.t >= end) { this.t = end; this.stop(); this.tick(this.t); this.done(); return; } this.tick(this.t); this.raf = requestAnimationFrame(loop); }; loop();
  }
  stop() { this.on = false; cancelAnimationFrame(this.raf); for (const n of this.nodes) { try { n.stop?.(); } catch {} n.disconnect(); } this.nodes = []; }
}
