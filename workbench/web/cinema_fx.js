// Canvas coordinates are always in the stage's 1920 × 1080 design space.
const W = 1920, H = 1080, TAU = Math.PI * 2, DEG = Math.PI / 180;
const clamp = x => Math.max(0, Math.min(1, x));
const wrap = (v, n) => ((v % n) + n) % n;
const wave = (t, hz, phase = 0) => Math.sin(TAU * hz * t + phase);
function smooth(x) {
  const p = clamp(x);
  return p ** 3 * (p * (6 * p - 15) + 10);
}

// Integer avalanche hash. Particle identity is independent of draw order and seeking.
function hash(seed, idx) {
  let n = Math.imul(idx + 1, 0x9e3779b1) ^ seed;
  n = Math.imul(n ^ (n >>> 16), 0x7feb352d);
  n = Math.imul(n ^ (n >>> 15), 0x846ca68b);
  return ((n ^ (n >>> 16)) >>> 0) / 4294967296;
}

function fill(ctx, style, alpha, x = 0, y = 0, w = W, h = H) {
  const base = ctx.globalAlpha;
  ctx.globalAlpha = base * clamp(alpha);
  ctx.fillStyle = style;
  ctx.fillRect(x, y, w, h);
  ctx.globalAlpha = base;
}

function glow(ctx, x, y, r, color, alpha, core = 0) {
  const g = ctx.createRadialGradient(x, y, core * r, x, y, r);
  g.addColorStop(0, color);
  g.addColorStop(1, color + '00');
  fill(ctx, g, alpha, x - r, y - r, 2 * r, 2 * r);
}

function dot(ctx, x, y, r, color, alpha) {
  const base = ctx.globalAlpha;
  ctx.globalAlpha *= alpha;
  ctx.fillStyle = color;
  ctx.beginPath();
  ctx.arc(x, y, r, 0, TAU);
  ctx.fill();
  ctx.globalAlpha = base;
}

// Width is measured perpendicular to the beam, not along the x axis.
function beam(ctx, x, y, degrees, width, color, alpha) {
  ctx.save();
  ctx.translate(x, y);
  ctx.rotate(degrees * DEG);
  const g = ctx.createLinearGradient(-width / 2, 0, width / 2, 0);
  g.addColorStop(0, color + '00');
  g.addColorStop(.5, color);
  g.addColorStop(1, color + '00');
  fill(ctx, g, alpha, -width / 2, -2400, width, 4800);
  ctx.restore();
}

// One immutable monochrome film tile. Subpixel drift avoids frame-to-frame reseeding.
let grainTile;
function filmGrain(ctx, t, alpha) {
  if (!grainTile) {
    const tile = document.createElement('canvas');
    tile.width = tile.height = 256;
    const pen = tile.getContext('2d'), pixels = pen.createImageData(256, 256);
    for (let i = 0; i < 65536; i++) {
      const value = Math.floor(hash(731, i) * 256);
      pixels.data.fill(value, 4 * i, 4 * i + 3);
      pixels.data[4 * i + 3] = 255;
    }
    pen.putImageData(pixels, 0, 0);
    grainTile = tile;
  }
  ctx.save();
  ctx.translate(wrap(t * 7, 256), wrap(t * 4, 256));
  fill(ctx, ctx.createPattern(grainTile, 'repeat'), alpha, -256, -256, W + 256, H + 256);
  ctx.restore();
}

function snow(ctx, t, outside = false) {
  const sizes = [[1.6, 2.8], [3.2, 5.8], [7, 11]];
  for (let i = 0; i < (outside ? 64 : 96); i++) {
    const layer = i % 3, [min, max] = sizes[layer];
    const r = min + hash(102, i) * (max - min);
    const drop = t * (66 + layer * 43 + hash(103, i) * 46);
    const x = wrap(hash(104, i) * (W + 24) - drop * Math.tan(18 * DEG), W + 24) - 12;
    const y = wrap(hash(105, i) * (H + 24) + drop, H + 24) - 12;
    const edge = smooth((Math.abs(x - 960) - 350) / 390);
    const mask = outside ? 1 - .94 * (1 - edge) * smooth((y - 145) / 245) : 1;
    const a = (.42 + .4 * hash(106, i)) * mask;
    if (layer === 0) dot(ctx, x, y, r, '#F8FCFF', a);
    else glow(ctx, x, y, r, '#F4FAFF', a * (layer === 1 ? .86 : .54), .16);
  }
}

const stopTypes = ['timestop_frozen', 'timestop_in', 'timestop_out'];
const smoothStep = x => { const u = clamp(x); return u * u * (3 - 2 * u); };
const easeOut = u => 1 - (1 - u) ** 3;
const finite = (value, fallback) => Number.isFinite(Number(value)) ? Number(value) : fallback;

// Events use the same origin as local. Stage supplies the entire scene with line
// offsets folded into at, so a seek does not need to replay intermediate frames.
export function resolveTimeStop(sceneTime, effects, local = sceneTime) {
  const origin = sceneTime - local;
  const events = (Array.isArray(effects) ? effects : [effects])
    .map(f => typeof f === 'string' ? {type: f} : f)
    .filter(f => stopTypes.includes(f?.type))
    .map(f => ({...f, start: origin + finite(f.at, 0)}))
    .sort((a, b) => a.start - b.start || stopTypes.indexOf(a.type) - stopTypes.indexOf(b.type));

  // Integral of smoothstep velocity. Both joins have matching first derivatives.
  const displacement = (event, t) => {
    if (!event) return t;
    const {type, start, dur, base} = event;
    const dt = Math.max(0, t - start), u = clamp(dt / dur);
    if (event.holdPerformance)
      return base + (type === 'timestop_out' ? Math.max(0, dt - dur) : 0);
    const integral = dur * (u ** 3 - .5 * u ** 4);
    if (type === 'timestop_in') return base + dur * u - integral;
    if (type === 'timestop_out') return base + integral + Math.max(0, dt - dur);
    return base;
  };
  let event = null, nextStop = Infinity;
  for (const f of events) {
    if (f.start > sceneTime + 1e-12) {
      nextStop = f.start;
      break;
    }
    const entering = f.type === 'timestop_in', holding = f.type === 'timestop_frozen';
    const previous = event && event.type !== 'timestop_out' ? event : null;
    const params = {...previous?.params, ...f};
    // Repeated hold declarations must not restart the clock or clip the incoming flash.
    if (holding && previous && f.freezeTime == null) {
      previous.params = params;
      continue;
    }
    const dur = Math.max(.001, finite(f.dur, entering ? 1.15 : .85));
    const base = displacement(event, f.start);
    event = {type:f.type, start:f.start, dur, params, holdPerformance:f.holdPerformance === true,
      lockedSince: previous?.lockedSince ?? f.start,
      base: !entering && f.freezeTime != null ? Math.max(0, finite(f.freezeTime, base)) : base};
  }
  const particleTime = displacement(event, sceneTime);
  const idle = {particleTime, nextStop, active:false, frozen:false, freezeMix:0, type:null};
  if (!event) return idle;
  const {start, dur, params, lockedSince} = event;
  const elapsed = Math.max(0,sceneTime-start), u = elapsed + 1e-12 >= dur ? 1 : clamp(elapsed / dur);
  const releasing = event.type === 'timestop_out';
  if (releasing && u >= 1) return idle;
  const type = !releasing && u >= 1 ? 'timestop_frozen' : event.type;
  const stretchClock = params.stretchClock === true;
  const freezeMix = releasing ? 1 - smoothStep(u / (stretchClock ? .92 : .55))
    : type === 'timestop_in' ? smoothStep(u / (stretchClock ? .92 : .65)) : 1;
  const exempt = params.exempt ?? ['madoka'];
  const holdingPerformance = event.holdPerformance && u < 1;
  return {active:true, type, u, elapsed, freezeMix, particleTime, nextStop, lockedSince,
    stretchClock, holdingPerformance,
    frozen: holdingPerformance || !releasing || (u + 1e-12 < .35 && (!stretchClock || elapsed < .29)),
    exemptSet:new Set(Array.isArray(exempt) ? exempt : [exempt]),
    freezeAt: event.base + (event.type === 'timestop_in' && !event.holdPerformance ? dur / 2 : 0),
    cx:finite(params.cx,960), cy:finite(params.cy,540),
    desaturate:clamp(finite(params.desaturate,.86)), watermarkAlpha:clamp(finite(params.watermarkAlpha,.08))};
}

export function resolveParticleTime(sceneTime, effects, local = sceneTime) {
  return resolveTimeStop(sceneTime, effects, local).particleTime;
}

export function isTimeFrozenActor(stop, character) {
  return !!stop?.frozen && (stop.holdingPerformance || !stop.exemptSet.has(character));
}

export function timeStopFilter(filter, stop, layer) {
  const k = stop?.freezeMix;
  if (!k) return filter;
  const prefix = filter && filter !== 'none' ? filter + ' ' : '';
  const n = x => Number(x.toFixed(5));
  if (layer === 'silhouette') return 'brightness(0) drop-shadow(0 0 2px rgba(120,175,235,' + n(.22*k) + '))';
  if (layer === 'background') return prefix + `saturate(${n(1-.82*k)}) brightness(${n(1-.14*k)}) contrast(${n(1+.06*k)}) hue-rotate(${n(-10*k)}deg)`;
  return prefix + `saturate(${n(1-stop.desaturate*k)}) brightness(${n(1-.22*k)}) contrast(${n(1+.08*k)})`;
}

function circle(ctx, r, width) {
  ctx.lineWidth = width;
  ctx.beginPath();
  ctx.arc(0, 0, Math.max(0, r), 0, TAU);
  ctx.stroke();
}

function cog(ctx, x, y, angle) {
  ctx.save();
  ctx.translate(x, y);
  ctx.rotate(angle);
  ctx.lineJoin = 'round';
  ctx.beginPath();
  for (let i = 0; i < 24; i++) {
    for (const [f,r] of [[-.5,63],[-.31,63],[-.17,73],[.17,73],[.31,63]]) {
      const a = TAU * (i + f) / 24;
      ctx.lineTo(Math.cos(a)*r, Math.sin(a)*r);
    }
  }
  ctx.closePath(); ctx.lineWidth = 2; ctx.stroke();
  circle(ctx, 55, 1); circle(ctx, 15, 3); circle(ctx, 7, 1);
  ctx.beginPath();
  for (let i = 0; i < 6; i++) {
    ctx.moveTo(15,0); ctx.lineTo(55,0); ctx.rotate(TAU/6);
  }
  ctx.lineWidth = 5; ctx.stroke();
  ctx.restore();
}

function watch(ctx, angle, color, watermark = false) {
  ctx.strokeStyle = ctx.fillStyle = color;
  circle(ctx,340,2); circle(ctx,332,1); circle(ctx,298,1);
  ctx.save(); ctx.beginPath();
  for (let i = 0; i < 60; i++) {
    ctx.moveTo(326,0); ctx.lineTo(i % 5 ? 317 : 301,0);
    ctx.rotate(TAU/60);
  }
  ctx.lineWidth = 2; ctx.stroke(); ctx.restore();
  if (!watermark) {
    ctx.font = '36px Georgia, serif'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
    ['XII','III','VI','IX'].forEach((s,i)=>ctx.fillText(s,270*Math.sin(i*TAU/4),-270*Math.cos(i*TAU/4)));
    ctx.beginPath();
    for (const sign of [-1,1]) {
      ctx.moveTo(16*sign,0); ctx.lineTo(235*sign,0);
      ctx.moveTo(0,16*sign); ctx.lineTo(0,235*sign);
      ctx.moveTo(302*sign,0); ctx.lineTo(375*sign,0);
      ctx.moveTo(0,302*sign); ctx.lineTo(0,375*sign);
    }
    ctx.lineWidth = 1.5; ctx.stroke();
    cog(ctx,-68,105,angle); cog(ctx,68,105,Math.PI/24-angle);
  }
  ctx.rotate(angle);
  ctx.beginPath(); ctx.moveTo(-119,-90); ctx.lineTo(0,0); ctx.lineTo(123,-177);
  ctx.lineWidth = 4; ctx.stroke();
  ctx.rotate(-.87);
  ctx.beginPath(); ctx.moveTo(0,51); ctx.lineTo(0,-312); ctx.lineWidth = 1.5; ctx.stroke();
  circle(ctx,9,3);
}

