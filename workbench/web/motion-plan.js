// Semantic stance planning. A subtitle, audio chunk or clock tick is not a body cue.
export const POSES={neutral:['wait','wait2'],concern:['sad2','think','sad1','wait4','wait'],pleading:['sad1','cry1','sad2','think','wait'],defensive:['anger1','anger2','think','wait4','wait'],soft:['smile2','smile1','wait'],affection:['shy1','shy2','smile2','wait'],reveal:['surp2','surp1','wait']};
const PRESET_ALIASES={luka:'luca'};
const presetHash=s=>Array.from(String(s||'')).reduce((a,c)=>(a*31+c.codePointAt(0))>>>0,0);
export function resolveActorPresets(actingPresets,actor){
 if(!actingPresets||typeof actingPresets!=='object')return null;
 const norm=PRESET_ALIASES[actor]||actor;
 if(actingPresets.presets&&typeof actingPresets.presets==='object'){
  const ch=PRESET_ALIASES[actingPresets.character]||actingPresets.character;
  return !ch||ch===norm?actingPresets:null;
 }
 return actingPresets[norm]||actingPresets[actor]||null;
}
export function selectActingPreset(presetData,mood,animations,{prevPreset=null,seed=''}={}){
 if(!presetData?.presets||!animations)return null;
 const list=presetData.presets[mood]||presetData.presets.calm;
 if(!Array.isArray(list)||!list.length)return null;
 const valid=list.filter(p=>p&&p.body&&p.face&&animations.has(p.body)&&animations.has(p.face));
 if(!valid.length)return null;
 let pool=valid;
 if(prevPreset){
  const diffGroup=valid.filter(p=>p.id!==prevPreset.id&&(!prevPreset.poseGroup||p.poseGroup!==prevPreset.poseGroup));
  if(diffGroup.length)pool=diffGroup;
  else{
   const diffId=valid.filter(p=>p.id!==prevPreset.id);
   if(diffId.length)pool=diffId;
  }
 }
 const picked=pool[presetHash(seed)%pool.length];
 return picked?{...picked,mood}:null;
}
function lineMoodForPreset(line,segment={}){
 const text=segment.text||line.text||'',tags=segment.taggedText||'';
 let mood=segment.emotionHint||line.deliveryEmotion||line.emotion||'calm';
 if(/\[(surprised)\]/.test(tags)||/^(?:…)*(?:えっ?|はっ?)[！？?]/.test(text))mood='surprised';
 else if(/\[(angry|shouting)\]/.test(tags))mood='angry';
 else if(/\[(relaxed|happy|grateful)\]/.test(tags))mood='happy';
 else if(/\[(sad|worried|upset)\]/.test(tags))mood='sad';
 if(segment.emotionHint||line.deliveryEmotion)mood=segment.emotionHint||line.deliveryEmotion;
 return mood;
}
export function buildPresetSchedule(entries,actor,animations,actingPresets){
 const presetData=resolveActorPresets(actingPresets,actor);
 if(!presetData)return null;
 const schedule=new Map();
 let prevPreset=null;
 for(const entry of entries||[]){
  const line=entry.data;if(!line||line.speaker!==actor)continue;
  const seg=line.speechSegments?.[0]||{text:line.text||''};
  const mood=lineMoodForPreset(line,seg);
  const picked=selectActingPreset(presetData,mood,animations,{prevPreset,seed:`${actor}/${line.id}`});
  if(picked){schedule.set(line.id,picked);prevPreset=picked;}
 }
 return schedule;
}
export function stanceIntent(line,segment={}){
 const text=(segment.text||line.text||'')+' '+(line.translation||''),tags=segment.taggedText||'';
 if(segment.actingIntent)return segment.actingIntent;
 if(line.deliveryIntent)return line.deliveryIntent;
 if(/\[(surprised)\]/.test(tags)||line.emotion==='surprised')return 'reveal';
 if(/\[(relaxed|happy|grateful)\]/.test(tags)||['relaxed','happy','grateful'].includes(line.voiceStyle)||line.emotion==='happy')return 'soft';
 if(/\[embarrassed\]/.test(tags)||line.voiceStyle==='embarrassed'||line.emotion==='shy')return 'affection';
 if(line.voiceStyle==='crying'||/お願い|行かないで|一人にしない|别走|不要.*走|不要.*丢下|求求/.test(text))return 'pleading';
 if(line.emotion==='angry'||/\[angry\]/.test(tags))return 'defensive';
 if(['sad','thinking'].includes(line.emotion)||/\[(sad|worried|upset)\]/.test(tags))return 'concern';
 return 'neutral';
}
const compatible=(a,b)=>a===b||['soft','affection'].includes(a)&&['soft','affection'].includes(b);
// Caption-cued acting (reference rhythm: a body move at most caption turns, ~11-13 per
// speaking minute, 70% starting with the caption). Same intent keeps its family but
// rotates variants; a word cue (はい / いや / こんにちは) plays a gesture.
const VARIANTS={neutral:['wait','wait1','wait2','wait3'],concern:['think','sad2','wait4','sad1'],pleading:['sad1','sad2','cry1','sad2'],defensive:['anger1','anger2','anger3','no'],soft:['smile1','smile2','smile3'],affection:['shy1','shy2','smile2'],reveal:['surp1','surp2','arm_down_surp']};
const GESTURES=[[/^(?:…|、)*(?:はい|うん|ええ|そう(?:です)?(?:ね|よ))/,['yes','yes2']],[/^(?:…|、)*(?:いいえ|いや|ダメ|だめ|違)/,['no','no2']],[/おはよう|こんにちは|こんばんは|やっほ|お疲れ/,['hello']]];
function cuePoints(line){
 const cues=line.captionCues?.length?line.captionCues.map(c=>({start:c.start,end:c.end,text:c.sourceJapanese||c.text})):(line.speechSegments?.length?line.speechSegments:[{start:0,end:line.audioDuration||line.duration||3,text:line.text}]);
 return cues.map((c,i)=>({...c,index:i}));
}
export function buildCuedMotionPlan(entries,actor,animations,{minHold=3.0,rotateAfter=4.0,holdDirected=true,actingPresets=null}={}){
 const has=n=>animations.has(n),cues=[],decisions=[];let turn=0;
 const presetSchedule=actingPresets?buildPresetSchedule(entries,actor,animations,actingPresets):null;
 for(const entry of entries){const line=entry.data;if(line.speaker!==actor)continue;
  const linePreset=presetSchedule?.get(line.id)||null;
  for(const c of cuePoints(line)){
   const at=entry.start+c.start,intent=stanceIntent(line,{text:c.text}),previous=cues.at(-1);
   let name=null,reason='caption-turn',presetId=null;
   if(line.motionManual&&has(line.motion)&&c.index===0){name=line.motion;reason='manual';}
   if(!name&&linePreset&&has(linePreset.body)){
    if(previous&&previous.lineId===line.id&&previous.presetId===linePreset.id){decisions.push({at,intent,decision:'hold-same-preset',body:previous.name});continue;}
    name=linePreset.body;reason='preset';presetId=linePreset.id;
   }
   if(!name)for(const [re,list] of GESTURES)if(re.test(c.text||'')){name=list.find(has);if(name){reason='word-gesture';break;}}
   if(!name){
    const pool=(VARIANTS[intent]||VARIANTS.neutral).filter(has);
    if(previous&&previous.intent===intent&&at-previous.at<rotateAfter){decisions.push({at,intent,decision:'hold-same-intent',body:previous.name});continue;}
    name=pool.find(n=>n!==previous?.name&&n!==cues.at(-2)?.name)||pool[0]||'wait';
   }
   if(previous&&reason!=='manual'){
    const holdLimit=reason==='preset'&&previous.lineId!==line.id?1.0:minHold;
    if(at-previous.at<holdLimit){decisions.push({at,intent,decision:'minimum-hold',body:previous.name});continue;}
   }
   if(previous?.name===name){decisions.push({at,intent,decision:'same-pose',body:name});continue;}
   const cueObj={at,end:entry.start+c.end,name,intent,lineId:line.id,index:c.index,reason,id:`${actor}/${line.id}/${c.index}/${turn++}`};
   if(presetId)cueObj.presetId=presetId;
   cues.push(cueObj);decisions.push({at,intent,decision:'enter',body:name,reason});
  }
 }
 const idle={at:entries[0]?.start||0,name:has('wait')?'wait':[...animations.keys()][0],intent:'neutral',id:actor+'/idle',reason:'listener-idle'};
 if(!cues.length)cues.push(idle);
 const built=withActingCues({cues,decisions,idleCue:idle,holdDirected,audit:{policy:'caption-cued',bodyEntries:cues.length,minimumHold:minHold,rotateAfter}},entries,actor,animations);
 return presetSchedule?{...built,presetByLine:presetSchedule}:built;
}
export function buildMotionPlan(entries,actor,animations,{minHold=8,reentryCooldown=12,policy,holdDirected=true,actingPresets=null}={}){
 if(policy==='caption-cued')return buildCuedMotionPlan(entries,actor,animations,{holdDirected,actingPresets});
 const presetSchedule=actingPresets?buildPresetSchedule(entries,actor,animations,actingPresets):null;
 const candidates=[];
 for(const entry of entries){const line=entry.data;if(line.speaker!==actor)continue;
  const segments=line.speechSegments?.length?line.speechSegments:[{start:0,end:line.audioDuration||line.duration||3,text:line.text}];
  for(let i=0;i<segments.length;i++){const segment=segments[i];candidates.push({at:entry.start+segment.start,end:entry.start+segment.end,lineId:line.id,phase:line.phase,manual:!!line.motionManual,requested:line.motion,intent:stanceIntent(line,segment),index:i});}
 }
 const cues=[],decisions=[],lastLeft=new Map();
 for(const c of candidates){const previous=cues.at(-1),pick=(intent)=>(POSES[intent]||POSES.neutral).find(n=>animations.has(n))||'wait';const linePreset=presetSchedule?.get(c.lineId)||null;let name=c.manual&&animations.has(c.requested)?c.requested:linePreset&&animations.has(linePreset.body)?linePreset.body:pick(c.intent);
  if(previous&&!c.manual){
   if(!linePreset){
    if(c.intent==='reveal'&&c.end-c.at<4){decisions.push({...c,decision:'face-only-short-reaction',body:previous.name});continue;}
    if(compatible(previous.intent,c.intent)){decisions.push({...c,decision:'continue-semantic-stance',body:previous.name});continue;}
    if(c.at-previous.at<minHold){decisions.push({...c,decision:'keep-stance-minimum-hold',body:previous.name});continue;}
    if(lastLeft.has(name)&&c.at-lastLeft.get(name)<reentryCooldown){decisions.push({...c,decision:'suppress-repeated-entry',body:previous.name});continue;}
   }else{
    if(previous.lineId===c.lineId&&previous.presetId===linePreset.id){decisions.push({...c,decision:'hold-same-preset',body:previous.name});continue;}
    if(c.at-previous.at<1.0){decisions.push({...c,decision:'keep-stance-minimum-hold',body:previous.name});continue;}
   }
  }
  if(previous?.name===name){decisions.push({...c,decision:'same-pose-no-reentry',body:name});continue;}
  const cue={...c,name,id:`${actor}/${lineKey(c)}/${cues.length}`,reason:c.manual?'manual':linePreset?'preset':'semantic-turn',previousName:previous?.name,previousAt:previous?.at};if(linePreset&&!c.manual)cue.presetId=linePreset.id;if(previous)lastLeft.set(previous.name,c.at);cues.push(cue);decisions.push({...c,decision:'enter-new-stance',body:name});
 }
 if(!cues.length)cues.push({at:entries[0]?.start||0,name:animations.has('wait')?'wait':[...animations.keys()][0],intent:'neutral',id:actor+'/idle',reason:'listener-idle'});
 const built=withActingCues({cues,decisions,holdDirected,idleCue:{at:entries[0]?.start||0,name:animations.has('wait')?'wait':[...animations.keys()][0],intent:'neutral',id:actor+'/before-speech',reason:'listener-idle'},audit:{bodyEntries:cues.length,suppressedMicroChanges:decisions.filter(d=>d.decision!=='enter-new-stance').length,duplicateAdjacentEntries:cues.some((c,i)=>i&&c.name===cues[i-1].name),minimumAutomaticHold:minHold,repeatEntryCooldown:reentryCooldown}},entries,actor,animations);
 return presetSchedule?{...built,presetByLine:presetSchedule}:built;
}
function lineKey(c){return c.lineId+'/'+c.index;}
export function actingCueAt(line,local){
 if(!line.actingCues?.length||!line.captionCues?.length)return null;
 const pages=line.captionCues;let index=pages.findIndex(c=>local>=c.start&&local<c.end);
 if(index<0){index=pages.findLastIndex(c=>c.end<=local);if(index<0)index=0;}
 return line.actingCues.find(c=>c.cue===index)||null;
}
function withActingCues(plan,entries,actor,animations){
 const directedCues=[];
 for(const entry of entries){const line=entry.data;if(line.speaker!==actor||!line.actingCues?.length)continue;
  for(const directed of line.actingCues){const page=line.captionCues?.[directed.cue];if(!page||!directed.motion&&!directed.intent)continue;
   const at=entry.start+page.start,end=entry.start+(line.captionCues[directed.cue+1]?.start??line.duration??page.end);
   const base=motionAt(plan,at),intent=directed.intent||base.intent;
   const name=directed.motion&&animations.has(directed.motion)?directed.motion:directed.intent?(POSES[intent]||POSES.neutral).find(n=>animations.has(n))||base.name:base.name;
   directedCues.push({at,end,name,intent,lineId:line.id,index:directed.cue,reason:'director',id:`${actor}/${line.id}/${directed.cue}/director`});
  }
 }
 directedCues.sort((a,b)=>a.at-b.at);
 // F7 规范：定向 actingCue 保持至下一条自动或定向 cue 开始，不再在 page.end 自动弹回旧姿态。
 return directedCues.length?{...plan,directedCues}:plan;
}
export function motionAt(plan,time){
 if(!plan)return null;
 if(plan.holdDirected===false){
  return plan.directedCues?.find(c=>time>=c.at&&time<c.end)||[...plan.cues].reverse().find(c=>c.at<=time)||plan.idleCue||plan.cues[0];
 }
 const autoCue=[...(plan.cues||[])].reverse().find(c=>c.at<=time)||null;
 const directedCue=[...(plan.directedCues||[])].reverse().find(c=>c.at<=time)||null;
 if(directedCue&&(!autoCue||directedCue.at>=autoCue.at-1e-6))return directedCue;
 return autoCue||plan.idleCue||plan.cues?.[0];
}
