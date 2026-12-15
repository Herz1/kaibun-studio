// Small, deterministic acting cues. Body stance remains owned by motion-plan.js.
import {actingCueAt} from './motion-plan.js';
const hash=s=>Array.from(String(s)).reduce((a,c)=>(a*31+c.codePointAt(0))>>>0,0);
const smooth=x=>{x=Math.max(0,Math.min(1,x));return x*x*(3-2*x);};
export function blinkAt(time,seed,mood='calm'){
 const block=Math.floor(time/9),key=hash(seed+'/'+block),local=time-block*9;
 for(const at of [.7+(key%1400)/1000,4.4+(hash(key)%2400)/1000]){
  const duration=.14+(key%45)/1000;
  if(local>=at&&local<at+duration)return !(mood==='surprised'&&local-at<.06);
  if(key%9===3&&local>=at+.31&&local<at+.43)return true;
 }
 return false;
}
export function microActing(line,local,time,actor,{speaker=true,mood='calm',intensity=.65,sceneId='',listenerTarget=null,mirror=false}={}){
 const seed=hash(actor+'/'+sceneId),key=hash(line.id||actor),duration=Math.max(1,line.audioDuration||line.duration||3),progress=Math.min(1,local/duration),text=line.text||'',away=(key%2?'left':'right');
 let gaze='front',roll=0,headGesture=null;
 const enter=smooth(local/.6),leave=smooth((duration-local)/.7),weight=enter*leave;
 const profile=line.actingProfile,segments=line.speechSegments||[];
 const active=segments.find(s=>local>=s.start&&local<s.end),last=[...segments].reverse().find(s=>s.end<=local),next=segments.find(s=>s.start>local);
 const breathingPause=!active&&last&&next&&next.start-last.end>=.45;
 if(speaker){
  if(['shy','thinking','sad'].includes(mood)){
   if(local>.4&&progress<.72&&!(progress>.35&&progress<.48))gaze=away;
   const side=away==='left'?-1:1;roll=side*(mood==='shy'?1.8:1.0)*weight;
  }else if(mood==='happy')roll=(key%2?1:-1)*.8*weight;
  if(/[？?]/.test(text)&&progress>.72)gaze='front';
  const reflective=/ごめん|申し訳|悲し|不安|……|…/.test(text)&&['sad','thinking','shy'].includes(mood);
  if(reflective&&duration>3.4&&key%3===0&&local>.65&&local<Math.min(2.65,duration-.6))headGesture={kind:'yes',id:sceneId+'/'+line.id+'/reflective-bow',held:true,fraction:.24,strength:.38};
 }else gaze=listenerTarget||((time+seed%11)%13<2?away:'front');
 const notes=[line.actingNotes,line.stageDirection,...text.matchAll(/[（(]([^）)]+)[）)]/g)].map(x=>Array.isArray(x)?x[1]:x||'').join(' ');
 if(/低头|俯く/.test(notes)&&local>.5&&local<Math.min(2.8,duration-.4))headGesture={kind:'yes',id:sceneId+'/'+line.id+'/directed-bow',held:true,fraction:.24,strength:.45};
 if(/歪头|首をかしげ/.test(notes))roll+=1.1*weight;
 if(/斜看|移开视线|目をそら/.test(notes)&&progress<.8)gaze=away;
 if(profile&&speaker){
  const ownIntensity=Number(profile.headIntensity??.65);roll*=ownIntensity/.65;
  if(['sad','thinking','shy','angry'].includes(mood)&&progress<Number(profile.gazeAwayShare??.55)&&local>.35)gaze=away;
  if(active&&/[？?]/.test(active.text||'')&&local>active.end-.65)gaze='front';
  // During a meaningful breath, let the eyes settle before the next sentence.
  if(breathingPause){gaze=profile.sceneIntent==='defensive'?'front':away;if(/ごめん|申し訳|お願い/.test(last.text||'')&&next.start-last.end>.65)headGesture={kind:'yes',id:sceneId+'/'+line.id+'/pause/'+last.end,held:true,fraction:.20,strength:.3*ownIntensity};}
  if(['rinze','kiriko','toru','mikoto'].includes(actor)&&headGesture&&!breathingPause&&!/低头|俯く/.test(notes))headGesture=null;
 }
 if(speaker&&line.eyeDirection&&line.eyeDirection!=='auto')gaze=line.eyeDirection;
 const directed=speaker?actingCueAt(line,local):null;
 if(directed?.eye&&directed.eye!=='auto')gaze=directed.eye;
 if(mirror&&gaze!=='front')gaze=gaze==='left'?'right':'left';
 // Keep authored head motion; these offsets are intentionally small.
 roll+=.18*Math.sin(time*1.07+seed%17)+.1*Math.sin(time*.63+seed%31);
 const blinkTime=profile?time*(4.4/Number(profile.blinkPeriod||4.4)):time;
 return {gaze,roll:Math.max(-2.2,Math.min(2.2,roll))*intensity,headGesture,blink:blinkAt(blinkTime,seed,mood)||/闭眼|目を閉じ/.test(notes)&&local>.65&&local<1.8,version:profile?'micro-acting-v7':'micro-acting-v6',breathingPause:!!breathingPause};
}
