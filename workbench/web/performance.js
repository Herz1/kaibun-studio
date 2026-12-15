// SC Performance Link: one owner per Spine track, driven by sentence/audio beats.
import {buildMotionPlan,motionAt,actingCueAt,selectActingPreset,resolveActorPresets} from './motion-plan.js';
import {microActing} from './micro-acting.js';
export {selectActingPreset,resolveActorPresets};
const PUNCT=/[^、，,。！？!?；;：:…]+[、，,。！？!?；;：:…]*|[、，,。！？!?；;：:…]+/gu;
const PROTECTED=['好啦好啦','好了好了','好好好','没关系没关系','不要不要','制作人先生','制作人小姐','制作人','P碳','P酱','别走别走','对不起','怎么回事'];
export function captionPages(text,limit=17){
 const pages=[];let pending='';const segmenter=new Intl.Segmenter('zh',{granularity:'word'});
 for(let unit of String(text||'').match(PUNCT)||[]){
  const parts=[];
  while(Array.from(unit).length>limit){
   const chars=Array.from(unit),positions=[];let at=0;
   for(const token of segmenter.segment(unit)){at+=Array.from(token.segment).length;if(at>=4&&at<=limit&&!/[，。！？；：、…,.!?;:）”」』]/u.test(chars[at]||' '))positions.push(at);}
   const safe=positions.filter(i=>!PROTECTED.some(word=>{let start=unit.indexOf(word);return start>=0&&i>start&&i<start+word.length;}));
   const score=i=>(limit-i)*.22+(/[把被的和与让给从]/.test(chars[i-1]||'')?4:0)+(chars.length-i<4?3:0);
   const cut=safe.sort((a,b)=>score(a)-score(b))[0]||limit;parts.push(chars.slice(0,cut).join(''));unit=chars.slice(cut).join('');
  }
  if(unit)parts.push(unit);
  for(const part of parts){if(pending&&Array.from(pending+part).length>limit){pages.push(pending);pending='';}pending+=part;if(/[。！？!?；;]$/u.test(pending)){pages.push(pending);pending='';}}
 }
 if(pending)pages.push(pending);return pages;
}
function splitOverlongLine(text,limit=56){
 const maxLen=Math.max(8,Number(limit)||56);
 let rest=String(text||'');
 if(!rest)return [];
 if(Array.from(rest).length<=maxLen)return [rest];
 const pages=[];
 const segmenter=new Intl.Segmenter('zh',{granularity:'word'});
 const isPairMid=(chars,pos)=>pos>0&&pos<chars.length&&((chars[pos-1]==='…'&&chars[pos]==='…')||(chars[pos-1]==='—'&&chars[pos]==='—'));
 const noLineStart=/[，。！？；：、…—,.!?;:）”’」』）)\]]/u;
 while(Array.from(rest).length>maxLen){
  const chars=Array.from(rest);
  // 拆页优先级：1) 句末「。！？」 2) 「……」 3) 「，、」 4) 其它标点/词边界兜底
  const sentenceBreaks=[];
  const ellipsisBreaks=[];
  const commaBreaks=[];
  const otherBreaks=[];
  for(let i=0;i<chars.length-1;i++){
   const ch=chars[i],next=chars[i+1];
   let bucket=null;
   if(/[。！？!?]/u.test(ch)&&!/[。！？!?]/u.test(next)){
    bucket=sentenceBreaks;
   }else if(ch==='…'&&next!=='…'&&!/[。！？!?，、,；;]/u.test(next)){
    bucket=ellipsisBreaks;
   }else if((ch==='，'||ch===','||ch==='、')&&next!==ch){
    bucket=commaBreaks;
   }else if(ch==='；'||ch===';'||(ch==='—'&&next!=='—')){
    bucket=otherBreaks;
   }
   if(bucket){
    let pos=i+1;
    while(pos<chars.length&&/[”’」』）)\]]/u.test(chars[pos]))pos++;
    if(pos<=maxLen&&pos<chars.length&&!/[，、,；;：:]/u.test(chars[pos]||''))bucket.push(pos);
   }
  }
  let cut=0;
  for(const bucket of [sentenceBreaks,ellipsisBreaks,commaBreaks,otherBreaks]){
   const valid=bucket.filter(p=>p>3);
   if(valid.length){cut=valid[valid.length-1];break;}
  }
  if(!cut){
   const positions=[];let at=0;
   for(const token of segmenter.segment(rest)){
    at+=Array.from(token.segment).length;
    if(at>=4&&at<=maxLen&&!isPairMid(chars,at)&&!noLineStart.test(chars[at]||''))positions.push(at);
   }
   const safe=positions.filter(i=>!PROTECTED.some(word=>{const s=rest.indexOf(word);return s>=0&&i>s&&i<s+word.length;}));
   if(safe.length){
    cut=safe[safe.length-1];
   }else{
    cut=maxLen;
    while(cut>2&&(isPairMid(chars,cut)||(cut<chars.length&&noLineStart.test(chars[cut]))))cut--;
   }
  }
  if(cut<=0)cut=Math.min(maxLen,chars.length);
  pages.push(chars.slice(0,cut).join(''));
  rest=chars.slice(cut).join('');
 }
 if(rest)pages.push(rest);
 return pages;
}
/** Narcissuu 一句台词一页分页：≤limit（默认 56 字，即 28 字 × 2 行）不拆页；超限时按「。！？」→「……」→「，、」优先级拆分。 */
export function captionSentencePages(text,limit=56){
 return splitOverlongLine(text,limit);
}
export const captionLinePages=captionSentencePages;
function mapPagesToCueTiming(pages,saved,dur){
 const spans=[];let acc=0;
 for(const cue of saved){
  const len=Array.from(String(cue?.text||'')).length;
  spans.push({cStart:acc,cEnd:acc+len,tStart:Number(cue?.start??0),tEnd:Number(cue?.end??dur)});
  acc+=len;
 }
 const total=acc;
 const timeAt=(charPos,isEnd)=>{
  if(!spans.length||charPos<=0)return spans[0]?.tStart??0;
  if(charPos>=total)return spans[spans.length-1]?.tEnd??dur;
  for(let i=0;i<spans.length;i++){
   const sp=spans[i];
   if(charPos===sp.cStart&&!isEnd)return sp.tStart;
   if(charPos===sp.cEnd){
    if(isEnd)return sp.tEnd;
    if(i+1<spans.length)return spans[i+1].tStart;
    return sp.tEnd;
   }
   if(charPos>sp.cStart&&charPos<sp.cEnd){
    const ratio=(charPos-sp.cStart)/Math.max(1,sp.cEnd-sp.cStart);
    return sp.tStart+(sp.tEnd-sp.tStart)*ratio;
   }
  }
  return dur;
 };
 const result=[];let pAcc=0;
 for(let i=0;i<pages.length;i++){
  const len=Array.from(pages[i]).length;
  const start=timeAt(pAcc,false);
  const end=i===pages.length-1?Math.max(start,spans[spans.length-1]?.tEnd??dur):Math.max(start,timeAt(pAcc+len,true));
  result.push({text:pages[i],start,end});
  pAcc+=len;
 }
 return result;
}
export function captionAt(line,local,still=false,mode='zh',limit=undefined,options=null){
 if(options?.lineMode||options?.sentenceMode)return captionPageInfo(line,local,still,mode,limit,options).text;
 const source=mode==='original'?line.text:(line.translation||line.text||''),saved=line.captionCues;
 if(mode==='zh'&&saved?.length&&saved.map(c=>c.text).join('')===source){const cue=still?saved[Math.min(saved.length-1,Number(line.subtitlePage||0))]:saved.find(c=>local>=c.start&&local<c.end)||[...saved].reverse().find(c=>c.end<=local)||saved[0];return cue?.text||'';}
 const pages=captionPages(source,limit??17),count=pages.reduce((s,p)=>s+Array.from(p).length,0),target=Math.max(0,local)/Math.max(.1,line.audioDuration||line.duration||3)*count;
 let at=0;const found=pages.findIndex(p=>{at+=Array.from(p).length;return target<at;}),index=still?Math.min(pages.length-1,Number(line.subtitlePage||0)):found<0?pages.length-1:found;return pages[index]||pages.at(-1)||'';
}
export function captionPageInfo(line,local,still=false,mode='zh',limit=undefined,options=null){
 const source=mode==='original'?line.text:(line.translation||line.text||''),saved=line.captionCues;
 const dur=Math.max(.1,Number(line.audioDuration||line.duration||3));
 if(options?.lineMode||options?.sentenceMode){
  const pages=captionSentencePages(source,limit??56);
  if(!pages.length)return {text:'',prevText:null,pageIndex:0,pageStart:0,pageEnd:dur,pages:[]};
  if(mode==='zh'&&saved?.length&&saved.map(c=>c.text).join('')===source){
   const mapped=mapPagesToCueTiming(pages,saved,dur);
   let idx=still?Math.min(mapped.length-1,Number(line.subtitlePage||0)):mapped.findIndex(c=>local>=c.start&&local<c.end);
   if(idx<0){idx=mapped.findLastIndex(c=>c.end<=local);if(idx<0)idx=0;}
   const cue=mapped[idx]||mapped[0];
   return {text:cue?.text||'',prevText:idx>0?mapped[idx-1]?.text||null:null,pageIndex:idx,pageStart:Number(cue?.start??0),pageEnd:Number(cue?.end??dur),pages};
  }
  const lengths=pages.map(p=>Math.max(1,Array.from(p).length)),total=lengths.reduce((s,n)=>s+n,0);
  const starts=[];let acc=0;for(const len of lengths){starts.push(acc/total*dur);acc+=len;}
  const target=Math.max(0,local)/dur*total;
  let at=0;const found=lengths.findIndex(n=>{at+=n;return target<at;});
  const idx=still?Math.min(pages.length-1,Number(line.subtitlePage||0)):found<0?pages.length-1:found;
  return {text:pages[idx]||pages.at(-1)||'',prevText:idx>0?pages[idx-1]:null,pageIndex:idx,pageStart:starts[idx]??0,pageEnd:starts[idx+1]??dur,pages};
 }
 if(mode==='zh'&&saved?.length&&saved.map(c=>c.text).join('')===source){
  let idx=still?Math.min(saved.length-1,Number(line.subtitlePage||0)):saved.findIndex(c=>local>=c.start&&local<c.end);
  if(idx<0){idx=saved.findLastIndex(c=>c.end<=local);if(idx<0)idx=0;}
  const cue=saved[idx]||saved[0];
  return {text:cue?.text||'',prevText:idx>0?saved[idx-1]?.text||null:null,pageIndex:idx,pageStart:Number(cue?.start??0),pageEnd:Number(cue?.end??dur),pages:saved.map(c=>c.text||'')};
 }
 const pages=captionPages(source,limit??17);
 if(!pages.length)return {text:'',prevText:null,pageIndex:0,pageStart:0,pageEnd:dur,pages:[]};
 const lengths=pages.map(p=>Math.max(1,Array.from(p).length)),total=lengths.reduce((s,n)=>s+n,0);
 const starts=[];let acc=0;for(const len of lengths){starts.push(acc/total*dur);acc+=len;}
 const target=Math.max(0,local)/dur*total;
 let at=0;const found=lengths.findIndex(n=>{at+=n;return target<at;});
 const idx=still?Math.min(pages.length-1,Number(line.subtitlePage||0)):found<0?pages.length-1:found;
 return {text:pages[idx]||pages.at(-1)||'',prevText:idx>0?pages[idx-1]:null,pageIndex:idx,pageStart:starts[idx]??0,pageEnd:starts[idx+1]??dur,pages};
}
const BODY={calm:['wait','wait2','wait3'],happy:['smile1','smile2','wait'],shy:['shy1','shy2','smile2'],sad:['sad1','sad2','cry1','wait4'],angry:['anger1','anger2','think'],thinking:['think','think1','think2','wait4'],surprised:['surp1','surp2','wait']};
const FACE={calm:['face_wait','blank'],happy:['face_smile','face_smile1'],shy:['face_shy','face_shy2'],sad:['face_sad','face_cry'],angry:['face_anger','face_anger1'],thinking:['face_serious','face_wait'],surprised:['face_surp']};
const SILENT_REACTION_FACE={calm:['face_serious','face_shy','face_surp'],happy:['face_smile1','face_shy'],shy:['face_shy2','face_surp'],sad:['face_sad','face_cry'],angry:['face_anger1','face_serious'],thinking:['face_serious','face_sad'],surprised:['face_surp','face_shy']};
const hash=s=>Array.from(s).reduce((a,c)=>(a*31+c.codePointAt(0))>>>0,0);
export function performanceBeat(line,local){
 const segments=line.speechSegments?.length?line.speechSegments:[{start:0,end:line.audioDuration||line.duration||3,text:line.text||''}];
 let index=segments.findIndex(s=>local>=s.start&&local<s.end);if(index<0){index=segments.findLastIndex(s=>s.start<=local);if(index<0)index=0;}const segment=segments[index];
 const part=0,text=segment.text||'',tags=segment.taggedText||'';let mood=segment.emotionHint||line.deliveryEmotion||line.emotion||'calm';
 if(/\[(surprised)\]/.test(tags)||/^(?:…)*(?:えっ?|はっ?)[！？?]/.test(text))mood='surprised';
 else if(/\[(angry|shouting)\]/.test(tags))mood='angry';else if(/\[(relaxed|happy|grateful)\]/.test(tags))mood='happy';else if(/\[(sad|worried|upset)\]/.test(tags))mood='sad';
 if(segment.emotionHint||line.deliveryEmotion)mood=segment.emotionHint||line.deliveryEmotion;
 const start=segment.start,key=`${line.id}/${index}`,stress=/[！？!]/.test(text),affirm=/ありがとう|よかった|うん|はい|大丈夫/.test(text),deny=/ない|いや|ダメ|駄目/.test(text);
 return {key,index,part,start,segment,mood,stress,nod:affirm?'yes':deny&&stress?'no':null};
}
const PRESET_ALIAS={luka:'luca'};
export function degradeListenerFace(face,animations){
 if(face&&/^face_cry\d*$/.test(face)&&animations?.has?.('face_sad'))return 'face_sad';
 return face;
}
function isActorAbsentOnLine(line,actor){
 if(!line)return false;
 if(line.hideCast===true)return true;
 if(Array.isArray(line.activeCast)&&!line.activeCast.some(c=>(typeof c==='string'?c:(c?.character||c?.idol))===actor))return true;
 if(Array.isArray(line.actorCues)&&line.actorCues.some(c=>(c?.character||c?.who)===actor&&(c.hidden===true||c.preset==='fade_out'||c.do==='exit')))return true;
 return false;
}
function pickMoodFace(mood,animations,preset=null){
 if(preset?.face&&animations.has(preset.face))return preset.face;
 const list=(FACE[mood]||FACE.calm).filter(n=>animations.has(n));
 return list[0];
}
export function resolveListenerState(entries,actor,currentLine,now,animations,{actingPresets=null,presetByLine=null}={}){
 if(!actor||!animations)return null;
 const list=Array.isArray(entries)&&entries.length?entries:(currentLine?[{start:0,end:Number(currentLine.duration||3),data:currentLine}]:[]);
 const actorPreset=actingPresets?resolveActorPresets(actingPresets,actor):null;
 let persisted=null;
 let matched=false;
 for(const entry of list){
  const l=entry?.data;if(!l)continue;
  const isCurrent=Boolean(currentLine&&l.id===currentLine.id);
  if(!isCurrent&&!matched&&entry.start>now+1e-6)break;
  const absent=isActorAbsentOnLine(l,actor);
  if(absent){persisted=null;}
  if(!isCurrent){
   if(!absent&&l.speaker===actor){
    const endLocal=Math.max(0,Number(l.audioDuration||l.duration||3)-1e-3);
    const b=performanceBeat(l,endLocal);
    const dir=actingCueAt(l,endLocal);
    let f;
    if(l.faceManual&&l.face){f=l.face;}
    else if(dir?.face&&animations.has(dir.face)){f=dir.face;}
    else if(actorPreset){
     const lp=presetByLine?.get?.(l.id)||selectActingPreset(actorPreset,b.mood,animations,{seed:`${actor}/${l.id}`});
     const p=lp&&lp.mood===b.mood?lp:selectActingPreset(actorPreset,b.mood,animations,{prevPreset:lp,seed:`${actor}/${l.id}/${b.index}`});
     f=pickMoodFace(b.mood,animations,p);
    }else{
     const faces=(FACE[b.mood]||FACE.calm).filter(n=>animations.has(n));
     f=b.mood==='sad'&&l.voiceStyle==='crying'&&animations.has('face_cry')?'face_cry':faces[0];
     if(l.actingProfile&&Number(l.phase||0)<2){
      if(l.face==='face_cry'&&animations.has('face_cry'))f='face_cry';
      else if(b.segment.characterIntent==='covering-insecurity'&&animations.has('face_bitter_smile'))f='face_bitter_smile';
      else if(l.face==='face_sad'&&['thinking','sad','angry'].includes(b.mood)&&animations.has('face_sad'))f='face_sad';
     }
    }
    persisted={mood:b.mood,face:degradeListenerFace(f,animations),body:null,fromLineId:l.id,source:'spoken'};
   }
   const st=!absent&&l.actorStates&&typeof l.actorStates==='object'?l.actorStates[actor]:null;
   if(st&&typeof st==='object'){
    const m=st.emotion||persisted?.mood||'calm';
    const rawFace=st.face&&animations.has(st.face)?st.face:pickMoodFace(m,animations,actorPreset?selectActingPreset(actorPreset,m,animations,{seed:`${actor}/${l.id}/listener`}):null);
    const bd=st.body&&animations.has(st.body)?st.body:(st.body===null?null:(persisted?.body||null));
    persisted={mood:m,face:degradeListenerFace(rawFace,animations),body:bd,fromLineId:l.id,source:'explicit'};
   }
  }else{
   matched=true;
   const st=!absent&&l.actorStates&&typeof l.actorStates==='object'?l.actorStates[actor]:null;
   if(st&&typeof st==='object'){
    const m=st.emotion||persisted?.mood||'calm';
    const rawFace=st.face&&animations.has(st.face)?st.face:pickMoodFace(m,animations,actorPreset?selectActingPreset(actorPreset,m,animations,{seed:`${actor}/${l.id}/listener`}):null);
    const bd=st.body&&animations.has(st.body)?st.body:(st.body===null?null:(persisted?.body||null));
    persisted={mood:m,face:degradeListenerFace(rawFace,animations),body:bd,fromLineId:l.id,source:'explicit'};
   }
   break;
  }
 }
 return persisted;
}
export class PerformanceLink{
 constructor(){this.states=new WeakMap();this.presetCache=new Map();}
 async loadPresets(actorId,option){
  if(!option)return null;
  if(typeof option==='object')return resolveActorPresets(option,actorId);
  if(option!==true||typeof fetch!=='function')return null;
  const norm=PRESET_ALIAS[actorId]||actorId;
  if(!norm)return null;
  if(!this.presetCache.has(norm)){
   this.presetCache.set(norm,fetch(`/media/library/acting-presets/${encodeURIComponent(norm)}.json`).then(r=>r.ok?r.json():null).catch(()=>null));
  }
  return this.presetCache.get(norm);
 }
 apply(engine,line,local,{speaker=true,enabled=true,intensity=.65,forcedSpeaking=false,strictLipSync=false,inPreGap=false,rawLocal=local,timelineTime=null,sceneId='default',sceneEntries=null,actorId=null,microEnabled=false,listenerTarget=null,mirror=false,motionPolicy=null,silentLineReaction=false,listenerPersist=false,actingPresets=null}={}){
  const pose=engine.pose;if(!pose)return;
  let state=this.states.get(engine);const fresh=!state;if(!state){state={key:'',last:timelineTime??local,mouth:false,hold:0,autoBase:0,lastNod:-100};this.states.set(engine,state);}
  if(timelineTime===null&&state.lineId&&state.lineId!==line.id)state.autoBase=state.last+.001-local;
  const now=timelineTime??state.autoBase+local,sceneChanged=state.sceneId!==sceneId,seek=!sceneChanged&&(now<state.last-1e-4||now-state.last>.5);
  if(sceneChanged){state.nodKey=null;state.nod=null;state.lastNod=-100;}
  const beat=performanceBeat(line,local),entries=sceneEntries||[{start:state.autoBase,end:state.autoBase+Number(line.duration||3),data:line}];
  const directed=speaker&&enabled?actingCueAt(line,local):null;
  const actor=actorId||line.speaker;
  const actorPresetData=actingPresets?resolveActorPresets(actingPresets,actor):null;
  const planKey=sceneId+'|'+actor+'|'+engine.pose.url+'|'+JSON.stringify(entries.map(e=>[e.start,e.end,e.data.id,e.data.speaker,e.data.phase,e.data.emotion,e.data.voiceStyle,e.data.deliveryIntent,e.data.deliveryEmotion,e.data.motionManual,e.data.motion,e.data.text,e.data.translation,e.data.speechSegments?.map(s=>[s.start,s.end,s.text,s.taggedText,s.emotionHint,s.actingIntent]),motionPolicy==='caption-cued'?e.data.captionCues?.map(c=>[c.start,c.end,c.sourceJapanese||c.text]):null]))+'|'+(motionPolicy||'')+(entries.some(e=>e.data.actingCues?.length)?'|acting:'+JSON.stringify(entries.map(e=>e.data.actingCues||null)):'')+(actorPresetData?'|presets:'+(actorPresetData.character||actor):'');
  if(state.planKey!==planKey){state.plan=buildMotionPlan(entries,actor,pose.animations,actorPresetData?{policy:motionPolicy,actingPresets:actorPresetData}:{policy:motionPolicy});state.planKey=planKey;}
  const cue=motionAt(state.plan,now),restore=seek||(fresh||sceneChanged)&&now-cue.at>.5;
  let amplitude=0,speaking=false;
  if(strictLipSync===true){
    const reset=sceneChanged||seek||state.lineId!==line.id;
    if(reset)state.hold=0;
    if(!speaker||inPreGap||rawLocal<0||rawLocal>=Number(line.audioDuration||line.duration||0)){
      state.hold=0;
    }else{
      const env=line.envelope||[],idx=Math.floor(rawLocal/.04);
      amplitude=Math.max(env[idx]||0,(env[idx-1]||0)*.7);
      if(amplitude>.075){
        state.hold=now+.035;
        speaking=true;
      }else{
        speaking=!reset&&state.mouth&&(amplitude>=.045||now<state.hold);
      }
    }
  }else{
    amplitude=speaker?Math.max(...(line.envelope||[]).slice(Math.max(0,Math.floor(local/.04)-1),Math.floor(local/.04)+2),0):0;
    if(amplitude>.08)state.hold=now+.075;
    speaking=speaker&&(forcedSpeaking||amplitude>.035&&now<state.hold);
  }
  const listenerState=listenerPersist&&!speaker&&enabled?resolveListenerState(entries,actor,line,now,pose.animations,{actingPresets:actorPresetData,presetByLine:state.plan?.presetByLine}):null;
  const mood=speaker?beat.mood:(listenerState?.mood||'calm');let nod=null;
  const pleading=beat.segment.actingIntent==='pleading'||line.deliveryIntent==='pleading'||line.voiceStyle==='crying';
  if(enabled&&intensity>.3&&speaker&&beat.nod&&!(pleading&&beat.nod==='no')&&local-beat.start>.18&&state.nodKey!==line.id&&now-state.lastNod>=Number(line.actingProfile?.minHeadCueGap||7)){state.nodKey=line.id;state.lastNod=now;state.nod={kind:beat.nod,id:sceneId+'/'+line.id,strength:microEnabled?.55:1};}
  if(state.nodKey===line.id)nod=state.nod;
  const manualKey=speaker?[line.motionManual?line.motion:'',line.faceManual?line.face:'',line.mouthManual?line.mouth:''].filter(Boolean).join('|'):'';
  const eventKey=(enabled?cue.id:`${line.id}/manual`)+(manualKey?'|'+manualKey:'');
  if(state.key!==eventKey||restore){
   const body=directed&&(directed.motion||directed.intent)?cue.name:speaker&&(line.motionManual||!enabled)?line.motion:cue.name;
   state.body=body;
   state.key=eventKey;
  }
  const bodyOut=listenerState?.body&&pose.animations.has(listenerState.body)?listenerState.body:state.body;
  const faces=(FACE[mood]||FACE.calm).filter(n=>pose.animations.has(n));
  if(speaker&&enabled&&actorPresetData&&!line.faceManual){
   const linePreset=state.plan?.presetByLine?.get?.(line.id)||null;
   const activePreset=linePreset&&linePreset.mood===mood?linePreset:selectActingPreset(actorPresetData,mood,pose.animations,{prevPreset:linePreset,seed:`${actor}/${line.id}/${beat.index}`});
   state.face=activePreset&&pose.animations.has(activePreset.face)?activePreset.face:faces[0];
  }else if(listenerState){
   state.face=listenerState.face&&pose.animations.has(listenerState.face)?listenerState.face:degradeListenerFace(faces[0],pose.animations);
  }else{
   state.face=speaker&&(line.faceManual||!enabled)?line.face:mood==='sad'&&line.voiceStyle==='crying'&&pose.animations.has('face_cry')?'face_cry':faces[0];
   if(speaker&&enabled&&line.actingProfile&&!line.faceManual&&Number(line.phase||0)<2){
    if(line.face==='face_cry'&&pose.animations.has('face_cry'))state.face='face_cry';
    else if(beat.segment.characterIntent==='covering-insecurity'&&pose.animations.has('face_bitter_smile'))state.face='face_bitter_smile';
    else if(line.face==='face_sad'&&['thinking','sad','angry'].includes(mood)&&pose.animations.has('face_sad'))state.face='face_sad';
   }
  }
  if(silentLineReaction&&speaker&&enabled&&!line.faceManual){
   const raw=String(line.translation||line.text||'').trim().replace(/^[（(]|[）)]$/g,'').trim();
   const lineDur=Math.max(.5,Number(line.duration||1.8));
   if(raw&&/^[…\.・·]+$/.test(raw)&&local>=Math.min(.45,lineDur*.35)){
    const react=(SILENT_REACTION_FACE[mood]||SILENT_REACTION_FACE.calm).find(n=>n!==state.face&&pose.animations.has(n));
    if(react)state.face=react;
   }
  }
  if(directed?.face&&pose.animations.has(directed.face))state.face=directed.face;
  const micro=enabled&&microEnabled?microActing(line,local,now,actor,{speaker,mood,intensity,sceneId,listenerTarget,mirror}):null;
  const blink=enabled&&(micro?micro.blink:mood!=='surprised'&&((now+hash(String(actor))%19/7)%4.4)<.12)&&pose.animations.has('face_close');
  const layeredBlink=!!(micro&&pose.microBlink);
  const directedEye=directed?.eye&&directed.eye!=='auto'?directed.eye:null;
  const gaze=micro?.gaze??(directedEye?(mirror&&directedEye!=='front'?directedEye==='left'?'right':'left':directedEye):undefined);
  const direction={mood,body:bodyOut,face:blink&&!layeredBlink?'face_close':state.face,speaking,looking:enabled&&speaker&&beat.stress&&local-beat.start<1.5,nod:nod||micro?.headGesture,performanceTime:now,cueId:cue.id,gaze,microRoll:micro?.roll||0,blink:layeredBlink&&blink};
  if(restore&&engine.seekBody)engine.seekBody(pose,cue,now);
  engine.direct(direction,false);
  if(state.blink!==blink){if(!layeredBlink){const faceEntry=pose.state.getCurrent(1);if(faceEntry)faceEntry.mixDuration=blink?.05:.1;}state.blink=blink;}
  const current=pose.state.getCurrent(0);if(current)current.mixDuration=.35+.2*(1-intensity);
  if(line.mouth&&line.mouthManual&&state.mouth!==speaking){const entry=pose.state.setAnimation(5,line.mouth,speaking);entry.mixDuration=.08;if(!speaking)entry.animationEnd=0;}
  // direct() sets a 100 ms mouth crossfade even for a frozen closed pose.
  if(strictLipSync===true){
    const mouth=pose.state.getCurrent(5);
    if(mouth)mouth.mixDuration=0;
  }
  if(restore){for(const track of [1,3,5]){const entry=pose.state.getCurrent(track);if(entry){const d=Math.max(.01,entry.animation.duration);entry.trackTime=track===5&&!speaking?0:Math.max(0,now)%d;}}}
  state.last=now;state.lineId=line.id;state.sceneId=sceneId;state.mouth=speaking;return {...beat,speaking,amplitude,body:bodyOut,stance:cue.intent,bodyCueId:cue.id,bodyHeldFor:Math.max(0,now-cue.at),motionAudit:state.plan.audit,micro};
 }
}
