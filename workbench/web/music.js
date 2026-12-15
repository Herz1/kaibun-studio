import {timeline} from './stage.js';

export function musicEvents(project){
  const timing=timeline(project),byId=new Map(timing.items.map(e=>[e.data.id,e])),events=[],drops=[];
  const add=(start,value,volume)=>events.push({start,url:value.musicMuted?'':value.url,volume:Number(value.volume??volume),...Object.fromEntries(['fadeOut','fadeIn','hardCut'].filter(k=>k in value).map(k=>[k,value[k]]))});
  const drop=(start,value)=>{const duration=Number(value.duration??value.seconds??0);if(duration>0)drops.push({start:Math.max(0,start),end:Math.min(timing.total,start+duration),fadeOut:Number(value.fadeOut??.08),hardCut:!!value.hardCut});};
  for(const span of timing.scenes){
    const scene=project.scenes[span.scene];
    if(scene.bgm||scene.musicMuted||project.continuousMusic===false)add(span.start,{...scene,url:scene.bgm??null},scene.bgmVolume??.25);
    for(const cue of scene.musicCues||[]){const e=byId.get(cue.lineId),start=e?e.start+Number(cue.offset||0):span.start+Number(cue.at||0);add(Math.max(span.start,Math.min(span.end,start)),cue,scene.bgmVolume??.25);}
    for(const d of scene.musicDrops||[])drop((byId.get(d.lineId)?.start??span.start)+Number(d.offset||0),d);
    for(const line of scene.lines)for(const d of line.musicDrops||[])drop(byId.get(line.id).start+Number(d.offset||0),d);
  }
  let sorted=[...new Map(events.map(e=>[e.start.toFixed(6),e])).values()].sort((a,b)=>a.start-b.start);const first=sorted.find(e=>e.url&&e.volume>0);
  if(project.continuousMusic!==false&&first&&sorted[0].start>0)sorted.unshift({...first,start:0});
  if(drops.length){const boundaries=[...new Set([...sorted.map(e=>e.start),...drops.flatMap(d=>[d.start,d.end])])].sort((a,b)=>a-b);sorted=boundaries.filter(at=>at<timing.total).map(at=>{const base=[...sorted].reverse().find(e=>e.start<=at)||{url:'',volume:0},active=drops.filter(d=>d.start<=at&&at<d.end),event={...base,start:at};if(active.length)Object.assign(event,{url:'',musicMuted:true,fadeOut:Math.min(...active.map(d=>d.fadeOut)),hardCut:active.some(d=>d.hardCut)});else if(drops.some(d=>d.end===at))event.fadeIn=.08;return event;});}
  const merged=[];for(const e of sorted){e.volume=Math.max(0,Math.min(.6,e.volume));const prev=merged.at(-1);if(prev&&prev.url===e.url&&prev.volume===e.volume&&!['hardCut','fadeOut','fadeIn'].some(k=>k in e))continue;merged.push(e);}
  return merged.map((e,i)=>({...e,end:merged[i+1]?.start??timing.total}));
}

export function musicEnvelope(events,index,total,crossfade=2){
  const event=events[index],before=events[index-1],after=events[index+1],audible=e=>!!(e?.url&&e.volume>0),overlap=Math.min(crossfade/2,Math.max(.01,(event.end-event.start)/4));
  const incoming=event.hardCut||'fadeIn' in event||'fadeOut' in event||!audible(before),outgoing=after?.hardCut||'fadeOut' in (after||{})||'fadeOut' in event||!audible(after);
  const start=Math.max(0,event.start-(index&&!incoming?overlap:0)),end=Math.min(total,event.end+(after&&!outgoing?overlap:0)),length=end-start;
  return {start,end,fadeIn:!index||event.hardCut?0:Math.min(length/2,Number(event.fadeIn??overlap*2)),fadeOut:after?.hardCut?0:Math.min(after?length/2:length,Number(after?.fadeOut??event.fadeOut??(after?overlap*2:1.5)))};
}