// Paint the watermark before ANY actor. The edge wash is composited separately.
export function drawStopWatermark(ctx, stop) {
  if (!stop?.freezeMix || !stop.watermarkAlpha) return;
  ctx.save();
  ctx.filter = 'none';
  ctx.translate(1810,105); ctx.scale(.77,.77);
  ctx.globalAlpha *= stop.watermarkAlpha * stop.freezeMix;
  watch(ctx,18*DEG,'#B7DFFF',true);
  ctx.restore();
}

export function drawStopVignette(ctx, stop) {
  if (!stop?.freezeMix) return;
  ctx.save(); ctx.filter = 'none';
  const g = ctx.createRadialGradient(960,510,235,960,510,1110);
  g.addColorStop(0,'rgba(10,29,55,0)');
  g.addColorStop(1,'rgba(10,29,55,0.42)');
  fill(ctx,g,stop.freezeMix);
  ctx.restore();
}

export function drawTimeStop(ctx, stop) {
  if (!stop?.active || stop.type === 'timestop_frozen') return;
  const {cx,cy,u,elapsed,stretchClock} = stop, out = stop.type === 'timestop_out';
  const color = out ? '#FFE7AC' : '#D2E8FF';
  ctx.save();
  if (!out && elapsed < .08) fill(ctx,'#EBF6FF',.72*(1-(stretchClock ? elapsed : u)/.08));
  if (out && elapsed < .45) glow(ctx,cx,cy,940,color,.65*(1-elapsed/.45)**2);
  ctx.translate(cx,cy);
  if (stretchClock || elapsed < (out ? .45 : .85)) {
    const e = stretchClock ? 1-(1-u)**1.6 : easeOut(u);
    const radius = (stretchClock ? 1280 : 2200)*e, width = Math.max(24,180*(1-e));
    ctx.save();
    ctx.globalCompositeOperation = out || stretchClock ? 'screen' : 'difference';
    const ring = ctx.createRadialGradient(0,0,Math.max(0,radius-width/2),0,0,radius+width/2);
    ring.addColorStop(0,color+'00'); ring.addColorStop(.5,color); ring.addColorStop(1,color+'00');
    ctx.strokeStyle = ring; ctx.globalAlpha *= (stretchClock ? .44 : .85)*(1-u);
    circle(ctx,radius,width); ctx.restore();
    ctx.save(); ctx.globalAlpha *= .55*(1-u);
    ctx.strokeStyle = '#5EEBFF'; circle(ctx,radius+(out?-10:10),2);
    ctx.strokeStyle = '#FF5C8A'; circle(ctx,radius+(out?10:-10),2);
    ctx.restore();
  }
  if (stretchClock) {
    const speed = out ? u*u : 1-(1-u)**2;
    const angle = (out ? 18+84*speed : 84*speed-66)*DEG;
    ctx.globalAlpha *= (out ? .56 : .48)*smoothStep(u/.07)*(1-smoothStep((u-.68)/.32));
    watch(ctx,angle,color);
  } else if (out ? elapsed < .45 : elapsed >= .05) {
    const rebound = clamp(elapsed/.45);
    const angle = 18*DEG*(out ? Math.exp(-4*rebound)*Math.cos(10*rebound) : 1-(1-clamp(u/.75))**4);
    ctx.globalAlpha *= out ? .78*(1-smoothStep(rebound))
      : smoothStep((elapsed-.05)/.12)*(.68-.58*smoothStep((u-.78)/.22));
    watch(ctx,angle,color);
  }
  ctx.restore();
}

const particlePainters = new Map([
  ['ginkgo_leaves', ginkgoLeaves], ['frozen_droplets', droplets],
  ['warm_steam', steam], ['dusk_bokeh_motes', duskMotes],
]);

export function drawParticles(ctx, fx, t, camera = {}) {
  if (typeof fx === 'string') fx = {type:fx};
  const paint = particlePainters.get(fx.type);
  if (!paint) return;
  for (const [layer,depth] of [.16,.42,.78].entries()) {
    ctx.save();
    const z = 1 + ((camera.zoom ?? 1)-1)*depth;
    const pivot = camera.pivotY ?? 480;
    ctx.translate(960+(camera.panX||0)*depth,pivot+(camera.panY||0)*depth);
    ctx.scale(z,z); ctx.translate(-960,-pivot);
    paint(ctx,fx,t,layer);
    ctx.restore();
  }
  if (paint === duskMotes && fx.grain > 0) filmGrain(ctx,t,clamp(fx.grain));
}

// Normalized fan, cleft, scalloped margin and radiating veins, pivoted at the petiole.
function leaf(ctx, color, size) {
  ctx.beginPath();
  for (const sign of [-1,1]) {
    ctx.save(); ctx.scale(sign,1);
    ctx.moveTo(0,.32);
    ctx.bezierCurveTo(.08,.03,.39,.025,.5,-.16);
    ctx.bezierCurveTo(.51,-.24,.47,-.33,.40,-.32);
    ctx.bezierCurveTo(.37,-.41,.28,-.45,.23,-.41);
    ctx.bezierCurveTo(.11,-.49,.05,-.36,0,-.18);
    ctx.closePath(); ctx.restore();
  }
  ctx.fillStyle = color; ctx.fill();
  ctx.lineWidth = 1.05/size; ctx.strokeStyle = color;
  ctx.beginPath(); ctx.moveTo(0,.29); ctx.quadraticCurveTo(.01,.5,-.08,.65); ctx.stroke();
  ctx.strokeStyle = 'rgba(255,251,215,.53)'; ctx.lineWidth = .65/size;
  ctx.beginPath();
  for (let j=-3; j<=3; j++) {
    const x = j*.133;
    ctx.moveTo(0,.31); ctx.quadraticCurveTo(x*.26,-.02,x,j ? -.39+x*x : -.19);
  }
  ctx.stroke();
}

function ginkgoLeaves(ctx, fx, t, layer) {
  const [count, min, max, speed] = [[22,12,18,44],[18,22,34,82],[6,44,64,129]][layer];
  const gold = fx.golden !== false;
  const colors = !gold ? ['#AFBA79','#CCD897','#C3B467'] : layer === 0 ?
    ['#DCC592','#DEC492','#EFDCAC'] : ['#F2C14E','#E5A93B','#F8DA78'];
  const n = Math.round(count*Math.max(0,Math.min(6,finite(fx.density,1))));
  if (layer !== 1) ctx.filter = layer === 0 ? 'blur(0.8px)' : 'blur(1.6px)';
  for (let i=0; i<n; i++) {
    const id = layer*1000+i, phase = TAU*hash(810,id);
    const size = min + (max-min)*hash(811,id);
    const fall = t*speed*(.78+hash(812,id)*.45);
    const swing = phase+t*(.7+.57*hash(813,id));
    const spin = phase+t*(1.1+hash(814,id));
    const x = wrap(hash(815,id)*2160+fall*finite(fx.wind,.45)+64*Math.sin(swing),2160)-120;
    const y = wrap(hash(816,id)*1320+fall+10*Math.cos(2*swing),1320)-120;
    const avoid = smoothStep(Math.max(Math.abs(x-960)-280,Math.abs(y-400)-220)/140);
    ctx.save(); ctx.translate(x,y);
    ctx.globalAlpha *= [.39,.9,.75][layer]*(layer === 2 ? .06+.94*avoid : 1);
    if (layer === 2) glow(ctx,0,0,size*1.24,'#FFD577',.26);
    ctx.rotate(.83*Math.sin(swing)+.48*Math.cos(spin)+phase);
    ctx.scale(size,size*(.25+.75*Math.abs(Math.cos(spin))));
    leaf(ctx,colors[Math.floor(hash(817,id)*3)],size);
    ctx.restore();
  }
}

function droplets(ctx, fx, t, layer) {
  const x0 = finite(fx.cx,960), y0 = finite(fx.cy,730);
  for (let i=layer; i<28; i+=3) {
    const coffee = i*11%28 < 10; // nearest integer to 35% of 28
    const lifetime = 1.25+.65*hash(901,i);
    const age = wrap(t+lifetime*hash(902,i),lifetime);
    const vx = 940*(hash(903,i)-.5), vy = -440-535*hash(904,i);
    const x = x0+age*vx, y = y0+age*(vy+560*age);
    const r = (2.6+layer*3.4)*(.73+.68*hash(905,i));
    ctx.save(); ctx.translate(x,y); ctx.rotate(Math.atan2(vy+1120*age,vx));
    ctx.scale(1+.00033*Math.hypot(vx,vy+1120*age),1);
    ctx.globalAlpha *= smoothStep(age/.09)*smoothStep((lifetime-age)/.22)*[.58,1,.82][layer];
    if (layer !== 1) ctx.filter = layer ? 'blur(1px)' : 'blur(.5px)';
    const g = ctx.createRadialGradient(-r*.17,-r*.17,0,0,0,r);
    g.addColorStop(0,coffee?'#7935129C':'#D4EDFF14');
    g.addColorStop(.68,coffee?'#50240DD9':'#7091B64A');
    g.addColorStop(.9,coffee?'#E49945B0':'#DCF3FFA8');
    g.addColorStop(1,'#F4FCFF00');
    dot(ctx,0,0,r,g,1);
    const spark = .71+.27*wave(t,.75,i);
    glow(ctx,-.36*r,-.41*r,.85*r,'#DBF3FF',spark*.62);
    dot(ctx,-.36*r,-.41*r,.18*r,'#FFFFFF',spark);
    dot(ctx,.53*r,.34*r,.095*r,'#FFF9E5',.85);
    ctx.restore();
  }
}

function steam(ctx, fx, t, layer) {
  ctx.globalCompositeOperation = 'screen';
  const x0 = finite(fx.cx,960), y0 = finite(fx.cy,770);
  for (let j=0; j<3; j++) {
    const id = layer*3+j, phase = TAU*hash(921,id);
    for (let i=0; i<26; i++) {
      const h = wrap(i/26 + hash(922,id) + t*(.11+.06*hash(923,id)),1);
      const bend = phase+9*h-t*.72;
      const x = x0+(j-1)*38 + (12+56*h)*Math.sin(bend)+22*h*Math.sin(2*bend);
      const y = y0-h*(310+145*hash(924,id));
      const r = (19+13*layer)*(1+1.55*h);
      const a = .047*smoothStep(h/.09)*(1-smoothStep(h))*(.82+.18*Math.sin(bend));
      glow(ctx,x,y,r,layer===0?'#DCEAFF':'#FFF6E8',a);
    }
  }
}

