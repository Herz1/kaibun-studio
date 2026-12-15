// Offline adapter for the exact modules used by stage.js; no DOM or Chromium.
import {buildMotionPlan,motionAt} from './web/motion-plan.js';
import {PerformanceLink} from './web/performance.js';
let input='';for await(const chunk of process.stdin)input+=chunk;
const {scenes,tune=false}=JSON.parse(input),output=[];
const narcissuu=scenes.some(s=>s.settings?.actionRate) ? await import('./narcissuu-motion.mjs') : null;
for(const scene of scenes){
 const {entries,settings={}}=scene,pages=[],events=[];
 const visible=settings.actionRate ? entries.map(e=>narcissuu.visiblePages(e.data,scene.pageMaxChars)) : null;
 if(tune && visible){
  const planned=narcissuu.tuneScene(scene,visible);
  output.push({index:scene.index,events:planned,acting:entries.map(e=>e.data.actingCues||[])});
  continue;
 }
 const pageStarts=entries.flatMap(e=>(e.data.captionCues||[]).map(c=>e.start+c.start));
 const actors=new Map();
 for(const actor of scene.actors){
  const animations=new Map(actor.all.map(n=>[n,{}])),plan=buildMotionPlan(entries,actor.id,animations,{policy:settings.bodyPolicy});
  const link=new PerformanceLink(),engine={pose:{url:actor.outfit,animations,state:{getCurrent:()=>null}},direct:d=>{engine.direction=d;}};
  actors.set(actor.id,{actor,plan,link,engine});
  const times=[...new Set([...plan.cues.map(c=>c.at),...(plan.directedCues||[]).flatMap(c=>[c.at,c.end])])].sort((a,b)=>a-b);
  let previous=null;
  for(const at of times){if(at<scene.start||at>=scene.end)continue;const cue=motionAt(plan,at+1e-7);
   if(cue.id!==previous&&cue.reason!=='listener-idle')events.push({actor:actor.id,at:at-scene.start,name:cue.name,id:cue.id,reason:cue.reason,
    captionAligned:pageStarts.some(start=>Math.abs(start-at)<=.18)});previous=cue.id;
  }
 }
 for(const entry of entries){const line=entry.data,state=actors.get(line.speaker);
  for(const [index,page] of (visible?.[entries.indexOf(entry)]||line.captionCues||[]).entries()){
   let body='—',face='—',eye='—',intent='—',reason='no-standing-actor';
   if(state){const local=page.start+Math.min(.3,Math.max(0,(page.end-page.start)/2)),now=entry.start+local;
    state.link.apply(state.engine,line,local,{speaker:true,enabled:settings.enabled!==false,intensity:settings.intensity??.65,
     timelineTime:now,sceneId:scene.id,sceneEntries:entries,actorId:line.speaker,microEnabled:settings.microActing===true,
     motionPolicy:settings.bodyPolicy,mirror:state.actor.flip});
    const cue=motionAt(state.plan,entry.start+page.start+1e-7),direction=state.engine.direction;
    body=direction.body||'—';face=direction.face||'—';eye=direction.gaze||'auto';intent=cue.intent;reason=cue.reason;
   }
   pages.push({lineId:line.id,speaker:line.speaker,cue:index,start:page.start,end:page.end,at:entry.start+page.start-scene.start,
    text:page.text,body,face,eye,intent,reason});
  }
 }
 if(visible)events.splice(0,events.length,...narcissuu.sentenceEvents(scene,visible));
 const seconds=scene.end-scene.start,count=events.length,aligned=events.filter(e=>e.captionAligned).length;
 output.push({index:scene.index,id:scene.id,name:scene.name,start:scene.start,end:scene.end,actors:scene.actors,pages,events,
  metrics:{seconds,bodyEntries:count,bodyPerMinute:seconds?count*60/seconds:0,captionAlignedShare:count?aligned/count:0,
   captions:pages.length,captionsPerMinute:seconds?pages.length*60/seconds:0}});
}
process.stdout.write(JSON.stringify({scenes:output}));