export class MusicPlayer{
  constructor(){this.buffers=new Map();this.slots=new Map();this.version=0;this.signature='';}
  stop(){this.version++;for(const slot of this.slots.values())for(const node of slot.nodes||[])try{node.stop();}catch{}this.slots.clear();this.signature='';}
  async buffer(url){
    if(!this.buffers.has(url))this.buffers.set(url,fetch(url).then(r=>{if(!r.ok)throw new Error('音乐读取失败');return r.arrayBuffer();}).then(b=>this.context.decodeAudioData(b)));
    const value=await this.buffers.get(url);
    while(this.buffers.size>3){const key=this.buffers.keys().next().value;if(key===url)break;this.buffers.delete(key);}
    return value;
  }
  sync(project,time,catalog,rate=1){
    const events=musicEvents(project),signature=JSON.stringify(events);
    if(signature!==this.signature){this.stop();this.signature=signature;}
    if(!this.context){this.context=new AudioContext();this.presence=this.context.createBiquadFilter();this.presence.type='peaking';this.presence.frequency.value=2300;this.presence.Q.value=.75;this.duck=this.context.createGain();this.presence.connect(this.duck).connect(this.context.destination);}
    this.context.resume();const timing=timeline(project),total=timing.total,version=this.version,mix=project.mixSettings||{};
    this.presence.gain.setTargetAtTime(mix.ducking?Number(mix.musicPresenceDb??-2.8):0,this.context.currentTime,.05);
    const entry=timing.items.find(e=>time>=e.start&&time<e.start+Number(e.data.audioDuration||0));let rms=0;
    if(entry){const line=entry.data,index=Math.floor((time-entry.start)/.04),raw=Math.max(...(line.envelope||[]).slice(Math.max(0,index-1),index+2),0),scale=Number.isFinite(line.audioInputLufs)?10**((-17.73-line.audioInputLufs)/20):1;rms=raw*4500/32768*scale;}
    const over=Math.max(0,20*Math.log10(Math.max(.00001,rms)/Number(mix.threshold??.06))),db=mix.ducking?Math.min(9,over*(1-1/Number(mix.ratio??2.5))):0,target=10**(-db/20);
    this.duck.gain.setTargetAtTime(target,this.context.currentTime,target<this.duck.gain.value?Number(mix.attackMs??25)/1000:Number(mix.releaseMs??550)/1000);
    const visible=events.map((e,i)=>({...e,index:i})).filter(e=>e.url&&e.volume>0&&e.start-1<=time+3&&e.end+1>time);
    const wanted=new Set(visible.map(e=>e.index));
    for(const [key,slot] of this.slots)if(!wanted.has(key)){for(const node of slot.nodes||[])try{node.stop();}catch{}this.slots.delete(key);}
    for(const event of visible){
      if(this.slots.has(event.index))continue;
      const slot={nodes:[]};this.slots.set(event.index,slot);
      const sound=catalog.sounds.find(s=>s.url===event.url),url=sound?.previewUrl||event.url;
      const requested=performance.now()/1000;
      this.buffer(url).then(buffer=>{
        if(version!==this.version||this.slots.get(event.index)!==slot)return;
        const now=time+(performance.now()/1000-requested)*rate,{start,end,fadeIn,fadeOut}=musicEnvelope(events,event.index,total);
        const fade=Math.min(2,buffer.duration/4),step=buffer.duration-fade,count=Math.max(1,Math.ceil((end-start-fade)/step));
        const eventGain=t=>{let value=event.volume;if(start>0&&fadeIn>0)value*=Math.sin(Math.PI/2*Math.max(0,Math.min(1,(t-start)/fadeIn)));if(fadeOut>0){const f=Math.max(0,Math.min(1,(end-t)/fadeOut));value*=end<total?Math.sin(Math.PI/2*f):f;}return value;};
        for(let k=0;k<count;k++){
          const begins=start+k*step,finishes=Math.min(end,begins+buffer.duration);if(finishes<=now)continue;
          const from=Math.max(now,begins),length=finishes-from,source=this.context.createBufferSource(),gain=this.context.createGain();source.buffer=buffer;source.playbackRate.value=rate;source.connect(gain).connect(this.presence);
          const curve=new Float32Array(Math.max(2,Math.ceil(length*30)));
          for(let j=0;j<curve.length;j++){const t=from+length*j/(curve.length-1);let value=eventGain(t);if(k>0)value*=Math.sin(Math.PI/2*Math.max(0,Math.min(1,(t-begins)/fade)));if(k+1<count)value*=Math.sin(Math.PI/2*Math.max(0,Math.min(1,(begins+buffer.duration-t)/fade)));curve[j]=value;}
          const at=this.context.currentTime+Math.max(0,from-now)/rate;gain.gain.setValueCurveAtTime(curve,at,length/rate);source.start(at,from-begins,length);slot.nodes.push(source);source.onended=()=>{source.disconnect();gain.disconnect();};
        }
      }).catch(error=>{this.slots.delete(event.index);console.error(error);});
    }
  }
}