function duskMotes(ctx, fx, t, layer) {
  if (fx.rings === false && layer !== 1) return; /* 2026-12-20：只留细尘，不画大光圈（默认不变） */
  ctx.globalCompositeOperation = 'screen';
  for (let i=0; i<[14,44,9][layer]; i++) {
    const id = layer*100+i, phase = TAU*hash(930,id);
    const x = hash(931,id)*2040-60+36*Math.sin(phase+t*.25);
    const y = 1220-wrap(hash(932,id)*1360+t*(5+layer*10)*(1+hash(933,id)),1360);
    const color = i%4 ? '#FFD691' : '#B6EDFF';
    const r = [52,1.4,9][layer]*(1+1.45*hash(934,id)), pulse = .74+.24*wave(t,.12,phase);
    if (layer === 0) {
      const g = ctx.createRadialGradient(x,y,0,x,y,r);
      for (const [s,a] of [[0,'16'],[.76,'1A'],[.89,'36'],[1,'00']]) g.addColorStop(s,color+a);
      fill(ctx,g,pulse,x-r,y-r,2*r,2*r);
    } else {
      glow(ctx,x,y,r*2.8,color,pulse*(layer===1?.32:.17));
      if (layer === 1) dot(ctx,x,y,r,color,pulse*.76);
    }
  }
}

export function drawCinemaTransition(ctx, old, type, progress) {
  const p = clamp(progress);
  if (p === 1) return;
  ctx.save();
  let mix = smooth(p);
  if (type === 'warm_fade') mix = p < .5 ? 0 : 1;
  if (type === 'light_leak_fade') mix = .5 - .5 * Math.cos(Math.PI * clamp((p - .35) / .30));
  if (type === 'snow_dissolve') mix = smooth((p - .15) / .70);
  if (old && mix < 1) {
    ctx.save();
    ctx.globalAlpha *= 1 - mix;
    ctx.drawImage(old, 0, 0, W, H);
    ctx.restore();
  }
  if (p > 0 && type === 'warm_fade') {
    glow(ctx, 960, 500, 1910, '#FFF4E0', .88 * smooth(2 * Math.min(p, 1 - p)), .39);
    if (p >= .5) {
      const u = smooth(2 * p - 1);
      beam(ctx, -560 + 3040 * u, 780 - 480 * u, 28, 380, '#FFF4E0', .24 * Math.sin(Math.PI * u));
    }
  } else if (p > 0 && type === 'light_leak_fade') {
    const drift = smooth((p - .48) / .52), a = smooth(p / .48) * (1 - drift);
    ctx.globalCompositeOperation = 'screen';
    glow(ctx, 1750 + 920 * drift, 655, 1190, '#FF944D', .62 * a);
    glow(ctx, 100 + 580 * drift, 30, 940, '#FFD27D', .42 * a);
    glow(ctx, 1920 + 450 * drift, 280, 640, '#E85D3F', .28 * a);
    ctx.globalCompositeOperation = 'source-over';
    if (p > .48) filmGrain(ctx, p * 1.55, .015 * smooth((p - .48) / .08) * smooth((1 - p) / .12));
  } else if (p > 0 && type === 'snow_dissolve') {
    fill(ctx, '#D8E8FF', .22 * Math.sin(Math.PI * p));
    ctx.globalAlpha *= smooth(Math.min(p, 1 - p) / .2);
    snow(ctx, p * 1.65);
  }
  ctx.restore();
}

function vignette(ctx, color, alpha) {
  const g = ctx.createRadialGradient(960, 520, 335, 960, 520, 1100);
  g.addColorStop(0, color + '00');
  g.addColorStop(1, color);
  fill(ctx, g, alpha);
}

function dust(ctx, t, count, color, min, max, seed) {
  for (let i = 0; i < count; i++) {
    const phase = TAU * hash(seed, i);
    const x = W * hash(seed + 1, i) + 22 * wave(t, .08, phase);
    const y = wrap(hash(seed + 2, i) * (H + 24) - t * (7 + 13 * hash(seed + 3, i)), H + 24) - 12;
    const r = min + (max - min) * hash(seed + 4, i);
    const a = .34 + .18 * wave(t, .17, phase);
    glow(ctx, x, y, 3 * r, color, a * .42);
    dot(ctx, x, y, r, color, a);
  }
}

function noir(ctx, t) {
  vignette(ctx, '#0A080E', .46);
  ctx.save();
  ctx.translate(960, 540);
  ctx.rotate(-32 * DEG);
  for (let i = -10; i <= 10; i++) fill(ctx, '#FFCF91', .06, -1300, i * 112, 2600, 34);
  ctx.restore();
  dust(ctx, t, 28, '#FFE8C2', 1.2, 2.6, 41);
  filmGrain(ctx, t, .045);
}

function viewfinder(ctx, t) {
  ctx.save();
  ctx.globalAlpha *= .72;
  ctx.strokeStyle = '#FFFFFF';
  ctx.lineWidth = 2.5;
  ctx.beginPath();
  for (const x of [72, W - 72]) for (const y of [72, H - 72]) {
    ctx.moveTo(x + (x === 72 ? 44 : -44), y);
    ctx.lineTo(x, y);
    ctx.lineTo(x, y + (y === 72 ? 44 : -44));
  }
  ctx.stroke();
  ctx.restore();
  ctx.save();
  ctx.globalAlpha *= .48;
  ctx.strokeStyle = '#FFFFFF';
  ctx.lineWidth = 1.5;
  ctx.strokeRect(890, 492, 140, 96);
  ctx.beginPath();
  ctx.moveTo(947, 540); ctx.lineTo(973, 540);
  ctx.moveTo(960, 527); ctx.lineTo(960, 553);
  for (let i = -20; i <= 20; i++) {
    ctx.moveTo(960 + 11 * i, 815);
    ctx.lineTo(960 + 11 * i, 815 - (i % 5 === 0 ? 16 : 6));
  }
  ctx.stroke();
  ctx.restore();
  const pulse = .65 + .35 * wave(t, 1.2);
  glow(ctx, 1680, 111, 17, '#FF4B4B', .56 * pulse);
  dot(ctx, 1680, 111, 5, '#FF4B4B', pulse);
  ctx.font = '500 20px Consolas, monospace';
  ctx.textAlign = 'left';
  ctx.textBaseline = 'middle';
  ctx.fillStyle = '#ffffffcf';
  ctx.fillText('REC / AF', 1697, 111);
}

function waking(ctx, t) {
  if (t >= 1.8) return;
  const haze = .38 * (1 - smooth(t / 1.8));
  ctx.save();
  ctx.filter = 'blur(10px)';
  ctx.globalAlpha *= haze;
  ctx.drawImage(ctx.canvas, 0, 0, W, H);
  ctx.restore();
  glow(ctx, 690, 280, 1650, '#FFF2D7', haze, .25);
  if (t >= .65) return;
  const open = smooth(t / .65);
  for (const side of [1, -1]) {
    ctx.save();
    if (side < 0) { ctx.translate(0, H); ctx.scale(1, -1); }
    const y = 630 - open * 680;
    ctx.filter = 'blur(19px)';
    ctx.fillStyle = '#070607';
    ctx.beginPath();
    ctx.moveTo(-60, -60); ctx.lineTo(-60, y);
    ctx.quadraticCurveTo(960, y - 145 - 340 * open, W + 60, y);
    ctx.lineTo(W + 60, -60);
    ctx.fill();
    ctx.restore();
  }
}

function star(ctx, x, y, r, alpha) {
  glow(ctx, x, y, r * 1.15, '#FFDC96', alpha * .62);
  ctx.save();
  ctx.globalAlpha *= alpha;
  ctx.fillStyle = '#FFFEF9';
  ctx.beginPath();
  for (let i = 0; i < 8; i++) {
    const len = i % 2 ? r * .13 : r;
    ctx.lineTo(x + len * Math.cos(i * TAU / 8), y + len * Math.sin(i * TAU / 8));
  }
  ctx.closePath();
  ctx.fill();
  ctx.restore();
}

function glint(ctx, t) {
  const u = wrap(t, 2.8) / 2.8, a = Math.sin(u * Math.PI) ** 6;
  const x = .48 * W + 190 * (u - .5), y = .44 * H + 175 * (u - .5) ** 2;
  star(ctx, x, y, 20 + 36 * a, a);
  for (let i = 0; i < 18; i++) {
    const angle = hash(95, i) * TAU, distance = 18 + hash(96, i) * 95;
    dot(ctx, x + distance * Math.cos(angle), y + distance * Math.sin(angle) * .54,
      .7 + hash(97, i), '#FFF2D3', a * (.6 + .4 * wave(t, .8, angle)));
  }
}

function shallowFocus(ctx) {
  const g = ctx.createLinearGradient(0, 0, 0, H);
  g.addColorStop(0, '#FFE4BC');
  g.addColorStop(.17, '#FFE4BC00');
  g.addColorStop(.83, '#FFE4BC00');
  g.addColorStop(1, '#FFE4BC');
  fill(ctx, g, .14);
}

function sunbeams(ctx, t, name) {
  const sign = name === 'winter_sunlight' ? 1 : -1;
  ctx.globalCompositeOperation = 'screen';
  for (const [i, width] of [280, 122, 350].entries()) {
    beam(ctx, 960 + sign * (760 - 260 * i), 0, sign * 32 + 1.1 * wave(t, .18, i * .27),
      width, '#FFF5DF', [.16, .11, .13][i]);
  }
}

function winterGlow(ctx, t) {
  ctx.globalCompositeOperation = 'screen';
  vignette(ctx, '#FFDFA8', .15 + .03 * wave(t, .09));
  dust(ctx, t, 24, '#FFE0AE', 1.2, 2.6, 53);
}

function lamp(ctx, t) {
  glow(ctx, 1690, 148, 830, '#FFBD6B', .18);
  for (let i = 0; i < 22; i++) {
    const x = (i % 2 ? W : 0) + (i % 2 ? -1 : 1) * hash(64, i) * 445;
    glow(ctx, x, H * hash(65, i), 14 + hash(66, i) * 22,
      ['#FFDE96', '#FFB87F', '#BDDEFF'][i % 3], .115 + .035 * wave(t, .09, i), .62);
  }
}

function tv(ctx, t) {
  const pulse = .03 * wave(t, .45);
  ctx.globalCompositeOperation = 'screen';
  glow(ctx, 45, 485, 1140, '#9EC8FF', .12 + pulse);
  glow(ctx, 220, 955, 1070, '#FFB7DC', .12 - pulse);
}

function moonlight(ctx, t) {
  ctx.globalCompositeOperation = 'screen';
  beam(ctx, 1540, 0, 32, 1020, '#BBD6FF', .14);
  dust(ctx, t, 18, '#D5E7FF', .9, 1.7, 82);
}

const painters = new Map();
function register(names, paint) {
  for (const name of names.split(' ')) painters.set(name, paint);
}
register('noir_film_grain', noir);
register('camera_viewfinder_overlay', viewfinder);
register('vignette_pulse', (ctx, t) => vignette(ctx, '#100F19', .26 + .05 * wave(t, .28)));
register('waking_blur_clear', waking);
register('ring_glint_sparkle', glint);
register('shallow_dof', shallowFocus);
register('soft_sunbeam morning_sunbeams winter_sunlight', sunbeams);
register('warm_winter_glow warm_afternoon_light warm_indoor_glow', winterGlow);
register('soft_fabric_particles golden_dust_particles', (ctx, t) => dust(ctx, t, 36, '#FFE5AE', 1.4, 3.4, 73));
register('warm_lamp_glow warm_bokeh', lamp);
register('tv_soft_glow', tv);
function outsideSnow(ctx, t) { snow(ctx, t, true); }
register('snowfall_outside snow_moonlight', outsideSnow);

function effectNames(fx) {
  return (Array.isArray(fx) ? fx : String(fx).split(',')).map(name => String(name).trim());
}

export function drawCgFx(ctx, fx, elapsed) {
  paintCg(ctx, effectNames(fx), elapsed);
  for (const f of Array.isArray(fx) ? fx : typeof fx === 'string' ? fx.split(',') : [fx]) {
    if (f) drawParticles(ctx,typeof f === 'string' ? f.trim() : f,elapsed);
  }
}

