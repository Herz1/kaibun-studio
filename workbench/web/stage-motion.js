// Stage motion: whole-sprite moves layered over the Spine body animation (hop, lean-in,
// step back, sway, shake, sink), cued by caption turns and by the words, as the reference
// videos do. A pure function of time, so preview and render give the same frame.
const ease=t=>t<0?0:t>1?1:t*t*(3-2*t);
const MOVES={
 // A happy or excited exclamation: two small bounces.
 hop:(t)=>t>.6?{}:{dy:-Math.abs(Math.sin(t/.6*Math.PI*2))*18*(1-t/.6)},
 // Surprise at the start of a line: jolt up and back, settle.
 startle:(t)=>t>.45?{}:{dy:-16*Math.sin(Math.min(1,t/.45)*Math.PI),scale:1-.025*Math.sin(Math.min(1,t/.45)*Math.PI)},
 // Pleading, confessing, insisting: come closer, hold while the caption is up.
 lean:(t,hold)=>{const inn=ease(t/.45),out=hold?1-ease((t-hold)/.5):1,k=Math.min(inn,out);return {scale:1+.07*k,dy:26*k};},
 // Shy: one slow sway.
 sway:(t)=>t>1.8?{}:{dx:10*Math.sin(t/1.8*Math.PI*2)*(1-t/1.8),rot:.006*Math.sin(t/1.8*Math.PI*2)},
 // Angry exclamation: quick shake.
 shake:(t)=>t>.35?{}:{dx:7*Math.sin(t*70)*(1-t/.35)},
 // Hurt, trailing off: sink a little and stay.
 sink:(t,hold)=>{const inn=ease(t/.8),out=hold?1-ease((t-hold)/.6):1,k=Math.min(inn,out);return {dy:14*k,scale:1-.012*k};},
};
function cues(line){
 const c=line.captionCues?.length?line.captionCues.map(x=>({start:x.start,end:x.end,text:x.sourceJapanese||x.text||''})):[{start:0,end:line.audioDuration||line.duration||3,text:line.text||''}];
 return c;
}
export function moveFor(line,cue,index,mood){
 const t=cue.text||'',excl=/[！!]/.test(t),ask=/[？?]/.test(t),trail=/…{1,}[。」]*$|……/.test(t);
 if(index===0&&(mood==='surprised'||/^(?:…)*(?:えっ|ええっ|はっ|な、|なっ)/.test(t)))return 'startle';
 if(/お願い|行かないで|好き|大好き|一緒に|そばに|約束/.test(t))return 'lean';
 if(excl&&mood==='angry')return 'shake';
 if(excl&&['happy','surprised','shy'].includes(mood))return 'hop';
 if(mood==='shy'&&index===0)return 'sway';
 if(mood==='sad'&&trail)return 'sink';
 if(ask&&mood==='happy')return 'sway';
 return null;
}
/** {dx,dy,scale,rot} for the speaking actor at `local` seconds into `line`. */
export function stageMotion(line,local,mood,{strength=1}={}){
 const list=cues(line);let out={dx:0,dy:0,scale:1,rot:0};
 list.forEach((cue,i)=>{
  if(local<cue.start)return;
  const kind=line.stageMoves?.[i]??moveFor(line,cue,i,mood);if(!kind||!MOVES[kind])return;
  const m=MOVES[kind](local-cue.start,cue.end-cue.start);
  out.dx+=(m.dx||0)*strength;out.dy+=(m.dy||0)*strength;out.scale*=1+((m.scale??1)-1)*strength;out.rot+=(m.rot||0)*strength;
 });
 return out;
}

// Presence: a speaking body is never a still image. Voice loudness lifts the sprite a few px
// (syllable-level bob) and a slow breath sways it, so long held poses and silhouettes stay alive.
export function presence(line,local,time,{speaking=true,bob=true}={}){
 const env=Number(line?.envelope?.[Math.floor(Math.max(0,local)/0.04)]||0);
 const breath=Math.sin(time*2*Math.PI/3.4);
 return {dx:Math.sin(time*2*Math.PI/7.1)*(bob?2.2:1.2),dy:(speaking&&bob?-Math.min(7,env*28):0)+breath*(bob?1.8:1.2),scale:1+breath*(bob?0.004:0.0025),rot:0};
}