function paintCg(ctx, names, elapsed, particleTime = elapsed) {
  const done = new Set();
  for (const name of names) {
    const paint = painters.get(name);
    if (!paint || done.has(paint)) continue;
    done.add(paint);
    ctx.save();
    const t = paint === waking || paint === viewfinder ? elapsed : particleTime;
    paint(ctx, t, name);
    if (paint === outsideSnow && names.includes('snow_moonlight')) moonlight(ctx, t);
    ctx.restore();
  }
}

// Explicit keyframes win. A pan without its own zoom needs overscan to keep the frame filled.
export function drawCinemaCg(ctx, image, cg, cover, elapsed, progress, x, y, zoom, particleTime = elapsed) {
  const names = effectNames(cg.fx), u = smooth(progress);
  const panRight = names.includes('slow_pan_right') && !Number.isFinite(cg.panX0);
  const panUp = names.includes('slow_pan_up') && !Number.isFinite(cg.panY0);
  if (!Number.isFinite(cg.z0)) {
    if (names.includes('slow_zoom_in') || names.includes('slow_push_in')) {
      zoom = Math.max(1 + .045 * u, 1 + Math.abs(x) / (W / 2), 1 + Math.abs(y) / (H / 2));
    }
  }
  if (panRight || panUp) zoom = Math.max(zoom, 1.055);
  // Use the guaranteed margin. A changing zoom must not reverse the pan.
  if (panRight) x = (.5 - u) * W * .055 * .8;
  if (panUp) y = (u - .5) * H * .055 * .8;
  cover(ctx, image, x, y, W, H, zoom);
  paintCg(ctx, names, elapsed, particleTime);
}


// Paint in the producer sprite's coordinate system so flips and stage motion carry the cloth.
export function drawProducerScarf(ctx, rect, acc = {}, member = {}) {
  const back = [acc, member].some(m => m?.back || m?.backView || m?.isBackView ||
    [m?.facing, m?.view, m?.side, m?.pose, m?.silhouetteView].includes('back'));
  const dim = member?.dim || acc.dim;
  const cx = rect.x + rect.w * .485, neckY = rect.y + rect.h * .178, neckW = rect.w * .255;
  const dark = dim ? '#353A43' : '#4A515D', cream = dim ? '#ABA8A3' : '#ECE6DC';
  const X = u => cx + u * neckW, Y = v => neckY + v * rect.h;
  ctx.save();
  ctx.filter = 'none';
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';

  // Clip the check, fine diagonal twill and rounded fold shading to one cloth panel.
  function cloth(x, y, w, h, step) {
    ctx.save();
    ctx.shadowColor = '#080B14A6';
    ctx.shadowBlur = neckW * .045;
    ctx.shadowOffsetY = neckW * .022;
    ctx.fillStyle = dark;
    ctx.fill();
    ctx.restore();
    ctx.save();
    ctx.clip();
    for (let i = 0; i * step < w; i++) {
      for (let j = 0; j * step < h; j++) {
        if ((i + j) % 2 === 0) fill(ctx, cream, .94, x + i * step, y + j * step, step, step);
      }
      fill(ctx, '#A9A098', .34, x + (i + .28) * step, y, .1 * step, h);
    }
    ctx.beginPath();
    for (let d = 0; d < w + h; d += neckW * .018) {
      const left = Math.max(0, d - h), right = Math.min(w, d);
      ctx.moveTo(x + left, y + d - left);
      ctx.lineTo(x + right, y + d - right);
    }
    ctx.strokeStyle = '#FFF7DE21';
    ctx.lineWidth = neckW * .005;
    ctx.stroke();
    const shade = ctx.createLinearGradient(x, y, x + w, y);
    shade.addColorStop(0, '#12162299');
    shade.addColorStop(.28, '#FFFFFF15');
    shade.addColorStop(.57, '#13152133');
    shade.addColorStop(.8, '#FFF3CE18');
    shade.addColorStop(1, '#17192399');
    fill(ctx, shade, 1, x, y, w, h);
    ctx.restore();
  }

  function tail(side, length) {
    const u = side * .22, y = Y(length);
    ctx.beginPath();
    ctx.moveTo(X(side * .03), Y(.02));
    ctx.bezierCurveTo(X(u - .26), Y(.05), X(u - .13), y - neckW * .24, X(u - .19), y);
    ctx.quadraticCurveTo(X(u), y + neckW * .033, X(u + .19), y);
    ctx.bezierCurveTo(X(u + .16), y - neckW * .32, X(u + .26), Y(.055), X(side * .30), Y(.01));
    ctx.closePath();
    cloth(X(u - .27), Y(.01), neckW * .54, y - Y(.01) + neckW * .03, neckW * .156);
    ctx.lineWidth = neckW * .009;
    for (let i = 0; i < 19; i++) {
      const x = X(u - .18 + .02 * i), fringe = neckW * (.058 + .042 * hash(27, i));
      ctx.strokeStyle = i % 5 < 3 ? dark : cream;
      ctx.beginPath();
      ctx.moveTo(x, y);
      ctx.quadraticCurveTo(x, y + fringe * .6, x + side * neckW * .012, y + fringe);
      ctx.stroke();
    }
  }

  if (!back) {
    tail(-1, .29 - .178);
    tail(1, .34 - .178);
  }
  ctx.beginPath();
  ctx.moveTo(X(-.53), Y(.006));
  ctx.bezierCurveTo(X(-.52), Y(-.034), X(-.28), Y(-.003), X(.04), Y(back ? -.008 : .005));
  ctx.bezierCurveTo(X(.30), Y(0), X(.56), Y(-.036), X(.55), Y(.009));
  ctx.bezierCurveTo(X(.65), Y(.047), X(.29), Y(.042), X(.03), Y(back ? .042 : .058));
  ctx.bezierCurveTo(X(-.24), Y(.055), X(-.65), Y(.036), X(-.53), Y(.006));
  ctx.closePath();
  cloth(X(-.65), Y(-.036), neckW * 1.3, rect.h * .096, neckW * .19);
  ctx.beginPath();
  ctx.moveTo(X(-.51), Y(.016));
  ctx.quadraticCurveTo(X(-.08), Y(back ? .043 : .066), X(.51), Y(.008));
  ctx.strokeStyle = '#1E23364D';
  ctx.lineWidth = neckW * .03;
  ctx.stroke();
  ctx.restore();
}

function hologram(ctx, x, y, width, height, t) {
  ctx.save();
  ctx.beginPath();
  ctx.rect(x, y, width, height);
  ctx.clip();
  ctx.globalCompositeOperation = 'screen';
  const span = width + .4 * height, sweep = wrap(t / 2.7, 1) * 1.65 - .32;
  const origin = x - .2 * height + span * sweep, band = .26 * span;
  const g = ctx.createLinearGradient(origin - band, y, origin + band, y + .8 * band);
  g.addColorStop(0, '#84FCFF00');
  g.addColorStop(.31, '#84FCFF');
  g.addColorStop(.51, '#FFAEF6');
  g.addColorStop(.7, '#FFE68A');
  g.addColorStop(1, '#FFE68A00');
  fill(ctx, g, .38, x, y, width, height);
  for (let i = 0; i < 4; i++) {
    const a = .5 + .5 * wave(t, .66, i * 1.7);
    star(ctx, x + width * (.1 + .8 * hash(121, i)), y + height * (.1 + .8 * hash(123, i)),
      4 + 9 * a, .3 + .7 * a);
  }
  ctx.restore();
}

export function drawItemPopup(ctx, image, item, local, duration) {
  if (local < 0 || local >= duration) return;
  const fadeIn = Number(item.fadeIn ?? .35), fadeOut = Number(item.fadeOut ?? .35);
  const alpha = (fadeIn > 0 ? smooth(local / fadeIn) : 1)
    * (fadeOut > 0 ? smooth((duration - local) / fadeOut) : 1);
  if (!alpha) return;

  const width = Math.max(92, Number(item.width) || 520), border = 14;
  const iw = width - 2 * border, ih = iw * image.height / image.width;
  const height = ih + 2 * border + (item.caption ? 48 : 0);
  const cx = item.position === 'right' ? 1430 : 960;
  const angle = (-.2 + 2 * wave(local, .13)) * DEG;
  // Reserve the worst rotated extent for the entire shot so tall cards never pump in size.
  const tilt = Math.sin(2.2 * DEG);
  const fit = Math.min(1, 728 / (height + width * tilt), 2 * (W - cx - 32) / (width + height * tilt));
  const paper = item.fx === 'paper_unfold_fade', open = paper ? smooth(local / .45) : 1;
  const x = -width / 2, y = -height / 2;
  ctx.save();
  ctx.beginPath();
  ctx.rect(0, 0, W, 780);
  ctx.clip();
  ctx.globalAlpha *= alpha;
  ctx.translate(cx, 390);
  ctx.rotate(angle);
  ctx.scale(fit, fit * (.84 + .16 * open));
  ctx.save();
  ctx.shadowBlur = 12 + open * 10;
  ctx.shadowOffsetY = 4 + open * 5;
  ctx.shadowColor = '#261C2359';
  ctx.beginPath();
  ctx.roundRect(x, y, width, height, 11);
  ctx.fillStyle = paper ? '#FFF5E2' : '#FFFEFA';
  ctx.fill();
  ctx.restore();
  ctx.drawImage(image, x + border, y + border, iw, ih);
  if (item.fx === 'hologram_shimmer') hologram(ctx, x + border, y + border, iw, ih, local);
  if (paper) {
    const edge = ctx.createLinearGradient(x, 0, -x, 0);
    edge.addColorStop(0, '#FFCE85');
    edge.addColorStop(.12, '#FFCE8500');
    edge.addColorStop(.88, '#FFCE8500');
    edge.addColorStop(1, '#FFCE85');
    fill(ctx, edge, .23, x + 3, y + 4, width - 6, height - 8);
  }
  if (item.caption) {
    ctx.fillStyle = '#594432';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.font = '500 24px "Yu Gothic", "Microsoft YaHei", sans-serif';
    ctx.fillText(item.caption, 0, -y - 32, iw);
  }
  ctx.restore();
}

// v2 works entirely in 1920 × 1080 screen coordinates. The card has no
// external stroke/shadow, so its four corners also bound every painted pixel.
export function popupQuad({x, y, w, h}, angleRad = 0) {
  const c = Math.cos(angleRad), s = Math.sin(angleRad);
  return [[-1,-1], [1,-1], [1,1], [-1,1]].map(([i,j]) => ({
    x: x + w/2 + (i*w*c - j*h*s)/2, y: y + h/2 + (i*w*s + j*h*c)/2,
  }));
}

export function rectIntersectionArea(a, b) {
  const width = Math.min(a.x+a.w, b.x+b.w) - Math.max(a.x, b.x);
  const height = Math.min(a.y+a.h, b.y+b.h) - Math.max(a.y, b.y);
  return Math.max(0, width) * Math.max(0, height);
}

export function fitItem(imageSize, spec = {}, safeBottom = 820) {
  const mode = spec.mode ?? 'focus', split = mode === 'split';
  const safeY = Math.min(820, safeBottom);
  if (mode === 'cinematic_cg') return {mode, safeY, cgOnly:true, rect:null, inner:null, quad:[]};
  const iw = imageSize.width ?? imageSize.w, ih = imageSize.height ?? imageSize.h;
  if (!(iw > 0 && ih > 0 && Number.isFinite(iw+ih))) throw new RangeError('ITEM_SOURCE');
  const limit = (value, lo, hi) => Math.min(hi, Math.max(lo, value));
  const maxW = split ? limit(spec.maxW ?? 880, 820, 920) : limit(spec.maxW ?? 1280, 1120, 1420);
  const heightFrac = split ? limit(spec.heightFrac ?? .74, .68, .76) : limit(spec.heightFrac ?? .80, .74, .82);
  const caption = spec.showCaption === true && spec.caption || '';
  const bar = caption ? 48 : 0, maxH = safeY * heightFrac;
  if (!(maxH > bar)) throw new RangeError('ITEM_SAFE');
  const scale = Math.min(maxW/iw, (maxH-bar)/ih);
  const w = iw*scale, h = ih*scale+bar;
  const tilt = spec.kind === 'object' && spec.tilt === true;
  const angleRad = tilt ? -DEG : 0;
  const half = (w*Math.cos(angleRad)+h*Math.abs(Math.sin(angleRad)))/2;
  // Keep the entire slide on screen, even for a custom centre.
  const cx = split ? limit(spec.cx ?? 1320, 850+half, W-24-half) : W/2;
  const rect = {x:cx-w/2, y:(safeY-h)/2, w, h};
  const inner = {...rect, h:ih*scale};
  return {mode, safeY, rect, inner, caption, tilt, angleRad, scale, cx,
    left:cx-half, quad:popupQuad(rect, angleRad)};
}

// Sample once per frame. No state from an earlier seek or caption is needed.
export function sampleItem(layout, elapsed, totalDuration, hardCut = false) {
  const split = layout.mode === 'split';
  const enter = hardCut ? 1 : 1 - (1-clamp(elapsed/(split ? .22 : .24)))**3;
  const exit = hardCut ? 1 : smooth((totalDuration-elapsed)/.20);
  const alpha = elapsed >= 0 && elapsed < totalDuration && !layout.cgOnly ? enter*exit : 0;
  const dx = split ? (1-enter)*24 : 0, dy = split ? 0 : (1-enter)*18;
  const shift = r => r && {...r, x:r.x+dx, y:r.y+dy};
  const rect = shift(layout.rect);
  return {...layout, elapsed, totalDuration, alpha, rect, inner:shift(layout.inner),
    quad:rect ? popupQuad(rect, layout.angleRad) : []};
}

const blurBuffers = new WeakMap();
export function drawItemBackdrop(ctx, plan, source) {
  if (plan.mode !== 'focus' || plan.backdropDrawn || !source) return;
  const blur = plan.bgBlurPx ?? 14, pad = Math.ceil(3*blur);
  ctx.save();
  ctx.globalAlpha *= plan.backdropAlpha ?? plan.alpha ?? 1;
  ctx.filter = 'none';
  if (blur > 0) {
    let buffer = blurBuffers.get(ctx);
    if (!buffer) {
      buffer = typeof OffscreenCanvas === 'function' ? new OffscreenCanvas(W,H)
        : globalThis.document?.createElement('canvas');
      if (buffer) blurBuffers.set(ctx, buffer);
    }
    const target = buffer?.getContext?.('2d') ?? ctx;
    if (buffer && (buffer.width !== W || buffer.height !== H)) {
      buffer.width = W; buffer.height = H;
    }
    target.save();
    target.filter = 'blur(' + blur + 'px)';
    target.drawImage(source, -pad, -pad, W+2*pad, H+2*pad);
    target.restore();
    if (target !== ctx) ctx.drawImage(buffer, 0, 0, W, H);
  }
  ctx.fillStyle = plan.dimColor ?? 'rgba(12,14,22,0.42)';
  ctx.fillRect(0, 0, W, H);
  ctx.restore();
}

export function drawPlannedItem(ctx, image, plan, bgCanvasOrImage) {
  if (plan.mode === 'cinematic_cg') return;
  const layout = plan.inner ? plan : {...plan, ...fitItem(image,plan,plan.safeY)};
  const frame = plan.alpha == null
    ? sampleItem(layout, plan.elapsed ?? 1, plan.totalDuration ?? Infinity, plan.hardCut)
    : layout;
  drawItemBackdrop(ctx, frame, bgCanvasOrImage);
  if (!(frame.alpha > 0)) return;
  const {rect, inner, caption, angleRad} = frame;
  ctx.save();
  ctx.globalAlpha *= frame.alpha;
  ctx.translate(rect.x+rect.w/2, rect.y+rect.h/2);
  if (angleRad) ctx.rotate(angleRad);
  ctx.drawImage(image, -rect.w/2, -rect.h/2, inner.w, inner.h);
  if (caption) {
    ctx.fillStyle = '#fffaf1';
    ctx.fillRect(-rect.w/2, rect.h/2-48, rect.w, 48);
    ctx.font = '500 24px "Yu Gothic","Microsoft YaHei",sans-serif';
    ctx.fillStyle = '#594432';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(caption, 0, rect.h/2-24, Math.max(1,rect.w-16));
  }
  ctx.restore();
}

// World-line overlays. Each painter samples only this frame and its event clock.
const nixieOrange = '#FF6A1A';
const ice = '#4EE2FF';
const accentOf = (fx, fallback) => /^#[0-9a-f]{6}$/i.test(fx.accent) ? fx.accent : fallback;
const ramp = (t, duration) => duration > 0 ? smoothStep(t / duration) : 1;
function divergence(value) {
  const s = String(value ?? '');
  return /^\d\.\d{6}$/.test(s) ? s : '0.000000';
}

// The decimal has its own cathode but never rolls. The last digit settles
// before the end so the locked reading survives the cut to white.
export function sampleNixie(fx, t) {
  const value = divergence(fx.value), from = divergence(fx.from);
  const duration = fx.from == null ? 0 : finite(fx.scrambleDur, 1.1);
  return Array.from(value, (target, i) => {
    if (i === 1 || duration <= 0) return {digit:target, locked:true, pulse:0};
    const order = i > 1 ? i - 1 : i;
    const age = t - duration * (.7 + order * .042);
    if (age >= 0) return {digit:target, locked:true, pulse:Math.exp(-age / .08)};
    const tick = Math.floor(t * 36);
    const digit = t < Math.min(.08,duration*.07) ? from[i] : String(Math.floor(hash(843 + i, tick) * 10));
    return {digit, locked:false, pulse:0};
  });
}

// Single-wire numerals, in local tube coordinates. Avoid font-dependent
// double outlines when drawing a subpixel incandescent core.
const filaments = [
  [[0,-56],[40,-56,40,56,0,56],[-40,56,-40,-56,0,-56]],
  [[-22,-32],[3,-55],[3,55]],
  [[-29,-31],[-25,-69,31,-60,29,-25],[28,-6,0,19,-30,54],[31,54]],
  [[-26,-53],[28,-53],[-5,-6],[40,-15,41,56,-2,56],[-17,56,-26,47,-30,35]],
  [[18,55],[18,-55],[-32,21],[32,21]],
  [[27,-53],[-23,-53],[-27,-4],[44,-38,45,59,-1,56],[-17,56,-25,49,-30,36]],
  [[22,-55],[-36,-19,-47,56,0,56],[40,56,39,-10,0,-10],[-18,-10,-29,4,-29,22]],
  [[-30,-53],[31,-53],[-15,55]],
  [[0,-3],[-40,-20,-32,-55,0,-55],[32,-55,40,-20,0,-3],[-43,16,-37,56,0,56],[37,56,43,16,0,-3]],
  [[-22,55],[36,19,47,-56,0,-56],[-40,-56,-39,10,0,10],[18,10,29,-4,29,-22]],
];

function drawTube(ctx, {digit,pulse}, i, t, scale) {
  ctx.save();
  ctx.translate((i - 3.5) * 126, 0);
  // Sockets, pins, blown glass and orthogonal anode screen.
  for (let x = -24; x <= 24; x += 12) {
    fill(ctx,'#090404',1,x-3,66,8,26);
    fill(ctx,'#AD805C',.76,x-2,67,3,22);
  }
  fill(ctx,'#110D0D',1,-49,65,98,14);
  const glass = ctx.createLinearGradient(-51,0,51,0);
  for (const [pos,color] of [[0,'#756257'],[.05,'#26232A'],[.16,'#44363A'],[.34,'#160F12'],[.84,'#241518'],[1,'#796450']])
    glass.addColorStop(pos,color);
  ctx.beginPath();
  ctx.roundRect(-51,-91,102,163,[44,44,13,13]);
  ctx.fillStyle = glass;
  ctx.fill();
  ctx.strokeStyle = '#D2B59191';
  ctx.lineWidth = 1.5;
  ctx.stroke();
  ctx.clip();
  glow(ctx,0,digit === '.' ? 49 : 0,82,'#FF4508',.18 + pulse * .48);
  ctx.beginPath();
  for (let x=-45;x<=45;x+=9) { ctx.moveTo(x,-86); ctx.lineTo(x,72); }
  for (let y=-81;y<=72;y+=9) { ctx.moveTo(-51,y); ctx.lineTo(51,y); }
  ctx.lineWidth = 1;
  ctx.strokeStyle = '#D59B6940';
  ctx.stroke();
  ctx.beginPath();
  ctx.moveTo(-43,38);
  ctx.bezierCurveTo(-46,-36,-51,-79,-9,-83);
  ctx.strokeStyle = '#FFF5DE75';
  ctx.lineWidth = 3;
  ctx.stroke();
  fill(ctx,'#FFF9E420',1,38,-48,5,89);
  ctx.globalAlpha *= .956 + .024 * wave(t,47,i) + .02 * hash(i,Math.floor(t*53));
  ctx.beginPath();
  if (digit === '.') ctx.arc(0,49,4,0,TAU);
  else {
    const [start,...segments] = filaments[digit];
    ctx.moveTo(...start);
    for (const seg of segments) {
      if (seg.length === 2) ctx.lineTo(...seg);
      else ctx.bezierCurveTo(...seg);
    }
  }
  ctx.lineCap = ctx.lineJoin = 'round';
  for (const [color,width,blur] of [['#BA2309',10,22],['#FF6B1A',6,10],['#FFF3D6',2,3]]) {
    ctx.strokeStyle = ctx.shadowColor = color;
    ctx.shadowBlur = blur * scale;
    ctx.lineWidth = width + 2 * pulse;
    ctx.stroke();
    if (digit === '.') { ctx.fillStyle = color; ctx.fill(); }
  }
  ctx.restore();
}

function meter(ctx, fx, t, dur, {embedded = false}) {
  const corner = !embedded && fx.mode !== 'center';
  const scale = corner ? .42 : 1, accent = accentOf(fx,nixieOrange);
  const alpha = Math.min(ramp(t,finite(fx.fadeIn,.30)),ramp(dur-t,finite(fx.fadeOut,.40)));
  if (!alpha) return;
  ctx.save();
  ctx.globalAlpha *= alpha;
  ctx.translate(corner ? 1630 : 960, corner ? 88 : embedded ? 460 : 440);
  ctx.scale(scale,scale);
  const brass = ctx.createLinearGradient(0,-98,0,98);
  for (const [pos,color] of [[0,'#936645'],[.05,'#201816'],[.79,'#0C090A'],[.90,'#543526'],[1,'#181113']])
    brass.addColorStop(pos,color);
  ctx.beginPath();
  ctx.roundRect(-520,-98,1040,196,22);
  ctx.fillStyle = brass;
  ctx.shadowColor = '#060307CC';
  ctx.shadowBlur = 24 * scale;
  ctx.fill();
  ctx.strokeStyle = ctx.shadowColor = accent;
  ctx.shadowBlur = 12 * scale;
  ctx.lineWidth = 2;
  ctx.stroke();
  ctx.shadowBlur = 0;
  for (const x of [-506,506]) for (const y of [-80,80]) dot(ctx,x,y,4,'#C09261',.8);
  sampleNixie(fx,t).forEach((tube,i)=>drawTube(ctx,tube,i,t,scale));
  if (fx.label) {
    ctx.font = (corner ? 'bold 42px' : 'bold 30px') + ' monospace';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillStyle = accent;
    ctx.shadowColor = '#100800';
    ctx.shadowBlur = 6;
    ctx.fillText(String(fx.label),0,140,1000);
  }
  ctx.restore();
}


// Reuse storage, never pixels from a previous frame. Pack both channels
// into a small strip, multiply out the unwanted channels, then recombine.
const stripBuffers = new WeakMap();
function dispersion(ctx, source, t, amount) {
  if (!source || amount <= 0) return;
  let tile = stripBuffers.get(ctx);
  if (!tile) {
    tile = typeof OffscreenCanvas === 'function' ? new OffscreenCanvas(W,96) : document.createElement('canvas');
    tile.width = W;
    tile.height = 96;
    stripBuffers.set(ctx,tile);
  }
  const pen = tile.getContext('2d'), tick = Math.floor(t*41);
  const sx = source.width/W, sy = source.height/H;
  for (let i=0;i<7;i++) {
    const y = Math.floor((i + .84*hash(522+i,tick)) * (H-48)/7);
    const h = 5 + Math.floor(hash(212+i,tick)*43);
    const dx = 16 * amount * (i%2 ? -1 : 1);
    pen.save();
    pen.clearRect(0,0,W,96);
    for (const row of [0,1]) {
      pen.drawImage(source,0,y*sy,W*sx,h*sy,row ? dx : -dx,row*48,W,h);
    }
    pen.globalCompositeOperation = 'multiply';
    fill(pen,'#FF0000',1,0,0,W,h);
    fill(pen,'#00FFFF',1,0,48,W,h);
    pen.globalCompositeOperation = 'screen';
    pen.drawImage(tile,0,48,W,h,0,0,W,h);
    pen.restore();
    ctx.save();
    ctx.globalAlpha *= .86 * clamp(amount);
    ctx.drawImage(tile,0,0,W,h,0,y,W,h);
    ctx.restore();
  }
}

function worldLines(ctx,t,accent) {
  ctx.save();
  ctx.translate(960,500);
  ctx.globalCompositeOperation = 'screen';
  glow(ctx,0,0,490,accent,.32);
  for (let i=0;i<116;i++) {
    const x = W*(hash(297,i)-.5), y = H*hash(298,i)-500;
    dot(ctx,x,y,.55+hash(299,i),'#D7F5FF',.45+.25*wave(t,2.4,i));
  }
  for (let i=0;i<44;i++) {
    const a = TAU * (i + hash(202,i))/44;
    const p = 1 - wrap(hash(203,i) + t*(1.4+hash(204,i)),1);
    const r = 18 + 1180*p*p, tail = r + 62 + 490*p;
    const color = [accent,'#E9FAFF','#91CBFF','#BEF6FF','#5CE626','#A9D7FF','#FFFFFF','#72DFFF','#FF642A'][i%9];
    ctx.save();
    ctx.rotate(a);
    const g = ctx.createLinearGradient(r,0,tail,0);
    g.addColorStop(0,color);
    g.addColorStop(1,color+'00');
    ctx.strokeStyle = g;
    ctx.lineWidth = .7 + 2*p;
    ctx.beginPath();
    ctx.moveTo(r,0);
    ctx.quadraticCurveTo(r+86,0,tail,32*wave(t,1.2,i));
    ctx.stroke();
    dot(ctx,r,0,1+2*p,color,.95);
    ctx.restore();
  }
  for (let i=0;i<3;i++) {
    const p = 1-wrap(t*1.25+i/3,1), r = 100 + 950*p;
    ctx.save();
    ctx.rotate(t*2+i);
    ctx.strokeStyle = ctx.shadowColor = accent;
    ctx.shadowBlur = 16;
    ctx.globalAlpha *= .75*Math.sin(Math.PI*p);
    ctx.lineWidth = 1+3*p;
    ctx.beginPath();
    ctx.ellipse(0,0,r,r*(.60+.12*wave(t,1,i)),0,0,TAU);
    ctx.stroke();
    ctx.restore();
  }
  ctx.restore();
}

function readingSteiner(ctx,fx,t,dur,{canvas}) {
  const u = t/dur, strength = Math.max(0,finite(fx.intensity,1));
  if (!strength) return;
  const accent = accentOf(fx,ice);
  ctx.globalAlpha *= clamp(strength);
  if (u < .22) {
    const p = u/.22, d = 14*(1-p)**2*clamp(strength);
    if (canvas) {
      ctx.save();
      ctx.translate(d*wave(t,27),d*Math.cos(TAU*27*t));
      ctx.drawImage(canvas,-d,-d,W+2*d,H+2*d);
      ctx.restore();
    }
    ctx.save();
    ctx.globalCompositeOperation = 'difference';
    fill(ctx,'rgba(215,240,255,1)',.86*(1-p)**2);
    ctx.restore();
    dispersion(ctx,canvas,t,clamp(strength)*(1-p*.8));
    vignette(ctx,'#001822',.8);
    fill(ctx,'#020A18',.78*smoothStep((p-.56)/.44));
    return;
  }
  const elapsed = t-.22*dur, span = .5*dur;
  // Carry the collapsing sky under the rising flash, then reveal the stage.
  const reveal = smoothStep((u-.72)/.08);
  if (u < .80) {
    ctx.save();
    ctx.globalAlpha *= 1-reveal;
    fill(ctx,'#020A18',.78+.14*Math.sin(Math.PI*clamp(elapsed/span)));
    worldLines(ctx,elapsed,accent);
    if (fx.showMeter !== false) {
      const sRatio = clamp(finite(fx.scrambleRatio, 1), .15, 1);
      meter(ctx,{from:fx.from ?? '1.130426',value:fx.to ?? '0.571024',
        label:fx.label ?? '',scrambleDur:span*sRatio,accent,fadeIn:span*.13,fadeOut:0},elapsed,span,{embedded:true});
    }
    ctx.restore();
  }
  if (u >= .72) {
    const flash = reveal*(1-smoothStep((u-.8)/.2));
    dispersion(ctx,canvas,t,.45*clamp((dur-t)/.15)*clamp(strength));
    const light = ctx.createRadialGradient(960,500,0,960,500,1120);
    light.addColorStop(0,'#FFF7DD');
    light.addColorStop(.66,'#F3FCFF');
    light.addColorStop(1,'#C7EBFF');
    fill(ctx,light,.82*flash);
  }
}

function timeLeap(ctx,fx,t,dur,{canvas}) {
  const u = t/dur, a = ramp(u,.16)*(1-ramp(u-.80,.12));
  if (a > 0) {
    ctx.save();
    ctx.globalAlpha *= a;
    if (canvas) {
      ctx.save();
      ctx.globalAlpha *= .19;
      for (let k=1;k<=5;k++) {
        const s = .018*k*a;
        ctx.drawImage(canvas,-960*s,-500*s,W*(1+s),H*(1+s));
      }
      ctx.restore();
    }
    fill(ctx,'#091A26',.72);
    const shade = ctx.createRadialGradient(960,500,0,960,500,1110-620*clamp(u*2));
    shade.addColorStop(0,'#08142000');
    shade.addColorStop(1,'#01040CF0');
    fill(ctx,shade,.87);
    ctx.translate(960,500);
    ctx.globalCompositeOperation = 'screen';
    glow(ctx,0,0,310,'#B6E6FA',.51);
    for (let i=0;i<24;i++) {
      const p = wrap(i/24+t*.88,1), r = 28+1420*p**3;
      ctx.save();
      ctx.globalAlpha *= Math.sin(Math.PI*p)*(.35+.3*wave(t,2.5,i));
      ctx.strokeStyle = i%3 ? '#B2D9E8' : '#F7FFFF';
      ctx.lineWidth = .8+4*p*p;
      ctx.beginPath();
      ctx.ellipse(0,0,r,r*.66,p*3.4-t*3,0,TAU);
      ctx.stroke();
      ctx.restore();
    }
    for (let i=0;i<60;i++) {
      const p = wrap(hash(541,i)+t*(1.3+hash(543,i)),1), r = 38+1200*p*p;
      ctx.save();
      ctx.rotate(TAU*hash(542,i)-t*2.7+p*.24);
      const g = ctx.createLinearGradient(r*.48,0,r,0);
      g.addColorStop(0,'#BBEEFF00');
      g.addColorStop(1,i%3 ? '#B5EBFF' : '#FFFFFF');
      fill(ctx,g,.85,r*.48,0,r*.52,1+3*p);
      ctx.restore();
    }
    if (fx.clockReverse !== false) {
      ctx.strokeStyle = '#E6FBFF';
      for (let i=0;i<60;i++) {
        const a = TAU*i/60, x = Math.sin(a), y = Math.cos(a);
        const r = i%5 ? 303 : 280;
        ctx.lineWidth = i%5 ? 1 : 4;
        ctx.beginPath();
        ctx.moveTo(x*r,y*r);
        ctx.lineTo(x*317,y*317);
        ctx.stroke();
      }
      for (const [speed,length] of [[2.6,276],[.65,171]]) {
        ctx.save();
        ctx.rotate(-TAU*t*speed);
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(0,38);
        ctx.lineTo(-5,-length*.68);
        ctx.lineTo(0,-length);
        ctx.lineTo(5,-length*.68);
        ctx.closePath();
        ctx.stroke();
        ctx.restore();
      }
      dot(ctx,0,0,9,'#FFFFFF',1);
    }
    ctx.restore();
    if (fx.targetText) {
      ctx.save();
      ctx.globalAlpha *= a*ramp(u-.25,.16);
      ctx.font = 'bold 42px monospace';
      ctx.textAlign = 'center';
      ctx.fillStyle = '#EDFFFF';
      ctx.shadowColor = '#001123';
      ctx.shadowBlur = 8;
      ctx.fillText(String(fx.targetText),960,732,670);
      ctx.restore();
    }
  }
  fill(ctx,'#EDFBFF',ramp(u-.75,.13)*(1-ramp(u-.88,.12)));
}

function crtVideo(ctx,fx,t,dur,{canvas,placeTag}) {
  const glitch = clamp(finite(fx.glitch,.38)), tick = Math.floor(t*12);
  if (hash(308,tick) < glitch) {
    for (let i=0;i<3;i++) {
      const id = tick*3+i, y = 110+Math.floor(656*hash(314,id)), h = 4+20*hash(315,id);
      if (canvas) {
        ctx.save();
        ctx.globalAlpha *= .66*glitch;
        ctx.drawImage(canvas,0,y*canvas.height/H,canvas.width,h*canvas.height/H,
          (hash(316,id)-.5)*78*glitch,y,W,h);
        ctx.restore();
      }
      fill(ctx,'#A9EADA',.12*glitch,0,y,W,h);
      for (let j=0;j<152;j++) {
        const n = id*152+j;
        fill(ctx,j%4 ? '#DDFFF7' : '#081F25',glitch*hash(311,n),
          W*hash(312,n),y+h*hash(313,n),2+hash(310,n)*24,2);
      }
    }
  }
  ctx.fillStyle = 'rgba(0,0,0,0.16)';
  for (let y=0;y<H;y+=3) ctx.fillRect(0,y,W,1);
  vignette(ctx,'#00161A',.42);
  if (fx.showHud === false) return;
  const place = typeof placeTag === 'string' ? placeTag : placeTag?.text;
  ctx.font = '600 30px "Microsoft YaHei","Yu Gothic",sans-serif';
  const x = place ? 180+ctx.measureText(place).width : 50;
  const width = Math.min(550,1380-x);
  if (width < 330) return;
  ctx.textBaseline = 'middle';
  ctx.textAlign = 'left';
  ctx.shadowBlur = 5;
  ctx.shadowColor = '#001D20';
  dot(ctx,x,43,9,'#FF3548',wrap(t,1)<.58 ? 1 : .18);
  ctx.font = 'bold 29px monospace';
  ctx.fillStyle = '#D1FFF0';
  ctx.fillText('REC  '+(fx.timestamp ?? '2041/08/14 00:30:12'),x+22,44,width-22);
  ctx.font = '22px monospace';
  ctx.fillStyle = '#ACF6DB';
  ctx.fillText(fx.tag ?? 'ENCRYPTED // 15 YEARS LATER',x-8,77,width);
}

function sirenBlinds(ctx,fx,t) {
  ctx.globalCompositeOperation = 'screen';
  const pulse = wave(t,1.8);
  for (const side of [-1,1]) {
    const color = side < 0 ? '#FF2A44' : '#1E88FF';
    const power = ((1-side*pulse)/2)**2;
    const x = side < 0 ? 0 : W;
    const g = ctx.createRadialGradient(x,320,0,x,320,790);
    g.addColorStop(0,color);
    g.addColorStop(1,color+'00');
    ctx.save();
    ctx.beginPath();
    ctx.rect(0,0,W,810);
    ctx.clip();
    fill(ctx,g,.18*power,0,0,W,810);
    ctx.beginPath();
    for (let y=-320;y<1150;y+=71) {
      ctx.moveTo(0,y);
      ctx.lineTo(W,y-290);
      ctx.lineTo(W,y-265);
      ctx.lineTo(0,y+25);
      ctx.closePath();
    }
    ctx.clip();
    fill(ctx,g,.16*power,0,0,W,810);
    ctx.restore();
  }
}

function heatHaze(ctx,fx,t) {
  ctx.globalCompositeOperation = 'screen';
  glow(ctx,1260,-290,1140,'#FFE09B',.32+.02*wave(t,.43));
  for (let i=0;i<22;i++) {
    const p = wrap(hash(721,i)+t*(.06+.05*hash(722,i)),1);
    const x = W*hash(723,i)+21*wave(t,.28,i);
    glow(ctx,x,740-710*p,12+52*hash(724,i),'#FFDE88',.115*Math.sin(Math.PI*p)**2,.21);
  }
}

const worldlinePainters = new Map([
  ['reading_steiner', [readingSteiner,2.4]], ['nixie_meter', [meter]],
  ['time_leap', [timeLeap,2.8]], ['crt_video', [crtVideo]],
  ['siren_blinds', [sirenBlinds]], ['heat_haze', [heatHaze]],
]);

export function isSteinsFx(type) {
  return worldlinePainters.has(type);
}

// Stage folds line starts into at and passes the owning line/scene end.
// Only unbounded effects inherit that end. Timed events can span lines.
export function drawSteinsFx(ctx, sceneTime, effects, opts = {}) {
  for (const input of Array.isArray(effects) ? effects : [effects]) {
    const fx = typeof input === 'string' ? {type:input} : input;
    const entry = worldlinePainters.get(fx?.type);
    if (!entry) continue;
    const [paint,defaultDur] = entry;
    const start = finite(fx.at,0);
    const end = fx.scopeEnd ?? opts.duration ?? Infinity;
    const dur = fx.dur == null ? defaultDur ?? (end-start) : finite(fx.dur,0);
    const t = sceneTime-start;
    if (dur <= 0 || t < -1e-12 || t >= dur-1e-12) continue;
    ctx.save();
    ctx.filter = 'none';
    paint(ctx,fx,Math.max(0,t),dur,{canvas:ctx.canvas,...opts});
    ctx.restore();
  }
}

/* ---- phoneUi（2026-12-21，默认不启用）：line.phoneUi={kind,...} 在舞台之上、字幕之下画手机界面。
   kind: lock | incoming | declined | editor | vm。时间全部由句内秒数决定，逐帧可复现。 */
const PUI_FONT = '"Microsoft YaHei UI","Microsoft YaHei",sans-serif';
const puiEase = u => { const v = clamp(u); return 1 - (1 - v) ** 3; };
const puiClock = s => `${Math.floor(s / 60)}:${String(Math.floor(s % 60 + 1e-6)).padStart(2, '0')}`;
function puiText(ctx, text, x, y, size, color, align = 'center', weight = 400) {
  ctx.font = `${weight} ${size}px ${PUI_FONT}`; ctx.textAlign = align; ctx.textBaseline = 'middle'; ctx.fillStyle = color; ctx.fillText(text, x, y);
}
function puiBox(ctx, x, y, w, h, r, color) { ctx.beginPath(); ctx.roundRect(x, y, w, h, r); ctx.fillStyle = color; ctx.fill(); }
function puiHandset(ctx, x, y, s, rot) {
  ctx.save(); ctx.translate(x, y); ctx.rotate(rot); ctx.fillStyle = '#fff'; ctx.beginPath();
  ctx.moveTo(-s, s * .18); ctx.quadraticCurveTo(0, -s * .78, s, s * .18); ctx.lineTo(s * .86, s * .5); ctx.quadraticCurveTo(s * .6, s * .5, s * .46, s * .16);
  ctx.quadraticCurveTo(0, -s * .12, -s * .46, s * .16); ctx.quadraticCurveTo(-s * .6, s * .5, -s * .86, s * .5); ctx.closePath(); ctx.fill(); ctx.restore();
}
function puiWave(ctx, x, y, w, h, n, seed, done, on, off) {
  const step = w / n;
  for (let i = 0; i < n; i++) {
    const env = .35 + .65 * Math.abs(Math.sin(i * .23 + seed) * Math.sin(i * .071 + seed * 2));
    const a = h * (.08 + .92 * env * (.35 + .65 * hash(seed + 7, i)));
    ctx.fillStyle = i / n < done ? on : off; ctx.beginPath(); ctx.roundRect(x + i * step + step * .22, y - a / 2, step * .56, a, step * .28); ctx.fill();
  }
}
function puiNotice(ctx, x, y, w, n, t) {
  const k = puiEase((t - (n.at || 0)) / .35); if (k <= 0) return 0;
  ctx.save(); ctx.globalAlpha *= k; ctx.translate(0, (1 - k) * -18);
  puiBox(ctx, x, y, w, 104, 20, 'rgba(236,240,252,.93)');
  puiBox(ctx, x + 18, y + 20, 40, 40, 11, n.color || '#4ac06a');
  if (n.icon === 'mail') { ctx.strokeStyle = '#fff'; ctx.lineWidth = 3.4; for (const dx of [-8, 8]) { ctx.beginPath(); ctx.arc(x + 38 + dx, y + 38, 6, 0, 7); ctx.stroke(); } ctx.beginPath(); ctx.moveTo(x + 30, y + 44); ctx.lineTo(x + 46, y + 44); ctx.stroke(); }
  else puiHandset(ctx, x + 38, y + 40, 13, -.75);
  puiText(ctx, n.title, x + 72, y + 34, 23, '#1b2130', 'left', 700); puiText(ctx, n.time || '', x + w - 18, y + 34, 17, '#6d7486', 'right');
  puiText(ctx, n.text, x + 72, y + 70, 21, '#333a4c', 'left'); ctx.restore(); return k;
}
export function drawPhoneUi(ctx, ui, t, dur) {
  if (!ui?.kind || t < 0) return;
  if (ui.next && t >= ui.nextAt) return drawPhoneUi(ctx, ui.next, t - ui.nextAt, dur - ui.nextAt);
  let a = 1; if (ui.enter) a *= puiEase(t / .32); if (ui.exit) a *= puiEase((dur - t) / .28); if (a <= 0) return;
  ctx.save(); ctx.filter = 'none'; ctx.shadowColor = 'transparent'; ctx.globalAlpha = 1;
  if (ui.dim) { ctx.fillStyle = `rgba(5,7,14,${ui.dim * (ui.enter || ui.exit ? a : 1)})`; ctx.fillRect(0, 0, W, 1080); }
  ctx.globalAlpha = a;
  if (ui.kind === 'vm') {                                             // 黑场里的语音留言：只有一条细进度
    const s = ui.a + (ui.b - ui.a) * clamp(t / Math.max(.01, dur)), cx = W / 2, w = 1120, x = cx - w / 2, y = ui.y || 430, k = clamp(s / ui.total);
    puiText(ctx, ui.from || '制作人', cx, y - 168, 40, '#e9edf8', 'center', 500); puiText(ctx, ui.when || '', cx, y - 118, 22, '#7f889d');
    puiWave(ctx, x, y, w, 118, 112, 3, k, '#dfe7fb', 'rgba(150,162,190,.26)');
    puiBox(ctx, x, y + 92, w, 4, 2, 'rgba(150,162,190,.26)'); puiBox(ctx, x, y + 92, Math.max(4, w * k), 4, 2, '#dfe7fb');
    ctx.beginPath(); ctx.arc(x + w * k, y + 94, 9, 0, 7); ctx.fillStyle = '#fff'; ctx.fill();
    puiText(ctx, puiClock(s), x, y + 132, 25, '#e9edf8', 'left'); puiText(ctx, puiClock(ui.total), x + w, y + 132, 25, '#7f889d', 'right');
    ctx.restore(); return;
  }
  const editor = ui.kind === 'editor', pw = editor ? 700 : 400, ph = editor ? 806 : 792, cx = ui.cx || (editor ? 1290 : 1400);
  let x = cx - pw / 2, y = 34 + (ui.enter ? (1 - puiEase(t / .32)) * 46 : 0), vib = 0;
  if (ui.vib) { const q = t - ui.vib[0]; if (q >= 0 && t < ui.vib[1] && q % 1.2 < .8) vib = 1; }
  if (vib) { ctx.translate(cx, 430); ctx.rotate(.006 * Math.sin(t * 173)); ctx.translate(-cx + 3.2 * Math.sin(t * 211), -430); }
  ctx.save(); ctx.shadowColor = 'rgba(0,0,0,.6)'; ctx.shadowBlur = 46; ctx.shadowOffsetY = 14; puiBox(ctx, x - 11, y - 11, pw + 22, ph + 22, 58, '#090b11'); ctx.restore();
  ctx.save(); ctx.beginPath(); ctx.roundRect(x, y, pw, ph, 48); ctx.clip();
  const g = ctx.createLinearGradient(0, y, 0, y + ph); g.addColorStop(0, editor ? '#12151f' : '#202b4a'); g.addColorStop(1, editor ? '#0b0d15' : '#0b1020'); ctx.fillStyle = g; ctx.fillRect(x, y, pw, ph);
  if (!editor) { puiText(ctx, ui.time || '23:47', x + 46, y + 31, 19, '#dfe5f6', 'left', 600); puiBox(ctx, x + pw - 74, y + 23, 30, 15, 4, 'rgba(223,229,246,.45)'); puiBox(ctx, x + pw - 72, y + 25, 17, 11, 2, '#dfe5f6'); puiBox(ctx, cx - 46, y + 18, 92, 25, 13, '#05070c'); }
  if (ui.kind === 'lock' || ui.kind === 'declined') {
    puiText(ctx, ui.time || '23:47', cx, y + 158, 96, '#f3f6ff', 'center', 300);
    (ui.notices || []).forEach((n, i) => puiNotice(ctx, x + 18, y + 262 + i * 118, pw - 36, n, t));
    if (ui.kind === 'declined') { const k = clamp((.95 - t) / .25); if (k > 0) { ctx.globalAlpha = a * k; ctx.fillStyle = '#0c1122'; ctx.fillRect(x, y, pw, ph); puiText(ctx, '通话已拒接', cx, y + 360, 34, '#f1b4b8', 'center', 500); } }
  } else if (ui.kind === 'incoming') {
    puiText(ctx, '来电', cx, y + 112, 23, '#aeb9d6'); puiText(ctx, ui.name || '制作人', cx, y + 168, (ui.name || '').length > 4 ? 46 : 54, '#fff', 'center', 600);
    const pulse = 1 + (vib ? .035 * Math.sin(t * 9) : 0), ay = y + 356;
    for (const [r, o] of [[128, .06], [104, .1]]) { ctx.beginPath(); ctx.arc(cx, ay, r * pulse, 0, 7); ctx.fillStyle = `rgba(190,205,245,${o})`; ctx.fill(); }
    ctx.save(); ctx.beginPath(); ctx.arc(cx, ay, 80, 0, 7); ctx.fillStyle = ui.tint || '#5d6b8f'; ctx.fill(); ctx.clip(); ctx.fillStyle = 'rgba(240,244,255,.82)'; ctx.beginPath(); ctx.arc(cx, ay - 18, 29, 0, 7); ctx.fill(); ctx.beginPath(); ctx.ellipse(cx, ay + 72, 58, 50, 0, 0, 7); ctx.fill(); ctx.restore();
    const by = y + 652, hit = ui.press, hk = hit ? clamp((t - hit.at) / .28) : 0;
    for (const [btn, bx, col, rot, label] of [['decline', cx - 98, '#e5484d', Math.PI * .0, '拒接'], ['accept', cx + 98, '#34b45f', -.75 - Math.PI * .5, '接听']]) {
      const on = hit?.btn === btn && hk > 0, s = on ? 1 - .12 * Math.sin(Math.PI * hk) : 1;
      if (on) { ctx.beginPath(); ctx.arc(bx, by, 46 + 46 * hk, 0, 7); ctx.fillStyle = `rgba(255,255,255,${.34 * (1 - hk)})`; ctx.fill(); }
      ctx.beginPath(); ctx.arc(bx, by, 46 * s, 0, 7); ctx.fillStyle = col; ctx.fill(); puiHandset(ctx, bx, by + (btn === 'decline' ? 2 : 0), 23 * s, btn === 'decline' ? 0 : -2.35 + Math.PI * .5); puiText(ctx, label, bx, by + 74, 20, '#ccd4ea');
    }
  } else if (editor) {
    puiText(ctx, '留言_制作人（剪辑 ' + (ui.rev || 91) + '）', x + 40, y + 46, 30, '#eef1fa', 'left', 600); puiText(ctx, ui.length || '0:26', x + pw - 40, y + 46, 30, '#9fb4ff', 'right', 600);
    puiWave(ctx, x + 40, y + 112, pw - 80, 62, 74, 3, 1, 'rgba(190,203,240,.75)', '');
    for (const c of [.1, .31, .72]) { ctx.fillStyle = '#ff7a80'; ctx.fillRect(x + 40 + (pw - 80) * c, y + 76, 2.5, 72); }
    (ui.rows || []).forEach((r, i) => {
      const k = puiEase((t - (ui.at || 0) - i * (ui.step ?? .12)) / .25); if (k <= 0) return;
      const ry = y + 166 + i * 56; ctx.save(); ctx.globalAlpha = a * k;
      if (r.k === 'cut') { puiBox(ctx, x + 32, ry, pw - 64, 48, 10, 'rgba(255,110,118,.07)'); puiText(ctx, r.t, x + 56, ry + 25, 27, '#767d90', 'left'); ctx.font = `400 27px ${PUI_FONT}`; const w = ctx.measureText(r.t).width; ctx.fillStyle = '#c9666c'; ctx.fillRect(x + 54, ry + 25, (w + 4) * puiEase((t - (ui.at || 0) - i * (ui.step ?? .12) - .15) / .35), 2.4); puiText(ctx, '已删除', x + pw - 52, ry + 25, 21, '#c9666c', 'right'); }
      else if (r.k === 'gap') { const moved = r.to && t >= r.moveAt, u = r.to ? puiEase((t - r.moveAt) / .5) : 0, gw = 280 + 56 * u; ctx.setLineDash([9, 7]); ctx.strokeStyle = '#7f9bff'; ctx.lineWidth = 2.4; ctx.beginPath(); ctx.roundRect(x + 32, ry + 1, gw, 46, 10); ctx.stroke(); ctx.setLineDash([]); puiText(ctx, '（空白） ' + (moved ? r.to : r.t) + ' 秒', x + 56, ry + 25, 27, '#a9bbff', 'left', moved ? 700 : 400); if (r.to) { ctx.beginPath(); ctx.arc(x + 32 + gw, ry + 24, 11 + 5 * Math.sin(Math.PI * clamp((t - r.moveAt + .3) / 1.1)), 0, 7); ctx.fillStyle = '#dfe6ff'; ctx.fill(); } }
      else { puiBox(ctx, x + 32, ry, pw - 64, 48, 10, 'rgba(150,170,235,.15)'); puiText(ctx, r.t, x + 56, ry + 25, 27, '#eef1fa', 'left'); }
      ctx.restore();
    });
    const fy = y + ph - 100; const fk = ui.at > 0 ? clamp((t - ui.at - (ui.rows || []).length * (ui.step ?? .12) - .5) / .5) : 1; puiBox(ctx, x + 32, fy, pw - 64, 70, 16, `rgba(${255 - 60 * fk},${255 - 30 * fk},255,${.07 + .13 * fk})`);
    puiText(ctx, '每天 23:47 播放', x + 56, fy + 35, 27, '#eef1fa', 'left', 600); puiText(ctx, '显示为来电：制作人', x + pw - 124, fy + 35, 23, '#9aa3ba', 'right'); puiBox(ctx, x + pw - 108, fy + 20, 56, 30, 15, '#34b45f'); ctx.beginPath(); ctx.arc(x + pw - 67, fy + 35, 12, 0, 7); ctx.fillStyle = '#fff'; ctx.fill();
  }
  ctx.restore(); ctx.restore();
}

// ── 泪痕 / 泪珠（line.tears = {角色: 1|2|3|'smile'}，默认关）────────────────
// pts: 舞台坐标里的两只眼 [{x,y},{x,y}]；level 1 水光、2 一道泪痕+滑落泪珠、3 两道粗泪痕+连串泪珠、smile 静止泪痕带反光
function tearPath(ctx, e, d, len, sway) {
  ctx.beginPath(); ctx.moveTo(e.x, e.y);
  ctx.bezierCurveTo(e.x + sway * d * .05, e.y + len * .35, e.x + sway * d * .09, e.y + len * .7, e.x + sway * d * .06, e.y + len);
}
function tearPoint(e, d, len, sway, u) {
  const p0 = [e.x, e.y], p1 = [e.x + sway * d * .05, e.y + len * .35], p2 = [e.x + sway * d * .09, e.y + len * .7], p3 = [e.x + sway * d * .06, e.y + len];
  const k = 1 - u, f = (i) => k * k * k * p0[i] + 3 * k * k * u * p1[i] + 3 * k * u * u * p2[i] + u * u * u * p3[i];
  return { x: f(0), y: f(1) };
}
export function drawTears(ctx, pts, level, t, opt = {}) {
  if (!pts || pts.length < 2) return;
  const d = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y); if (!(d > 4)) return;
  const smile = level === 'smile', lv = smile ? 2 : Number(level) || 1;
  ctx.save(); ctx.globalCompositeOperation = 'source-over'; ctx.lineCap = 'round'; ctx.lineJoin = 'round';
  pts.forEach((p, i) => {
    if (opt.only && !opt.only.includes(i)) return;
    const side = p.x < pts[1 - i].x ? -1 : 1;
    // 下眼睑积水：两三处柔光，不画线
    for (const [dx, a] of [[-.08, .34], [.04, .26], [.12 * side, .2]]) {
      const cx = p.x + dx * d, cy = p.y + d * .17, r = d * .055;
      const g = ctx.createRadialGradient(cx, cy, 0, cx, cy, r); g.addColorStop(0, `rgba(255,255,255,${a * (lv > 1 ? 1 : .8)})`); g.addColorStop(1, 'rgba(255,255,255,0)');
      ctx.fillStyle = g; ctx.beginPath(); ctx.ellipse(cx, cy, r * 1.6, r * .7, 0, 0, Math.PI * 2); ctx.fill();
    }
    if (lv < 2) return;
    const e = { x: p.x + side * d * .03, y: p.y + d * .2 }, len = d * (lv >= 3 ? 1.15 : .85) * (i ? 1 : .88), sway = side * (i ? 1.4 : 1.8), w0 = d * (lv >= 3 ? .062 : .05);
    // 泪痕：上宽下窄的一条水膜，分段画出渐细与渐隐，边缘虚
    const N = 14; ctx.filter = `blur(${Math.max(.6, d * .006)}px)`;
    for (let k = 0; k < N; k++) {
      const u0 = k / N, u1 = (k + 1) / N, q0 = tearPoint(e, d, len, sway, u0), q1 = tearPoint(e, d, len, sway, u1), f = 1 - u0;
      ctx.strokeStyle = `rgba(205,226,255,${.46 * (.3 + .7 * f)})`; ctx.lineWidth = w0 * (.6 + .8 * f); ctx.beginPath(); ctx.moveTo(q0.x, q0.y); ctx.lineTo(q1.x, q1.y); ctx.stroke();
    }
    ctx.filter = 'none';
    for (const u of [.38, .72]) { const q = tearPoint(e, d, len, sway, u), r = w0 * .62; const g = ctx.createRadialGradient(q.x - r * .3, q.y - r * .3, 0, q.x, q.y, r); g.addColorStop(0, 'rgba(255,255,255,.8)'); g.addColorStop(1, 'rgba(210,230,255,0)'); ctx.fillStyle = g; ctx.beginPath(); ctx.ellipse(q.x, q.y, r * .85, r * 1.1, 0, 0, Math.PI * 2); ctx.fill(); }
    // 高光：沿泪痕内侧一条细亮线，断续
    ctx.strokeStyle = 'rgba(255,255,255,.8)'; ctx.lineWidth = Math.max(.8, w0 * .22);
    for (const [u0, u1] of [[.05, .28], [.4, .55], [.66, .74]]) { ctx.beginPath(); for (let u = u0; u <= u1 + 1e-6; u += .03) { const q = tearPoint(e, d, len, sway, u); u === u0 ? ctx.moveTo(q.x - w0 * .18 * side, q.y) : ctx.lineTo(q.x - w0 * .18 * side, q.y); } ctx.stroke(); }
    // 泪珠：挂在末端慢慢变大，落下后重来
    const period = lv >= 3 ? 1.8 : smile ? 4.5 : 3.2, n = lv >= 3 ? 2 : 1;
    for (let k = 0; k < n; k++) {
      const ph = ((t + i * 1.1 + k * period / n) % period) / period;
      const slide = Math.min(1, ph / .7), q = tearPoint(e, d, len * (1 + .25 * Math.max(0, (ph - .7) / .3)), sway, .25 + .75 * slide * slide * (3 - 2 * slide));
      const r = d * (lv >= 3 ? .036 : .03) * (.7 + .5 * slide), a = ph < .85 ? .95 : .95 * (1 - (ph - .85) / .15);
      const rg = ctx.createRadialGradient(q.x - r * .35, q.y - r * .4, r * .05, q.x, q.y, r * 1.15);
      rg.addColorStop(0, `rgba(255,255,255,${a})`); rg.addColorStop(.45, `rgba(225,238,255,${a * .55})`); rg.addColorStop(.85, `rgba(140,160,200,${a * .25})`); rg.addColorStop(1, 'rgba(140,160,200,0)');
      ctx.fillStyle = rg; ctx.beginPath(); ctx.ellipse(q.x, q.y + r * .15, r * .78, r * 1.05, 0, 0, Math.PI * 2); ctx.fill();
    }
  });
  ctx.restore();
}
