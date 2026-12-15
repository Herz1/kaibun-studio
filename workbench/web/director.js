// 导演台 v11：实时舞台 + 时间轴 + 导演指令条 + 分镜抽屉 + 制作看板
// 舞台直接用 stage.js 播放编译后的工程 JSON，不等渲染 MP4。
import {Stage,timeline,locate} from './stage.js';
import {MusicPlayer} from './music.js';

/* 纯逻辑保持在顶部，Node 可直接导入，无需 DOM。 */
const STALE_GUARD_CODES=new Set(['cues-invalidated','acting-cues-invalidated']);

export function guardItemKind(item){
  const code=item?.code||'';
  if(code==='outfit-missing-action') return 'missing';
  if(STALE_GUARD_CODES.has(code)) return 'stale';
  return 'block';
}

export function summarizePrecheck(precheck){
  const raw=Array.isArray(precheck?.blockers)?precheck.blockers:[];
  const missing=[], stale=[], other=[];
  for(const item of raw){
    const kind=guardItemKind(item);
    const entry={...item,kind,icon:kind==='stale'?'◇':'●'};
    if(kind==='missing') missing.push(entry);
    else if(kind==='stale') stale.push(entry);
    else other.push(entry);
  }
  const total=raw.length;
  const hasBlock=missing.length>0||other.length>0;
  const level=total===0?'none':hasBlock?'block':'warn';
  const icon=total===0?'✓':hasBlock?'●':'◇';
  const parts=[];
  if(missing.length) parts.push(`衣装缺动作 ${missing.length}`);
  if(stale.length) parts.push(`演出已作废 ${stale.length}`);
  if(other.length) parts.push(`其它阻断 ${other.length}`);
  const summary=total===0?'可以导出':`${total} 处需要处理${parts.length?' · '+parts.join(' · '):''}`;
  const exportLabel=total>0?`导出成片 · ${total} 项待处理`:'导出成片';
  return {
    ok:total===0,
    total,
    level,
    icon,
    counts:{missing:missing.length,stale:stale.length,other:other.length},
    parts,
    summary,
    exportLabel,
    items:[...missing,...other,...stale],
  };
}

export function mergeTimelineMarks(rawMarks,trackWidth=800,minGapPx=4){
  const list=Array.isArray(rawMarks)?rawMarks:[];
  const width=Number(trackWidth)>0?Number(trackWidth):800;
  const gap=Number.isFinite(Number(minGapPx))?Math.max(0,Number(minGapPx)):4;
  const byLine=new Map();
  let anon=0;
  for(const m of list){
    if(!m) continue;
    const kind=(m.kind==='missing'||m.kind==='block')?'missing':'stale';
    const ratio=Number.isFinite(Number(m.ratio))
      ?Math.max(0,Math.min(1,Number(m.ratio)))
      :(Number(m.total)>0?Math.max(0,Math.min(1,Number(m.start||0)/Number(m.total))):0);
    const key=m.line?`line:${m.line}`:`anon:${++anon}`;
    const existing=byLine.get(key);
    const msg=String(m.message||'');
    if(!existing){
      byLine.set(key,{
        line:m.line||null,
        sceneIndex:Number.isFinite(Number(m.sceneIndex))?Number(m.sceneIndex):0,
        lineIndex:Number.isFinite(Number(m.lineIndex))?Number(m.lineIndex):0,
        speakerName:String(m.speakerName||''),
        kind,
        ratio,
        message:msg,
        messages:msg?[msg]:[],
      });
    }else{
      if(kind==='missing'&&existing.kind!=='missing'){
        existing.kind='missing';
        if(msg) existing.message=msg;
      }
      if(msg&&!existing.messages.includes(msg)) existing.messages.push(msg);
    }
  }
  const deduped=[...byLine.values()].sort((a,b)=>a.ratio-b.ratio||a.sceneIndex-b.sceneIndex||a.lineIndex-b.lineIndex);
  const clusters=[];
  for(const item of deduped){
    const x=item.ratio*width;
    const prev=clusters[clusters.length-1];
    if(prev&&x-prev.anchorX<gap){
      prev.items.push(item);
      if(item.line&&!prev.lines.includes(item.line)) prev.lines.push(item.line);
      if(item.kind==='missing'&&prev.kind!=='missing'){
        prev.kind='missing';
        prev.primary=item;
      }
    }else{
      clusters.push({
        anchorX:x,
        leftPct:item.ratio*100,
        kind:item.kind,
        primary:item,
        items:[item],
        lines:item.line?[item.line]:[],
      });
    }
  }
  return clusters.map(c=>{
    const count=c.items.length;
    const fmtItem=it=>`第 ${it.sceneIndex+1} 场 · ${it.speakerName||'未知'}：${it.messages.join('；')||it.message||''}`;
    const title=count===1
      ?fmtItem(c.items[0])
      :`合并 ${count} 处${count>4?'（显示前 4 处）':''}\n${c.items.slice(0,4).map(fmtItem).join('\n')}`;
    return {leftPct:c.leftPct,kind:c.kind,count,primary:c.primary,lines:c.lines,items:c.items,title};
  });
}

export function charDiff(before,after){
  const a=Array.from(String(before??''));
  const b=Array.from(String(after??''));
  if(!a.length&&!b.length) return [];
  if(!a.length) return [{type:'ins',text:b.join('')}];
  if(!b.length) return [{type:'del',text:a.join('')}];

  let pre=0;
  const minLen=Math.min(a.length,b.length);
  while(pre<minLen&&a[pre]===b[pre]) pre++;
  let suf=0;
  while(suf<minLen-pre&&a[a.length-1-suf]===b[b.length-1-suf]) suf++;

  const midA=a.slice(pre,a.length-suf);
  const midB=b.slice(pre,b.length-suf);
  const out=[];
  const push=(type,text)=>{
    if(!text) return;
    const prev=out[out.length-1];
    if(prev&&prev.type===type) prev.text+=text;
    else out.push({type,text});
  };

  if(pre>0) push('same',a.slice(0,pre).join(''));
  if(midA.length&&midB.length){
    const m=midA.length, n=midB.length;
    const dp=Array.from({length:m+1},()=>new Int32Array(n+1));
    for(let i=m-1;i>=0;i--){
      const row=dp[i], nextRow=dp[i+1], ch=midA[i];
      for(let j=n-1;j>=0;j--){
        row[j]=ch===midB[j]?nextRow[j+1]+1:(nextRow[j]>=row[j+1]?nextRow[j]:row[j+1]);
      }
    }
    let i=0, j=0;
    while(i<m&&j<n){
      if(midA[i]===midB[j]){push('same',midA[i]);i++;j++;}
      else if(dp[i+1][j]>=dp[i][j+1]){push('del',midA[i]);i++;}
      else{push('ins',midB[j]);j++;}
    }
    while(i<m){push('del',midA[i]);i++;}
    while(j<n){push('ins',midB[j]);j++;}
  }else{
    if(midA.length) push('del',midA.join(''));
    if(midB.length) push('ins',midB.join(''));
  }
  if(suf>0) push('same',a.slice(a.length-suf).join(''));
  return out;
}

export function reorderList(list,fromIndex,toIndex){
  if(!Array.isArray(list)) return [];
  const next=list.slice();
  const n=next.length;
  if(!Number.isInteger(fromIndex)||!Number.isInteger(toIndex)) return next;
  if(fromIndex<0||fromIndex>=n||toIndex<0||toIndex>=n||fromIndex===toIndex) return next;
  const [item]=next.splice(fromIndex,1);
  next.splice(toIndex,0,item);
  return next;
}

export function placementPreviewText(order,nameFn,previewResult,totalBeats=0){
  const list=Array.isArray(order)?order:[];
  const label=id=>typeof nameFn==='function'?String(nameFn(id)||id):String(id);
  const names=list.map(label).join(' ← → ');
  const beats=new Set();
  for(const c of previewResult?.changes||[]){
    if(c?.beat) beats.add(c.beat);
  }
  if(!beats.size){
    for(const op of previewResult?.applied||[]){
      const m=String(op?.path||'').match(/\/beats\/([^/]+)\//);
      if(m) beats.add(m[1]);
    }
  }
  const skipped=Array.isArray(previewResult?.skipped)?previewResult.skipped.length:0;
  const count=beats.size||(previewResult?.applied?.length?Math.max(0,Number(totalBeats||0)-skipped):0);
  const skipNote=skipped>0?`（跳过 ${skipped} 句已锁定）`:'';
  return `站位将改为：${names} · 影响本场 ${count} 句${skipNote}`;
}

export function historyState(revisions){
  const list=Array.isArray(revisions)?revisions:[];
  if(!list.length) return {canUndo:false,undoReason:'',canRedo:false,redoReason:''};
  const latest=list[0];
  const canRedo=Boolean(latest?.undo);
  const redoReason=canRedo?String(latest.reason||'').replace(/^撤销：/,''):'';
  const stack=[];
  for(let i=list.length-1;i>=0;i--){
    const item=list[i];
    if(!item) continue;
    if(item.undo){
      if(stack.length) stack.pop();
    }else{
      const r=String(item.reason||'').replace(/^重做：/,'');
      stack.push(r||'上一步操作');
    }
  }
  const canUndo=stack.length>0;
  const undoReason=canUndo?stack[stack.length-1]:'';
  return {canUndo,undoReason,canRedo,redoReason};
}

const $=s=>document.querySelector(s), $$=s=>[...document.querySelectorAll(s)];
const S={productions:[],id:null,v11:false,projectId:null,project:null,sb:null,catalog:null,stage:null,
  time:0,playing:false,playStart:0,rate:1,si:0,li:0,dim:'sub',resolved:null,resolvedScene:null,
  lanes:new Map(),events:[],source:null,lastFrame:0,busy:false,reloadTimer:0,
  precheck:null,guardOpen:false,precheckLastAt:0,precheckTimer:0,precheckSeq:0,
  revisions:[],histBusy:false,histSeq:0,
  openTicketDiffs:new Set(),expandedTicketDiffs:new Set(),
  outfitCache:new Map(),sceneUI:null,sceneVer:0};
const audio=typeof Audio==='function'?new Audio():null; let audioKey='';
const music=new MusicPlayer();

async function api(path,body){
  const r=await fetch(path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const text=await r.text(); let data=null; try{data=text?JSON.parse(text):null;}catch{data={error:text};}
  if(!r.ok) throw new Error(data?.error||`${r.status} ${path}`);
  return data;
}
function toast(msg,ms=2600,action=null){
  const t=$('#toast'); if(!t) return;
  t.replaceChildren(document.createTextNode(String(msg??'')));
  if(action&&action.label){
    const btn=document.createElement('button');
    btn.type='button';
    btn.className='act';
    btn.textContent=String(action.label);
    btn.onclick=()=>{clearTimeout(toast.t);t.hidden=true;action.onClick?.();};
    t.append(btn);
  }
  t.hidden=false;
  clearTimeout(toast.t);
  toast.t=setTimeout(()=>{t.hidden=true;},ms);
}
const guarded=fn=>(...a)=>Promise.resolve().then(()=>fn(...a)).catch(e=>toast(e.message,5000));
const fmt=t=>{t=Math.max(0,t);const m=Math.floor(t/60),s=t-m*60;return `${String(m).padStart(2,'0')}:${s.toFixed(1).padStart(4,'0')}`;};
const esc=v=>String(v??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));

// ---------- 作品 ----------
async function listProductions(){
  let v11=[]; try{v11=await api('/api/v11/productions');}catch{v11=[];}
  let legacy=[]; try{legacy=await api('/api/review/projects');}catch{}
  const own=new Set(v11.map(p=>p.id));
  S.productions=[...v11.map(p=>({...p,v11:true})),...legacy.filter(p=>!own.has(p.id)).map(p=>({id:p.id,title:p.title,v11:false}))];
  $('#production').innerHTML=
    (v11.length?`<optgroup label="v11 作品">${v11.map(p=>`<option value="${esc(p.id)}">${esc(p.title||p.id)}</option>`).join('')}</optgroup>`:'')+
    `<optgroup label="旧工程（只读预览）">${S.productions.filter(p=>!p.v11).map(p=>`<option value="${esc(p.id)}">${esc(p.title||p.id)}</option>`).join('')}</optgroup>`;
}
async function loadProduction(id){
  stop(); S.id=id; const meta=S.productions.find(p=>p.id===id); S.v11=!!meta?.v11;
  clearTimeout(S.precheckTimer); S.precheckTimer=0; S.precheckLastAt=0; S.precheck=null; S.guardOpen=false;
  S.revisions=[]; S.openTicketDiffs.clear(); S.expandedTicketDiffs.clear(); S.sceneUI=null; S.sceneVer++;
  history.replaceState(null,'',`?id=${encodeURIComponent(id)}`); $('#production').value=id;
  if(S.v11){const p=await api('/api/v11/production?id='+encodeURIComponent(id));S.sb=p.sb;S.state=p.state||null;S.stages=p.stages||{};S.agents=p.agents||null;S.projectId=p.projectId||id;setMode(p.sb?.mode||'semi',false);}
  else{S.sb=null;S.state=null;S.stages=null;S.projectId=id;setMode('manual',false);}
  const sceneTab=document.querySelector('.tabs [data-dim="scene"]');
  if(sceneTab) sceneTab.hidden=!S.v11;
  if(!S.v11&&S.dim==='scene') setDim('sub');
  renderHistoryButtons();
  $('#open-review').href='/review.html?project='+encodeURIComponent(S.projectId);
  await reloadProject(); S.time=0; S.si=S.li=0; S.resolved=null;
  await S.stage.preload(S.project);
  renderTimeline(); selectBeat(0,0); renderGate(); renderBoard(); renderGuards(); connectEvents(); await loadTickets(); $('#export').disabled=!S.v11;
  $('#drawer').classList.toggle('readonly',!S.v11);
  schedulePrecheck();
  refreshHistory();
}
async function reloadProject(){
  const p=await api('/api/project?id='+encodeURIComponent(S.projectId));
  if(!p) throw new Error('工程不存在：'+S.projectId);
  S.project=p; S.timing=timeline(p);
}
function setMode(mode,send=true){
  $$('.mode [data-mode]').forEach(b=>b.setAttribute('aria-checked',String(b.dataset.mode===mode)));
  if(send&&S.v11) patch([{op:'set',path:'mode',value:mode}],'切换制作模式').catch(e=>toast(e.message));
}

// ---------- 播放 ----------
const total=()=>S.timing?.total||0;
function cur(){return S.project?locate(S.project,S.time):null;}
function beatAt(si,li){return S.project?.scenes[si]?.lines?.[li];}
function play(){if(!S.project)return;if(S.time>=total()-0.05)S.time=0;S.playing=true;S.playStart=performance.now()/1000-S.time/S.rate;audioKey='';$('#play').textContent='❚❚';$('#play').setAttribute('aria-label','暂停');}
function stop(){S.playing=false;audio.pause();audioKey='';music.stop();$('#play').textContent='▶';$('#play').setAttribute('aria-label','播放');}
function seek(t){S.time=Math.max(0,Math.min(total(),t));audio.pause();audioKey='';if(S.playing){S.playStart=performance.now()/1000-S.time/S.rate;}syncSelection();}
function syncAudio(){
  const c=cur(); if(!c)return; const l=c.data, off=S.time-c.start, key=`${c.scene}/${c.line}`;
  if(S.time<c.start){audio.pause();audioKey='';}
  else if(audioKey!==key){audio.pause();audioKey=key;const src=l.audioPlayback||l.audio;if(src){audio.src=src;audio.currentTime=Math.max(0,Math.min(off,l.audioDuration||off));audio.play().catch(()=>{});}}
  try{music.sync(S.project,S.time,S.catalog,S.rate);}catch{}
}
function syncSelection(){const c=cur();if(c&&(c.scene!==S.si||c.line!==S.li)){const sc=c.scene!==S.si;if(sc&&S.playing&&S.v11&&c.scene===S.si+1){api('/api/v11/playback',{id:S.id,scene:S.project.scenes[S.si].id,status:'ended'}).catch(()=>{});}S.si=c.scene;S.li=c.line;renderBeat();if(sc)renderGate();}renderHead();}
async function frame(now){
  requestAnimationFrame(frame);
  if(S.busy||!S.stage||!S.project||now-S.lastFrame<33)return; S.lastFrame=now; S.busy=true;
  try{
    if(S.playing){S.time=(performance.now()/1000-S.playStart)*S.rate;if(S.time>=total()){S.time=total();stop();}else syncAudio();syncSelection();}
    await S.stage.draw(S.project,S.time,S.playing?{}:{sceneIndex:S.si,lineIndex:S.li});
    $('#stage-note').hidden=true;
  }catch(e){$('#stage-note').textContent=e.message;$('#stage-note').hidden=false;}
  finally{S.busy=false;}
}

// ---------- 角色 ----------
const who=id=>S.catalog?.characters?.find?.(c=>c.id===id||c.speakers?.includes?.(id));
const nameOf=id=>who(id)?.nameZh||who(id)?.name||({producer:'制作人',president:'社长',narrator:'旁白'}[id])||id;
const colorOf=id=>who(id)?.color||'#8FA3BF';
const avatarOf=id=>who(id)?.avatar||'';
const outfitNameOf=id=>{
  if(!id) return '';
  const o=S.catalog?.outfits?.find?.(x=>x.id===id);
  return o?.nameZh||o?.name||id;
};

// ---------- 撤销 / 重做 ----------
function renderHistoryButtons(){
  const undoBtn=$('#undo'), redoBtn=$('#redo');
  if(!undoBtn||!redoBtn) return;
  const show=Boolean(S.v11);
  undoBtn.hidden=!show;
  redoBtn.hidden=!show;
  if(!show){
    undoBtn.disabled=true; redoBtn.disabled=true;
    return;
  }
  const st=historyState(S.revisions);
  undoBtn.disabled=!st.canUndo||S.histBusy;
  undoBtn.title=st.canUndo?`撤销：${st.undoReason}（Ctrl+Z）`:'没有可撤销的操作';
  redoBtn.disabled=!st.canRedo||S.histBusy;
  redoBtn.title=st.canRedo?`重做：${st.redoReason}（Ctrl+Shift+Z）`:'没有可重做的操作';
}
async function refreshHistory(){
  if(!S.v11||!S.id){S.revisions=[];renderHistoryButtons();return;}
  const id=S.id, seq=++S.histSeq;
  try{
    const list=await api(`/api/v11/revisions?id=${encodeURIComponent(id)}&limit=50`);
    if(id!==S.id||seq!==S.histSeq) return;
    S.revisions=Array.isArray(list)?list:[];
  }catch{
    if(id!==S.id||seq!==S.histSeq) return;
    S.revisions=[];
  }
  renderHistoryButtons();
}
async function doUndo(){
  if(!S.v11||!S.id||S.histBusy) return;
  S.histBusy=true; renderHistoryButtons();
  try{
    const r=await api('/api/v11/undo',{id:S.id});
    S.resolved=null;
    await afterChange();
    const n=Array.isArray(r?.changes)?r.changes.length:0;
    const reason=r?.undone?.reason||'上一步操作';
    toast(`已撤销：${reason} · 改回 ${n} 处`,4000,{label:'重做',onClick:()=>guarded(doRedo)()});
  }finally{
    S.histBusy=false; renderHistoryButtons();
  }
}
async function doRedo(){
  if(!S.v11||!S.id||S.histBusy) return;
  S.histBusy=true; renderHistoryButtons();
  try{
    const r=await api('/api/v11/redo',{id:S.id});
    S.resolved=null;
    await afterChange();
    const n=Array.isArray(r?.changes)?r.changes.length:0;
    const reason=r?.redone?.reason||'上一步操作';
    toast(`已重做：${reason} · 恢复 ${n} 处`,4000,{label:'撤销',onClick:()=>guarded(doUndo)()});
  }finally{
    S.histBusy=false; renderHistoryButtons();
  }
}

// ---------- 时间轴 ----------
const STAGES=['script','direct','voice','align'], STAGE_ZH={script:'台本',direct:'导演',voice:'配音',align:'对齐'};
function stageStates(line){
  const st=S.stages?.[line.id];
  if(st) return STAGES.map(k=>st[k]||'pending');
  const voiced=!!line.audio; return ['done','done',voiced?'done':'pending',voiced?'done':'pending'];
}
function sceneColor(si){
  const count=new Map(); for(const l of S.project.scenes[si].lines||[]) count.set(l.speaker,(count.get(l.speaker)||0)+1);
  const top=[...count].filter(([k])=>k!=='narrator').sort((a,b)=>b[1]-a[1])[0]; return colorOf(top?.[0]);
}
function renderTimeline(){
  const T=S.timing,tot=T.total||1;
  $('#bands').innerHTML=T.scenes.map((s,i)=>`<div class="band" style="left:${s.start/tot*100}%;width:${(s.end-s.start)/tot*100}%;--c:${sceneColor(i)}" title="${esc(S.project.scenes[i].name||'')}"></div>`).join('');
  $('#ticks').innerHTML=T.items.map(e=>{const st=stageStates(e.data);return `<button class="tick" data-s="${e.scene}" data-l="${e.line}" style="left:${e.start/tot*100}%;width:${Math.max(.15,(e.end-e.start)/tot*100)}%;--who:${colorOf(e.data.speaker)}" title="${esc(nameOf(e.data.speaker))}：${esc(e.data.translation||e.data.text||'')}" aria-label="第 ${e.scene+1} 场第 ${e.line+1} 句 · ${st.map((v,i)=>STAGE_ZH[STAGES[i]]+v).join(' ')}">${st.map(v=>`<i class="${v}"></i>`).join('')}<b></b></button>`;}).join('');
  $('#timeline').setAttribute('aria-valuemax',String(Math.round(tot)));
  renderTimelineMarks();
  renderHead();
}
function renderHead(){
  const tot=total()||1; $('#head').style.left=`${S.time/tot*100}%`;
  $('#clock').textContent=`${fmt(S.time)} / ${fmt(tot).slice(0,5)}`; $('#timeline').setAttribute('aria-valuenow',String(Math.round(S.time)));
  const c=cur(); if(!c)return; const l=c.data, off=S.time-c.start;
  const cues=l.captionCues||[]; let page=0; cues.forEach((q,i)=>{if(off>=Number(q.start||0))page=i;});
  $('#ctx').textContent=`第${c.scene+1}场·第${c.line+1}句·${nameOf(l.speaker)}${cues.length>1?`·p${page+1}`:''} ${fmt(S.time)}`;
  $('#ctx').style.setProperty('--who',colorOf(l.speaker));
  $$('.tick.current').forEach(t=>t.classList.remove('current'));
  document.querySelector(`.tick[data-s="${c.scene}"][data-l="${c.line}"]`)?.classList.add('current');
  S.ctx={scene:S.project.scenes[c.scene].id,sceneIndex:c.scene,beat:l.id,line:c.line,page:page+1,t:+off.toFixed(2),time:+S.time.toFixed(2)};
}
function selectBeat(si,li){
  const e=S.timing.items.find(x=>x.scene===si&&x.line===li); if(!e)return;
  S.si=si;S.li=li;seek(e.start+0.001);renderBeat();
}
function stepBeat(d){const items=S.timing.items,i=items.findIndex(x=>x.scene===S.si&&x.line===S.li),n=items[Math.max(0,Math.min(items.length-1,i+d))];if(n)selectBeat(n.scene,n.line);}

// ---------- 分镜抽屉 ----------
const FIELDS={
  sub:[['sub.ja','日文台词','text'],['sub.zh','中文字幕','text'],['sub.fx','字幕动效','select',['','none','typewriter','pop','shake','danmaku']],['sub.emphasis','强调词','list']],
  style:[['style.speakerLabel','显示名','text'],['style.box','对话框皮肤','text']],
  act:[['act.framing','景别','select',['','full','knees','waist','chest']],['act.camera.move','镜头','select',['','push','pull','pan','shake']],['act.camera.to','推到','number',[.9,1.4,.02]],['act.fx','特效','list'],['act.motion','身体动作','text'],['timing.pre','句前留白','number',[0,4,.05]],['timing.post','句后留白','number',[0,4,.05]]],
  face:[['face.expr','表情','select',['','happy','gentle','angry','sad','surprised','shy','cold','yandere','dark','calm']],['face.eye','视线','select',['','auto','camera','away','down','left','right']]],
  voice:[['voice.emotion','情绪','text'],['voice.tags','情绪标签台本','text'],['voice.speed','语速','number',[.7,1.25,.02]],['voice.whisper','低语','bool'],['voice.monologue','独白混响','bool']],
};
const LOCK_ON='<svg viewBox="0 0 16 16" aria-hidden="true"><rect x="3" y="7" width="10" height="7" rx="1.5" fill="currentColor"/><path d="M5 7V5a3 3 0 0 1 6 0v2" fill="none" stroke="currentColor" stroke-width="1.6"/></svg>';
const LOCK_OFF='<svg viewBox="0 0 16 16" aria-hidden="true"><rect x="3" y="7" width="10" height="7" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M5 7V5a3 3 0 0 1 5.8-1" fill="none" stroke="currentColor" stroke-width="1.4"/></svg>';
const SRC_NAME={human:'人',rule:'规则',gemini:'Gemini',claude:'Claude',antigravity:'反重力',codex:'Codex',legacy:'旧工程'};
async function loadResolved(){
  if(!S.v11){S.resolved=null;return;}
  const sid=S.project.scenes[S.si]?.id; if(S.resolvedScene===sid&&S.resolved)return;
  S.resolved=await api(`/api/v11/resolved?id=${encodeURIComponent(S.id)}&scene=${encodeURIComponent(sid)}`); S.resolvedScene=sid;
}
function fieldInfo(beatId,key){
  const r=S.resolved; const b=r?.beats?.[beatId]||r?.[beatId]||null;
  return b?.[key]||b?.fields?.[key]||null;   // {value,source,locked,reason}
}
function legacyValue(line,key){
  const m={'sub.ja':line.text,'sub.zh':line.translation,'face.expr':line.emotion,'face.eye':line.eyeDirection,'voice.emotion':line.voiceStyle,'voice.tags':line.fishText,'timing.pre':line.preGap,'timing.post':line.postGap,'act.motion':line.motion};
  return m[key];
}
async function renderBeat(){
  if(S.dim==='scene'){await renderSceneTab();return;}
  const line=beatAt(S.si,S.li); if(!line){$('#fields').innerHTML='';return;}
  $('#beat-title').innerHTML=`<b>${esc(nameOf(line.speaker))}</b><span>${esc(line.id)}</span>`;
  $('#beat-title').style.setProperty('--who',colorOf(line.speaker));
  try{await loadResolved();}catch(e){S.resolved=null;}
  const rows=FIELDS[S.dim].map(([key,label,type,opt])=>{
    const info=fieldInfo(line.id,key); const value=info?info.value:legacyValue(line,key);
    const src=info?.source||(S.v11?'rule':'legacy'); const locked=!!info?.locked; const auto=src==='rule';
    const id='f-'+key.replace(/\./g,'-'); let control;
    if(type==='select') control=`<select id="${id}" data-key="${key}">${opt.map(o=>`<option value="${o}"${String(value??'')===o?' selected':''}>${o||'自动'}</option>`).join('')}</select>`;
    else if(type==='number') control=`<input id="${id}" data-key="${key}" type="number" min="${opt[0]}" max="${opt[1]}" step="${opt[2]}" value="${value??''}" placeholder="自动">`;
    else if(type==='bool') control=`<input id="${id}" data-key="${key}" type="checkbox"${value?' checked':''}>`;
    else if(type==='list') control=`<input id="${id}" data-key="${key}" data-list="1" value="${esc(Array.isArray(value)?value.join('、'):value??'')}" placeholder="自动">`;
    else control=`<textarea id="${id}" data-key="${key}" rows="${key.includes('ja')||key.includes('zh')||key.includes('tags')?2:1}" placeholder="自动">${esc(value??'')}</textarea>`;
    return `<div class="field${locked?' locked':''}${auto?' auto':''}" data-row="${key}" title="${esc(info?.reason||'')}"><label for="${id}">${label}</label>${control}<span class="src ${src}">${SRC_NAME[src]||src}</span><button class="lock" data-lock="${key}" aria-pressed="${locked}" aria-label="${locked?'解锁':'锁住'}${label}" title="${locked?'已锁：AI 不会改':'锁住这个字段'}">${locked?LOCK_ON:LOCK_OFF}</button></div>`;
  });
  $('#fields').innerHTML=rows.join('')+(S.v11?'':'<p class="hint">旧工程只能预览。用 <code>gws.py prod import &lt;id&gt; --project &lt;旧工程&gt;</code> 导入成 v11 作品后即可细调。</p>');
  renderBeatGuardCards();
}
function readControl(el){
  if(el.type==='checkbox')return el.checked;
  if(el.type==='number')return el.value===''?null:Number(el.value);
  if(el.dataset.list)return el.value.trim()?el.value.split(/[、,，\s]+/).filter(Boolean):null;
  return el.value===''?null:el.value;
}
function beatPath(key){
  const sid=S.project.scenes[S.si].id, bid=beatAt(S.si,S.li).id;
  return `scenes/${sid}/beats/${bid}/${key.replace(/\./g,'/')}`;
}
async function saveField(key,value,reason='导演台手动修改',highlightKey=key){
  if(!S.v11) return;
  const r=await patch([{op:'set',path:beatPath(key),value}],reason);
  if(highlightKey){
    const row=document.querySelector(`[data-row="${highlightKey}"]`);
    if(row){row.classList.remove('missing','saved');void row.offsetWidth;row.classList.add('saved');}
  }
  return r;
}
async function patch(ops,reason){
  const r=await api('/api/v11/patch',{id:S.id,patch:{by:'human',reason,ops}});
  if(r.rejected?.length) toast('未生效：'+r.rejected.map(x=>x.reason).join('；'),5000);
  S.resolved=null; await afterChange(); return r;
}
async function afterChange(){
  const keep=S.time; await reloadProject(); await S.stage.preload(S.project); S.time=Math.min(keep,total());
  try{const p=await api('/api/v11/production?id='+encodeURIComponent(S.id));if(p.sb)S.sb=p.sb;S.state=p.state||S.state;S.stages=p.stages||S.stages;}catch{}
  S.sceneVer++; S.sceneUI=null;
  renderGate();
  renderTimeline(); await renderBeat(); renderTickets(); schedulePrecheck(); refreshHistory();
}

// ---------- 改稿可读差异 ----------
function formatChangeWhere(c){
  const parts=[];
  let sceneIdx=-1;
  if(c?.scene!=null&&S.project?.scenes){
    sceneIdx=S.project.scenes.findIndex(s=>s.id===c.scene);
  }
  if(sceneIdx>=0) parts.push(`第 ${sceneIdx+1} 场`);
  else if(c?.sceneTitle) parts.push(c.sceneTitle);
  else if(c?.scene) parts.push(String(c.scene));

  if(c?.beat&&sceneIdx>=0){
    const li=(S.project.scenes[sceneIdx].lines||[]).findIndex(l=>l.id===c.beat);
    if(li>=0) parts.push(`第 ${li+1} 句`);
  }else if(c?.beat&&S.timing?.items){
    const hit=S.timing.items.find(x=>x.data.id===c.beat);
    if(hit){
      if(!parts.length) parts.push(`第 ${hit.scene+1} 场`);
      parts.push(`第 ${hit.line+1} 句`);
    }
  }
  const sp=c?.speakerName||(c?.speaker?nameOf(c.speaker):'');
  if(sp) parts.push(sp);
  return parts.length?parts.join(' · '):'全片';
}
function formatRejectedWhere(r){
  const p=String(r?.path||'');
  const m=p.match(/^scenes\/([^/]+)(?:\/beats\/([^/]+))?/);
  if(m){
    const fake={scene:m[1],beat:m[2]||null};
    return formatChangeWhere(fake);
  }
  if(r?.beat) return formatChangeWhere({beat:r.beat});
  return p||'—';
}
function fallbackChangesFromApplied(applied){
  return (Array.isArray(applied)?applied:[]).map(a=>{
    const p=String(a?.path||'');
    const m=p.match(/^scenes\/([^/]+)\/beats\/([^/]+)\/(.+)$/);
    const field=m?m[3].replace(/\//g,'.'):p.split('/').slice(-2).join('.');
    return {
      scene:m?m[1]:null,
      beat:m?m[2]:null,
      field,
      label:field||a?.op||'修改',
      before:a?.old==null?'':String(a.old),
      after:a?.value==null?'':(typeof a.value==='string'?a.value:JSON.stringify(a.value)),
      kind:(field==='sub.ja'||field==='sub.zh')?'text':'value',
      beforeRaw:a?.old==null?'':String(a.old),
      afterRaw:a?.value==null?'':String(a.value),
    };
  });
}
function buildChangeListEl(changes,rejected=[],opts={}){
  const list=document.createElement(opts.tag||'div');
  list.className='chg-list';
  if(opts.hidden) list.hidden=true;
  const okItems=(Array.isArray(changes)?changes:[]).map(c=>({rejected:false,data:c}));
  const rjItems=(Array.isArray(rejected)?rejected:[]).map(r=>({rejected:true,data:r}));
  const all=[...okItems,...rjItems];
  const LIMIT=8;
  let expanded=Boolean(opts.expandedAll);

  const renderRows=()=>{
    const frag=document.createDocumentFragment();
    if(!all.length){
      const empty=document.createElement('div');
      empty.className='chg';
      const body=document.createElement('span');
      body.className='chg-where';
      body.textContent='无具体字段差异';
      empty.append(body);
      frag.append(empty);
      list.replaceChildren(frag);
      return;
    }
    const visible=expanded?all:all.slice(0,LIMIT);
    for(const entry of visible){
      const row=document.createElement('div');
      row.className='chg'+(entry.rejected?' rejected':'');
      const lab=document.createElement('span');
      lab.className='chg-label';
      const where=document.createElement('span');
      where.className='chg-where';
      const body=document.createElement('span');
      body.className='chg-body';
      if(entry.rejected){
        const r=entry.data||{};
        const segs=String(r.path||'').split('/').filter(Boolean);
        const tag=segs.length?segs.slice(-1)[0]:'已拦下';
        lab.textContent=tag;
        lab.title=r.path||'已拦下';
        const wText=formatRejectedWhere(r);
        where.textContent=wText;
        where.title=wText;
        body.textContent=`已拦下：${r.reason||'操作被拒绝'}`;
      }else{
        const c=entry.data||{};
        lab.textContent=String(c.label||c.field||'修改');
        lab.title=String(c.field||c.label||'');
        const wText=formatChangeWhere(c);
        where.textContent=wText;
        where.title=wText;
        if(c.kind==='text'){
          const beforeStr=c.beforeRaw??c.before??'';
          const afterStr=c.afterRaw??c.after??'';
          const segs=charDiff(beforeStr,afterStr);
          if(!segs.length){
            body.textContent='（空）';
          }else{
            for(const seg of segs){
              if(seg.type==='same') body.append(document.createTextNode(seg.text));
              else if(seg.type==='del'){
                const del=document.createElement('del');
                del.className='chg-del';
                del.textContent=seg.text;
                body.append(del);
              }else{
                const ins=document.createElement('ins');
                ins.className='chg-ins';
                ins.textContent=seg.text;
                body.append(ins);
              }
            }
          }
        }else if(c.kind==='list'){
          const bStr=String(c.before??'');
          const aStr=String(c.after??'');
          if(bStr&&aStr&&bStr!==aStr){
            const sb=document.createElement('span'); sb.className='chg-before'; sb.textContent=bStr;
            const ar=document.createElement('span'); ar.className='chg-arrow'; ar.textContent='→';
            const sa=document.createElement('span'); sa.className='chg-after'; sa.textContent=aStr;
            body.append(sb,ar,sa);
          }else{
            body.textContent=aStr||bStr||'0 项';
          }
        }else{
          const sb=document.createElement('span'); sb.className='chg-before'; sb.textContent=String(c.before||'')||'（空）';
          const ar=document.createElement('span'); ar.className='chg-arrow'; ar.textContent='→';
          const sa=document.createElement('span'); sa.className='chg-after'; sa.textContent=String(c.after||'')||'（空）';
          body.append(sb,ar,sa);
        }
      }
      row.append(lab,where,body);
      frag.append(row);
    }
    if(all.length>LIMIT){
      const more=document.createElement('button');
      more.type='button';
      more.className='chg-more';
      more.textContent=expanded?'收起 ▴':`还有 ${all.length-LIMIT} 处 ▾`;
      more.onclick=()=>{
        expanded=!expanded;
        opts.onToggleExpand?.(expanded);
        renderRows();
        opts.onResize?.();
      };
      frag.append(more);
    }
    list.replaceChildren(frag);
  };
  renderRows();
  return list;
}

// ---------- 场景页（站位拖拽 + 批量换装） ----------
function sceneCastData(si){
  const scene=S.project?.scenes?.[si];
  if(!scene) return [];
  const sbScene=S.sb?.scenes?.find(s=>s.id===scene.id)||S.sb?.scenes?.[si]||null;
  const map=new Map();
  const ensure=id=>{
    if(!id||id==='narrator') return null;
    if(!map.has(id)){
      const ch=who(id);
      map.set(id,{
        id,
        name:nameOf(id),
        color:colorOf(id),
        avatar:avatarOf(id),
        x:null,
        outfit:'',
        isSilhouette:id==='producer'||id==='president'||!ch?.idolId,
      });
    }
    return map.get(id);
  };

  for(const m of scene.cast||[]){
    const id=m?.character||m?.idol;
    const rec=ensure(id); if(!rec) continue;
    if(m.type==='silhouette') rec.isSilhouette=true;
    if(Number.isFinite(Number(m.x))) rec.x=Number(m.x);
    if(m.outfit) rec.outfit=m.outfit;
  }
  const firstLine=scene.lines?.[0];
  for(const c of firstLine?.actorCues||[]){
    const rec=ensure(c?.character); if(!rec) continue;
    if(Number.isFinite(Number(c.toX))) rec.x=Number(c.toX);
    if(c.outfit) rec.outfit=c.outfit;
  }
  if(sbScene){
    for(const whoId of sbScene.cast||[]) ensure(whoId);
    const seenX=new Set(), seenOutfit=new Set();
    for(const b of sbScene.beats||[]){
      ensure(b.speaker);
      for(const st of b.act?.stage||[]){
        const id=st?.who||st?.character;
        const rec=ensure(id); if(!rec) continue;
        if(!seenX.has(id)&&Number.isFinite(Number(st.x))){rec.x=Number(st.x);seenX.add(id);}
        if(!seenOutfit.has(id)&&st.outfit){rec.outfit=st.outfit;seenOutfit.add(id);}
      }
    }
  }
  const list=[...map.values()];
  list.forEach((m,idx)=>{
    if(!m.outfit&&!m.isSilhouette) m.outfit=who(m.id)?.defaultOutfit||'';
    if(!Number.isFinite(m.x)) m.x=(idx+1)/(list.length+1);
    m.outfitName=m.isSilhouette?'剪影':(outfitNameOf(m.outfit)||'默认衣装');
  });
  list.sort((a,b)=>a.x-b.x);
  return list;
}
function sameOrder(a,b){
  return Array.isArray(a)&&Array.isArray(b)&&a.length===b.length&&a.every((v,i)=>v===b[i]);
}
async function renderSceneTab(force=false){
  const host=$('#fields'), titleEl=$('#beat-title');
  const scene=S.project?.scenes?.[S.si];
  if(!scene){host.replaceChildren();return;}
  const sbScene=S.sb?.scenes?.find(s=>s.id===scene.id)||S.sb?.scenes?.[S.si]||null;
  const sceneTitle=scene.name||sbScene?.title||scene.id;
  titleEl.replaceChildren();
  const tb=document.createElement('b');
  tb.textContent=`第 ${S.si+1} 场 · ${sceneTitle}`;
  const ts=document.createElement('span');
  ts.textContent=`${scene.id} · ${(scene.lines||[]).length} 句`;
  titleEl.append(tb,ts);
  titleEl.style.setProperty('--who',sceneColor(S.si));

  const renderKey=`${S.id}:${scene.id}:${S.sceneVer}`;
  if(!force&&S.sceneUI?.key===renderKey&&host.querySelector('.scene-stage')) return;

  if(!S.v11){
    const hint=document.createElement('p');
    hint.className='hint';
    hint.textContent='旧工程只能预览，导入为 v11 作品后可在场景页调整站位与换装。';
    host.replaceChildren(hint);
    return;
  }

  const members=sceneCastData(S.si);
  if(!members.length){
    const hint=document.createElement('p');
    hint.className='hint';
    hint.textContent='本场暂无出场角色。';
    host.replaceChildren(hint);
    return;
  }

  const memberById=new Map(members.map(m=>[m.id,m]));
  const origOrder=members.map(m=>m.id);
  const baseXs=members.map(m=>m.x).sort((a,b)=>a-b);
  const ui={
    key:renderKey,
    sceneId:scene.id,
    totalBeats:(scene.lines||[]).length,
    origOrder,
    order:origOrder.slice(),
    baseXs,
    positions:Object.fromEntries(members.map(m=>[m.id,m.x])),
    placePreview:null,
    placeError:'',
    placeBusy:false,
    placeSeq:0,
    wardrobeChar:null,
    wardrobeQuery:'',
    applyLater:true,
    pickedOutfit:null,
    outfitPreview:null,
    outfitError:'',
    outfitBusy:false,
    outfitSeq:0,
  };
  S.sceneUI=ui;

  // 1. 迷你舞台 .scene-stage
  const stageEl=document.createElement('div');
  stageEl.className='scene-stage';
  if(scene.background) stageEl.style.backgroundImage=`url("${encodeURI(scene.background)}")`;
  const dotMap=new Map();
  for(const m of members){
    const dot=document.createElement('div');
    dot.className='scene-dot';
    dot.dataset.who=m.id;
    dot.title=m.name;
    dot.style.setProperty('--c',m.color);
    dot.style.left=`${(m.x*100).toFixed(2)}%`;
    const sp=document.createElement('span');
    sp.textContent=Array.from(m.name||m.id)[0]||'?';
    dot.append(sp);
    stageEl.append(dot);
    dotMap.set(m.id,dot);
  }

  const syncDots=(positionsMap=null)=>{
    ui.order.forEach((whoId,idx)=>{
      const dot=dotMap.get(whoId); if(!dot) return;
      const x=positionsMap&&Number.isFinite(Number(positionsMap[whoId]))
        ?Number(positionsMap[whoId])
        :(Number.isFinite(ui.baseXs[idx])?ui.baseXs[idx]:(idx+1)/(ui.order.length+1));
      dot.style.left=`${(x*100).toFixed(2)}%`;
    });
  };

  // 2. 出场人物条 .cast-row
  const castRow=document.createElement('div');
  castRow.className='cast-row';
  const chipMap=new Map();

  // 3. 站位确认条 .scene-confirm
  const placeConfirm=document.createElement('div');
  placeConfirm.className='scene-confirm';
  placeConfirm.hidden=true;

  // 4. 换装面板 .wardrobe
  const wardrobeEl=document.createElement('div');
  wardrobeEl.className='wardrobe';
  wardrobeEl.hidden=true;

  const renderPlaceConfirm=()=>{
    if(sameOrder(ui.order,ui.origOrder)&&!ui.placeError){
      placeConfirm.hidden=true;
      placeConfirm.replaceChildren();
      return;
    }
    placeConfirm.hidden=false;
    placeConfirm.replaceChildren();
    const msg=document.createElement('div');
    msg.className='msg';
    if(ui.placePreview){
      msg.textContent=placementPreviewText(ui.order,nameOf,ui.placePreview,ui.totalBeats);
    }else if(!ui.placeError){
      msg.textContent='正在计算站位变更…';
    }else{
      msg.textContent=`站位将改为：${ui.order.map(nameOf).join(' ← → ')}`;
    }
    const goBtn=document.createElement('button');
    goBtn.type='button';
    goBtn.className='go';
    goBtn.textContent=ui.placeBusy?'应用中…':'应用';
    goBtn.disabled=ui.placeBusy||!ui.placePreview;
    goBtn.onclick=()=>applyPlacement();

    const cancelBtn=document.createElement('button');
    cancelBtn.type='button';
    cancelBtn.textContent='取消';
    cancelBtn.disabled=ui.placeBusy;
    cancelBtn.onclick=()=>resetPlacement();

    placeConfirm.append(msg,goBtn,cancelBtn);

    if(ui.placePreview&&(ui.placePreview.changes?.length||ui.placePreview.rejected?.length)){
      const chgs=ui.placePreview.changes||[];
      const rjs=ui.placePreview.rejected||[];
      const toggle=document.createElement('button');
      toggle.type='button';
      toggle.className='chg-toggle';
      toggle.setAttribute('aria-expanded','false');
      toggle.textContent=`查看 ${chgs.length} 处明细 ▾`;
      const diffEl=buildChangeListEl(chgs,rjs,{hidden:true});
      diffEl.style.flexBasis='100%';
      diffEl.style.margin='4px 0 0';
      toggle.onclick=()=>{
        const open=diffEl.hidden;
        diffEl.hidden=!open;
        toggle.setAttribute('aria-expanded',String(open));
        toggle.textContent=`查看 ${chgs.length} 处明细 ${open?'▴':'▾'}`;
      };
      placeConfirm.append(toggle,diffEl);
    }
    if(ui.placeError){
      const err=document.createElement('div');
      err.className='err';
      err.textContent=ui.placeError;
      placeConfirm.append(err);
    }
  };

  const resetPlacement=()=>{
    ui.order=ui.origOrder.slice();
    ui.placePreview=null;
    ui.placeError='';
    ui.placeSeq++;
    syncChipOrder(false);
    syncDots(ui.positions);
    renderPlaceConfirm();
  };

  const previewPlacement=async()=>{
    if(sameOrder(ui.order,ui.origOrder)){resetPlacement();return;}
    const seq=++ui.placeSeq;
    ui.placePreview=null;
    ui.placeError='';
    renderPlaceConfirm();
    try{
      const r=await api('/api/v11/placement',{id:S.id,scene:ui.sceneId,order:ui.order,preview:true});
      if(S.sceneUI!==ui||seq!==ui.placeSeq) return;
      ui.placePreview=r;
      if(r?.positions) syncDots(r.positions);
      renderPlaceConfirm();
    }catch(e){
      if(S.sceneUI!==ui||seq!==ui.placeSeq) return;
      ui.placeError=e.message||'站位预览失败';
      renderPlaceConfirm();
    }
  };

  const applyPlacement=async()=>{
    if(ui.placeBusy) return;
    ui.placeBusy=true;
    ui.placeError='';
    renderPlaceConfirm();
    try{
      await api('/api/v11/placement',{id:S.id,scene:ui.sceneId,order:ui.order,preview:false});
      S.resolved=null;
      await afterChange();
      toast('已调整站位',4000,{label:'撤销',onClick:()=>guarded(doUndo)()});
    }catch(e){
      if(S.sceneUI!==ui) return;
      ui.placeBusy=false;
      ui.placeError=e.message||'调整站位失败';
      renderPlaceConfirm();
    }
  };

  const syncChipOrder=(animate=true,dragWho=null)=>{
    const beforeRects=new Map();
    if(animate){
      for(const [id,el] of chipMap){
        if(id!==dragWho) beforeRects.set(id,el.getBoundingClientRect());
      }
    }
    for(const id of ui.order){
      const el=chipMap.get(id);
      if(el) castRow.append(el);
    }
    if(animate){
      const movedEls=[];
      for(const [id,first] of beforeRects){
        const el=chipMap.get(id); if(!el) continue;
        const last=el.getBoundingClientRect();
        const dx=first.left-last.left, dy=first.top-last.top;
        if(Math.abs(dx)>0.5||Math.abs(dy)>0.5){
          el.style.transition='none';
          el.style.transform=`translate(${dx}px,${dy}px)`;
          movedEls.push(el);
        }
      }
      if(movedEls.length){
        void castRow.offsetWidth;
        for(const el of movedEls){
          el.style.transition='';
          el.style.transform='';
        }
      }
    }
  };

  // 换装面板渲染与交互
  const renderWardrobe=async()=>{
    for(const [id,chip] of chipMap) chip.classList.toggle('open',id===ui.wardrobeChar);
    if(!ui.wardrobeChar){
      wardrobeEl.hidden=true;
      wardrobeEl.replaceChildren();
      return;
    }
    const charId=ui.wardrobeChar;
    const member=memberById.get(charId);
    wardrobeEl.hidden=false;
    wardrobeEl.replaceChildren();

    const head=document.createElement('div');
    head.className='wardrobe-head';
    const search=document.createElement('input');
    search.type='search';
    search.placeholder=`搜索 ${member?.name||charId} 的衣装…`;
    search.setAttribute('aria-label','搜索衣装');
    search.value=ui.wardrobeQuery;

    const laterLab=document.createElement('label');
    const laterBox=document.createElement('input');
    laterBox.type='checkbox';
    laterBox.checked=ui.applyLater;
    laterLab.append(laterBox,document.createTextNode('同步到后续场'));
    head.append(search,laterLab);

    const grid=document.createElement('div');
    grid.className='wardrobe-grid';

    const confirmEl=document.createElement('div');
    confirmEl.className='scene-confirm';
    confirmEl.hidden=true;

    wardrobeEl.append(head,grid,confirmEl);

    const renderOutfitConfirm=()=>{
      if(!ui.pickedOutfit&&!ui.outfitError){
        confirmEl.hidden=true;
        confirmEl.replaceChildren();
        return;
      }
      confirmEl.hidden=false;
      confirmEl.replaceChildren();
      const picked=ui.pickedOutfit;
      const oName=picked?.nameZh||picked?.name||picked?.id||'';
      const msg=document.createElement('div');
      msg.className='msg';
      if(ui.outfitPreview){
        const scCount=(ui.outfitPreview.affectedScenes||[]).length;
        const btCount=ui.outfitPreview.affectedBeats??0;
        const stopNote=ui.outfitPreview.stoppedAt?'（遇后续人工锁定场停止）':'';
        msg.textContent=`换上『${oName}』· 影响 ${scCount} 场 ${btCount} 句${stopNote}`;
      }else if(!ui.outfitError){
        msg.textContent=`正在预览『${oName}』影响范围…`;
      }else{
        msg.textContent=`换上『${oName}』`;
      }

      const goBtn=document.createElement('button');
      goBtn.type='button';
      goBtn.className='go';
      goBtn.textContent=ui.outfitBusy?'应用中…':'应用';
      goBtn.disabled=ui.outfitBusy||!ui.outfitPreview;
      goBtn.onclick=()=>applyOutfit();

      const cancelBtn=document.createElement('button');
      cancelBtn.type='button';
      cancelBtn.textContent='取消';
      cancelBtn.disabled=ui.outfitBusy;
      cancelBtn.onclick=()=>{
        ui.pickedOutfit=null;
        ui.outfitPreview=null;
        ui.outfitError='';
        ui.outfitSeq++;
        grid.querySelectorAll('.wardrobe-item.picked').forEach(x=>x.classList.remove('picked'));
        renderOutfitConfirm();
      };
      confirmEl.append(msg,goBtn,cancelBtn);

      if(ui.outfitPreview&&(ui.outfitPreview.changes?.length||ui.outfitPreview.rejected?.length)){
        const chgs=ui.outfitPreview.changes||[];
        const rjs=ui.outfitPreview.rejected||[];
        const toggle=document.createElement('button');
        toggle.type='button';
        toggle.className='chg-toggle';
        toggle.setAttribute('aria-expanded','false');
        toggle.textContent=`查看 ${chgs.length} 处明细 ▾`;
        const diffEl=buildChangeListEl(chgs,rjs,{hidden:true});
        diffEl.style.flexBasis='100%';
        diffEl.style.margin='4px 0 0';
        toggle.onclick=()=>{
          const open=diffEl.hidden;
          diffEl.hidden=!open;
          toggle.setAttribute('aria-expanded',String(open));
          toggle.textContent=`查看 ${chgs.length} 处明细 ${open?'▴':'▾'}`;
        };
        confirmEl.append(toggle,diffEl);
      }
      if(ui.outfitError){
        const err=document.createElement('div');
        err.className='err';
        err.textContent=ui.outfitError;
        confirmEl.append(err);
      }
    };

    const previewOutfit=async outfitObj=>{
      ui.pickedOutfit=outfitObj;
      ui.outfitPreview=null;
      ui.outfitError='';
      const seq=++ui.outfitSeq;
      renderOutfitConfirm();
      try{
        const r=await api('/api/v11/outfit',{
          id:S.id,scene:ui.sceneId,character:charId,outfit:outfitObj.id,
          applyLater:ui.applyLater,preview:true,
        });
        if(S.sceneUI!==ui||ui.wardrobeChar!==charId||seq!==ui.outfitSeq) return;
        ui.outfitPreview=r;
        renderOutfitConfirm();
      }catch(e){
        if(S.sceneUI!==ui||ui.wardrobeChar!==charId||seq!==ui.outfitSeq) return;
        ui.outfitError=e.message||'换装预览失败';
        renderOutfitConfirm();
      }
    };

    const applyOutfit=async()=>{
      if(ui.outfitBusy||!ui.pickedOutfit) return;
      ui.outfitBusy=true;
      ui.outfitError='';
      renderOutfitConfirm();
      try{
        await api('/api/v11/outfit',{
          id:S.id,scene:ui.sceneId,character:charId,outfit:ui.pickedOutfit.id,
          applyLater:ui.applyLater,preview:false,
        });
        ui.wardrobeChar=null;
        S.resolved=null;
        await afterChange();
        toast('已换装',4000,{label:'撤销',onClick:()=>guarded(doUndo)()});
      }catch(e){
        if(S.sceneUI!==ui) return;
        ui.outfitBusy=false;
        ui.outfitError=e.message||'换装失败';
        renderOutfitConfirm();
      }
    };

    laterBox.onchange=()=>{
      ui.applyLater=laterBox.checked;
      if(ui.pickedOutfit) previewOutfit(ui.pickedOutfit);
    };

    let outfits=S.outfitCache.get(charId);
    if(!outfits){
      if(member?.isSilhouette){
        outfits=[];
      }else{
        const loading=document.createElement('p');
        loading.className='hint';
        loading.style.gridColumn='1/-1';
        loading.style.margin='4px 0';
        loading.textContent='正在载入衣装列表…';
        grid.replaceChildren(loading);
        try{
          outfits=await api('/api/v11/outfits?character='+encodeURIComponent(charId));
          if(S.sceneUI!==ui||ui.wardrobeChar!==charId) return;
          if(Array.isArray(outfits)) S.outfitCache.set(charId,outfits);
          else outfits=[];
        }catch(e){
          if(S.sceneUI!==ui||ui.wardrobeChar!==charId) return;
          const err=document.createElement('p');
          err.className='hint';
          err.style.gridColumn='1/-1';
          err.style.margin='4px 0';
          err.textContent=e.message||'该角色暂无可用衣装';
          grid.replaceChildren(err);
          return;
        }
      }
    }

    const renderGrid=()=>{
      const q=ui.wardrobeQuery.trim().toLowerCase();
      const filtered=!q?outfits:outfits.filter(o=>
        String(o.nameZh||'').toLowerCase().includes(q)||
        String(o.name||'').toLowerCase().includes(q)||
        String(o.id||'').toLowerCase().includes(q)
      );
      if(!filtered.length){
        const empty=document.createElement('p');
        empty.className='hint';
        empty.style.gridColumn='1/-1';
        empty.style.margin='4px 0';
        empty.textContent=outfits.length?'没有匹配的衣装':'该角色暂无可用 Spine 衣装';
        grid.replaceChildren(empty);
        return;
      }
      const frag=document.createDocumentFragment();
      for(const o of filtered){
        const item=document.createElement('button');
        item.type='button';
        item.className='wardrobe-item';
        if(o.id===member?.outfit) item.classList.add('current');
        if(ui.pickedOutfit?.id===o.id) item.classList.add('picked');
        const label=o.nameZh||o.name||o.id;
        item.title=o.nameZh&&o.name&&o.nameZh!==o.name?`${o.nameZh} / ${o.name}`:label;
        const img=document.createElement('img');
        img.loading='lazy';
        img.alt='';
        if(o.thumbnail) img.src=o.thumbnail;
        const sp=document.createElement('span');
        sp.textContent=label;
        item.append(img,sp);
        item.onclick=()=>{
          grid.querySelectorAll('.wardrobe-item.picked').forEach(x=>x.classList.remove('picked'));
          item.classList.add('picked');
          previewOutfit(o);
        };
        frag.append(item);
      }
      grid.replaceChildren(frag);
    };

    search.oninput=()=>{ui.wardrobeQuery=search.value;renderGrid();};
    renderGrid();
    renderOutfitConfirm();
  };

  // 构建人物芯片 + Pointer 拖拽排位 + Alt+←/→ 键盘排位
  for(const m of members){
    const chip=document.createElement('div');
    chip.className='cast-chip';
    chip.tabIndex=0;
    chip.dataset.who=m.id;
    chip.setAttribute('role','button');
    chip.setAttribute('aria-label',`${m.name}，当前衣装 ${m.outfitName}；拖拽或 Alt+左右方向键调换站位，点击打开换装`);

    if(m.avatar){
      const ava=document.createElement('img');
      ava.className='cast-ava';
      ava.src=m.avatar;
      ava.alt='';
      ava.draggable=false;
      ava.style.setProperty('--c',m.color);
      chip.append(ava);
    }else{
      const ava=document.createElement('div');
      ava.className='cast-ava';
      ava.style.setProperty('--c',m.color);
      ava.style.display='grid';
      ava.style.placeItems='center';
      ava.style.fontWeight='700';
      ava.textContent=Array.from(m.name||m.id)[0]||'?';
      chip.append(ava);
    }

    const txt=document.createElement('div');
    txt.className='cast-txt';
    const nm=document.createElement('span');
    nm.className='cast-name';
    nm.textContent=m.name;
    const of=document.createElement('span');
    of.className='cast-outfit';
    of.textContent=m.outfitName;
    of.title=m.outfitName;
    txt.append(nm,of);

    const grip=document.createElement('span');
    grip.className='cast-grip';
    grip.setAttribute('aria-hidden','true');
    grip.textContent='⋮⋮';

    chip.append(txt,grip);

    // 键盘：Alt+←/→ 换位，Enter/Space 打开换装
    chip.addEventListener('keydown',e=>{
      if(e.altKey&&(e.key==='ArrowLeft'||e.key==='ArrowRight')){
        e.preventDefault();
        const fromIdx=ui.order.indexOf(m.id);
        const toIdx=fromIdx+(e.key==='ArrowLeft'?-1:1);
        if(toIdx<0||toIdx>=ui.order.length) return;
        ui.order=reorderList(ui.order,fromIdx,toIdx);
        syncChipOrder(true);
        syncDots();
        chip.focus();
        previewPlacement();
        return;
      }
      if(!e.altKey&&!e.ctrlKey&&!e.metaKey&&(e.key==='Enter'||e.key===' ')){
        e.preventDefault();
        toggleWardrobe(m.id);
      }
    });

    // Pointer 拖拽与点击区分
    let drag=null;
    chip.addEventListener('pointerdown',e=>{
      if(e.button!==0) return;
      chip.setPointerCapture(e.pointerId);
      const rect=chip.getBoundingClientRect();
      drag={
        pointerId:e.pointerId,
        startX:e.clientX,
        startY:e.clientY,
        baseLeft:rect.left,
        baseTop:rect.top,
        moved:false,
      };
      // 排序时芯片会在 DOM 里移动位置，浏览器可能因此丢掉指针捕获，pointerup 就到不了芯片；
      // 所以在 window 上兜底收尾（finishDrag 自己会忽略重复调用）。
      const onUp=ev=>{window.removeEventListener('pointerup',onUp,true);window.removeEventListener('pointercancel',onUp,true);finishDrag(ev);};
      window.addEventListener('pointerup',onUp,true);
      window.addEventListener('pointercancel',onUp,true);
    });
    chip.addEventListener('pointermove',e=>{
      if(!drag||e.pointerId!==drag.pointerId) return;
      const dx=e.clientX-drag.startX, dy=e.clientY-drag.startY;
      if(!drag.moved){
        if(Math.hypot(dx,dy)<6) return;
        drag.moved=true;
        if(ui.order.length>1) chip.classList.add('dragging');
      }
      if(ui.order.length<=1) return;
      chip.style.transform=`translate(${dx}px,${dy}px)`;

      // 计算目标槽位（支持单行及 flex-wrap 换行）
      const curIdx=ui.order.indexOf(m.id);
      let targetIdx=curIdx;
      for(let i=0;i<ui.order.length;i++){
        const otherId=ui.order[i];
        if(otherId===m.id) continue;
        const otherEl=chipMap.get(otherId); if(!otherEl) continue;
        const r=otherEl.getBoundingClientRect();
        if(e.clientY<r.top-8||e.clientY>r.bottom+8) continue;
        const midX=r.left+r.width/2;
        if(e.clientX<midX){
          targetIdx=i<curIdx?i:i-1;
          break;
        }
        targetIdx=i<curIdx?i+1:i;
      }
      if(targetIdx!==curIdx){
        const prevBox=chip.getBoundingClientRect();
        ui.order=reorderList(ui.order,curIdx,targetIdx);
        syncChipOrder(true,m.id);
        try{chip.setPointerCapture(drag.pointerId);}catch{}
        const nextBox=chip.getBoundingClientRect();
        drag.startX+=nextBox.left-prevBox.left;
        drag.startY+=nextBox.top-prevBox.top;
        chip.style.transform=`translate(${e.clientX-drag.startX}px,${e.clientY-drag.startY}px)`;
        syncDots();
      }
    });
    const finishDrag=e=>{
      if(!drag||e.pointerId!==drag.pointerId) return;
      const wasMoved=drag.moved;
      drag=null;
      try{chip.releasePointerCapture(e.pointerId);}catch{}
      chip.classList.remove('dragging');
      chip.style.transform='';
      if(!wasMoved){
        toggleWardrobe(m.id);
      }else if(ui.order.length>1){
        if(sameOrder(ui.order,ui.origOrder)) resetPlacement();
        else previewPlacement();
      }
    };
    chip.addEventListener('pointerup',finishDrag);
    chip.addEventListener('pointercancel',finishDrag);

    chipMap.set(m.id,chip);
    castRow.append(chip);
  }

  const toggleWardrobe=charId=>{
    if(ui.wardrobeChar===charId){
      ui.wardrobeChar=null;
    }else{
      ui.wardrobeChar=charId;
      ui.wardrobeQuery='';
      ui.applyLater=true;
      ui.pickedOutfit=null;
      ui.outfitPreview=null;
      ui.outfitError='';
      ui.outfitSeq++;
    }
    renderWardrobe();
  };

  host.replaceChildren(stageEl,castRow,placeConfirm,wardrobeEl);
}

// ---------- 守卫提示（预检条 / 时间轴标记 / 动作页卡片 / 导出阻断） ----------
function sbBeat(si,li){
  const scene=S.project?.scenes?.[si], line=beatAt(si,li);
  if(!S.sb||!scene||!line) return null;
  const sbScene=S.sb.scenes?.find(s=>s.id===scene.id)||S.sb.scenes?.[si];
  return sbScene?.beats?.find(b=>b.id===line.id)||null;
}
function guardItemLocation(item){
  if(!item||!S.timing||!S.project) return null;
  if(item.line){
    const hit=S.timing.items.find(x=>x.data.id===item.line);
    if(hit){
      return {
        si:hit.scene,li:hit.line,start:hit.start,line:hit.data,
        whereText:`第 ${hit.scene+1} 场 · 第 ${hit.line+1} 句 · ${nameOf(hit.data.speaker)}`,
      };
    }
  }
  let si=Number.isInteger(item.sceneIndex)?item.sceneIndex:-1;
  if(si<0&&item.scene!=null){
    si=S.project.scenes.findIndex(s=>s.id===item.scene||String(s.id)===String(item.scene));
  }
  if(si>=0&&S.project.scenes[si]){
    const first=S.timing.items.find(x=>x.scene===si);
    if(first){
      return {
        si:first.scene,li:first.line,start:first.start,line:first.data,
        whereText:`第 ${si+1} 场`,
      };
    }
  }
  return null;
}
function guardMissingTarget(field){
  const raw=String(field||'');
  if(raw==='motion') return {key:'act.motion',rowKey:'act.motion',label:''};
  if(raw==='face') return {key:'face.animation',rowKey:null,label:'表情动画'};
  const m=raw.match(/^actingCues\[(\d+)\]\.(motion|face)$/);
  if(m) return {key:`face.cues.${m[1]}.${m[2]}`,rowKey:null,label:`句内演出 #${Number(m[1])+1} · ${m[2]==='motion'?'动作':'表情'}`};
  return {key:'act.motion',rowKey:'act.motion',label:''};
}
function setDim(dim){
  S.dim=dim;
  $$('.tabs [data-dim]').forEach(x=>x.setAttribute('aria-selected',String(x.dataset.dim===dim)));
}
function setGuardOpen(open){
  S.guardOpen=!!open;
  renderGuardList(summarizePrecheck(S.precheck));
}
function flashMark(lineId){
  if(!lineId) return;
  const host=$('#marks'); if(!host) return;
  const target=[...host.querySelectorAll('.mark')].find(m=>m.dataset.line===lineId||(m.dataset.lines||'').split(',').includes(lineId));
  if(!target) return;
  target.classList.remove('flash');
  void target.offsetWidth;
  target.classList.add('flash');
  target.addEventListener('animationend',()=>target.classList.remove('flash'),{once:true});
}
function locateGuardItem(item){
  const loc=guardItemLocation(item);
  if(!loc){toast(item?.message||'该项没有可定位的台词位置');return;}
  stop();
  document.body.classList.remove('no-drawer');
  setDim('act');
  selectBeat(loc.si,loc.li);
  if(item?.line) flashMark(item.line);
}
function schedulePrecheck(immediate=false){
  if(!S.v11||!S.id){
    clearTimeout(S.precheckTimer); S.precheckTimer=0;
    S.precheck=null; S.guardOpen=false; renderGuards();
    return;
  }
  const elapsed=Date.now()-S.precheckLastAt;
  if(!immediate&&S.precheckLastAt>0&&elapsed<1000){
    if(!S.precheckTimer){
      S.precheckTimer=setTimeout(()=>{S.precheckTimer=0;fetchPrecheck();},1000-elapsed);
    }
    return;
  }
  clearTimeout(S.precheckTimer); S.precheckTimer=0;
  fetchPrecheck();
}
async function fetchPrecheck(){
  if(!S.v11||!S.id) return;
  const id=S.id, seq=++S.precheckSeq;
  S.precheckLastAt=Date.now();
  try{
    const res=await api('/api/v11/precheck?id='+encodeURIComponent(id));
    if(id!==S.id||seq!==S.precheckSeq) return;
    S.precheck=res;
    renderGuards();
  }catch{
    /* 预检接口暂不可用时不阻断其它操作 */
  }
}
function renderGuardSummary(el,sum){
  el.replaceChildren();
  const appendBold=n=>{const b=document.createElement('b');b.textContent=String(n);el.append(b);};
  const appendText=t=>el.append(document.createTextNode(t));
  if(sum.total===0){appendText(sum.summary);return;}
  appendBold(sum.total);
  appendText(' 处需要处理');
  const segs=[];
  if(sum.counts.missing) segs.push(['衣装缺动作 ',sum.counts.missing]);
  if(sum.counts.stale) segs.push(['演出已作废 ',sum.counts.stale]);
  if(sum.counts.other) segs.push(['其它阻断 ',sum.counts.other]);
  for(const [label,num] of segs){
    appendText(' · '+label);
    appendBold(num);
  }
}
function renderGuardList(sum){
  const list=$('#guard-list'), more=$('#guard-more');
  if(!list||!more) return;
  const visible=S.v11&&sum.total>0&&S.guardOpen;
  more.textContent=visible?'收起 ▴':'全部 ▾';
  more.setAttribute('aria-expanded',String(visible));
  list.hidden=!visible;
  if(!visible){list.replaceChildren();return;}
  const frag=document.createDocumentFragment();
  sum.items.forEach((item,idx)=>{
    const loc=guardItemLocation(item);
    const whereText=loc?.whereText||'全片';
    const msgText=String(item.message||'');
    const row=document.createElement('div');
    row.className='gl';
    row.tabIndex=0;
    row.setAttribute('role','button');
    row.dataset.guardIdx=String(idx);
    row.title=`${whereText}：${msgText}`;
    const gi=document.createElement('span');
    gi.className=`gi ${item.kind}`;
    gi.setAttribute('aria-hidden','true');
    gi.textContent=item.icon;
    const where=document.createElement('span');
    where.className='where';
    where.textContent=whereText;
    const msg=document.createElement('span');
    msg.className='msg';
    msg.textContent=msgText;
    row.append(gi,where,msg);
    frag.append(row);
  });
  const forceBtn=document.createElement('button');
  forceBtn.type='button';
  forceBtn.className='gforce';
  forceBtn.dataset.guardForce='1';
  forceBtn.textContent='仍然导出（跳过检查）';
  frag.append(forceBtn);
  list.replaceChildren(frag);
}
function renderExportButton(sum){
  const btn=$('#export'); if(!btn) return;
  if(S.v11&&sum.total>0){
    btn.textContent=sum.exportLabel;
    btn.classList.add('blocked');
    btn.title='存在未处理项，点击展开列表并定位第一处';
  }else{
    btn.textContent='导出成片';
    btn.classList.remove('blocked');
    btn.title='M2 接入：全部场放行后导出成片';
  }
}
function renderTimelineMarks(){
  const host=$('#marks'); if(!host) return;
  if(!S.v11||!S.timing||!S.precheck){host.replaceChildren();return;}
  const tot=total()||1;
  const raw=[];
  for(const item of S.precheck.blockers||[]){
    const loc=guardItemLocation(item);
    if(!loc) continue;
    raw.push({
      line:item.line||loc.line?.id||null,
      sceneIndex:loc.si,
      lineIndex:loc.li,
      speakerName:nameOf(loc.line?.speaker),
      kind:guardItemKind(item),
      start:loc.start,
      total:tot,
      message:item.message||'',
    });
  }
  const trackWidth=$('#timeline')?.getBoundingClientRect?.().width||800;
  const clusters=mergeTimelineMarks(raw,trackWidth,4);
  const frag=document.createDocumentFragment();
  for(const c of clusters){
    const btn=document.createElement('button');
    btn.type='button';
    btn.className=`mark ${c.kind}`;
    btn.style.left=`${c.leftPct}%`;
    btn.title=c.title;
    btn.setAttribute('aria-label',c.title.replace(/\n/g,'；'));
    if(c.primary.line) btn.dataset.line=c.primary.line;
    btn.dataset.lines=c.lines.join(',');
    btn.dataset.si=String(c.primary.sceneIndex);
    btn.dataset.li=String(c.primary.lineIndex);
    frag.append(btn);
  }
  host.replaceChildren(frag);
}
function renderBeatGuardCards(){
  const host=$('#fields'); if(!host) return;
  host.querySelectorAll('.guard-card').forEach(n=>n.remove());
  host.querySelectorAll('.field.missing').forEach(n=>n.classList.remove('missing'));
  if(S.dim!=='act') return;
  const line=beatAt(S.si,S.li); if(!line) return;
  const beat=sbBeat(S.si,S.li);
  const blockers=(S.precheck?.blockers||[]).filter(b=>b.line===line.id);
  const staleBlocker=blockers.find(b=>guardItemKind(b)==='stale');
  const missingBlocker=blockers.find(b=>b.code==='outfit-missing-action');
  const isStale=Boolean(beat?.cuesInvalidated||line.cuesInvalidated||staleBlocker);
  const frag=document.createDocumentFragment();

  if(isStale){
    const archived=beat?.actingCuesArchived||line.actingCuesArchived||null;
    const count=Array.isArray(archived?.cues)?archived.cues.length:(staleBlocker?.archivedCount??0);
    const card=document.createElement('div');
    card.className='guard-card stale';
    const gt=document.createElement('div');
    gt.className='gt';
    gt.textContent=`台词改过，原来的 ${count} 条句内演出已作废`;
    card.append(gt);
    const beforeRaw=String(archived?.textBefore||archived?.translationBefore||'');
    if(beforeRaw){
      const chars=[...beforeRaw];
      const preview=chars.length>18?chars.slice(0,18).join('')+'…':beforeRaw;
      const gb=document.createElement('div');
      gb.className='gb';
      gb.textContent=`改前：${preview}`;
      gb.title=beforeRaw;
      card.append(gb);
    }
    const ga=document.createElement('div');
    ga.className='ga';
    const restoreBtn=document.createElement('button');
    restoreBtn.type='button';
    restoreBtn.dataset.guardAction='restore';
    restoreBtn.textContent='按新字幕页恢复';
    restoreBtn.disabled=!S.v11;
    const discardBtn=document.createElement('button');
    discardBtn.type='button';
    discardBtn.className='quiet';
    discardBtn.dataset.guardAction='discard';
    discardBtn.textContent='不要了';
    discardBtn.disabled=!S.v11;
    ga.append(restoreBtn,discardBtn);
    card.append(ga);
    frag.append(card);
  }

  if(missingBlocker){
    const entries=Array.isArray(missingBlocker.missing)&&missingBlocker.missing.length
      ?missingBlocker.missing
      :(missingBlocker.missingNames||[]).map(name=>({field:'motion',name,suggestions:missingBlocker.suggestions||[]}));
    const listEntries=entries.length?entries:[{field:'motion',name:'',suggestions:missingBlocker.suggestions||[]}];
    for(const entry of listEntries){
      const target=guardMissingTarget(entry.field);
      if(target.rowKey){
        host.querySelector(`[data-row="${target.rowKey}"]`)?.classList.add('missing');
      }
      const card=document.createElement('div');
      card.className='guard-card missing';
      const gt=document.createElement('div');
      gt.className='gt';
      gt.textContent=`当前衣装没有动作 ${entry.name||''}`.trim();
      card.append(gt);
      if(target.label){
        const gb=document.createElement('div');
        gb.className='gb';
        gb.textContent=target.label;
        card.append(gb);
      }
      const suggs=(Array.isArray(entry.suggestions)&&entry.suggestions.length
        ?entry.suggestions
        :(missingBlocker.suggestions||[])).slice(0,4);
      if(suggs.length){
        const ga=document.createElement('div');
        ga.className='ga';
        for(const s of suggs){
          const chip=document.createElement('button');
          chip.type='button';
          chip.className='sugg';
          chip.dataset.guardAction='suggest';
          chip.dataset.targetKey=target.key;
          if(target.rowKey) chip.dataset.rowKey=target.rowKey;
          chip.dataset.value=String(s);
          chip.textContent=String(s);
          chip.disabled=!S.v11;
          ga.append(chip);
        }
        card.append(ga);
      }else{
        const gb=document.createElement('div');
        gb.className='gb';
        gb.textContent='当前衣装暂无推荐替代动作，请在下方手动修改';
        card.append(gb);
      }
      frag.append(card);
    }
  }

  if(frag.childNodes.length) host.prepend(frag);
}
function renderGuards(){
  const bar=$('#guard-bar'), icon=$('#guard-icon'), sumEl=$('#guard-sum');
  const sum=summarizePrecheck(S.precheck);
  if(bar&&icon&&sumEl){
    if(!S.v11||sum.total===0){
      bar.hidden=true;
      bar.className='guard-bar';
      S.guardOpen=false;
    }else{
      bar.hidden=false;
      bar.className=`guard-bar ${sum.level}`;
      icon.textContent=sum.icon;
      renderGuardSummary(sumEl,sum);
    }
  }
  renderGuardList(sum);
  renderExportButton(sum);
  renderTimelineMarks();
  renderBeatGuardCards();
}
async function restoreActingCues(){
  if(!S.v11) return;
  const line=beatAt(S.si,S.li); if(!line) return;
  const r=await patch([{op:'set',path:beatPath('face.cues'),value:'restore'}],'按新字幕页恢复句内演出');
  const reports=r?.notes?.restoredActingCues||[];
  const rep=reports.find(x=>x.beat===line.id)||reports[0]||null;
  if(rep){
    const restoredCount=Array.isArray(rep.restored)?rep.restored.length:0;
    const droppedCount=Array.isArray(rep.dropped)?rep.dropped.length:0;
    if(droppedCount>0) toast(`恢复 ${restoredCount} 条，${droppedCount} 条超出新字幕页已丢弃`,4200);
    else toast(`已恢复 ${restoredCount} 条句内演出`);
  }else{
    toast('已按新字幕页恢复句内演出');
  }
}
async function discardArchivedCues(){
  if(!S.v11) return;
  await patch([
    {op:'unset',path:beatPath('cuesInvalidated')},
    {op:'unset',path:beatPath('actingCuesArchived')},
  ],'放弃作废的句内演出归档');
  toast('已清除作废演出归档');
}

// ---------- 指令条 ----------
// ---------- 工单：插嘴修正 ----------
const ISSUE_ZH={'vocal-sound':'疑似哼声/杂音','text-mismatch':'听写与台词不符','unexpected-vocalization':'台本外发声','ellipsis-without-pause':'省略号处没停顿','hallucination':'识别幻听'};
const ROLE_ZH={voice:'Gemini 语音导演',script:'Gemini 编剧',direct:'Claude 分镜导演',music:'选曲',fast:'快速指令'};
const TICKET_ZH={open:'已收到',routing:'派单中',working:'处理中',preview:'待你采纳','waiting-user':'请选派给谁','waiting-claude':'等 Claude 会话',applied:'已应用',rejected:'已撤回',failed:'失败'};
S.tickets=[];
async function loadTickets(){
  if(!S.v11){S.tickets=[];renderTickets();return;}
  try{const r=await api('/api/v11/tickets?id='+encodeURIComponent(S.id));S.tickets=Array.isArray(r)?r:(r.tickets||[]);}catch{S.tickets=[];}
  renderTickets();
}
function ticketBeat(t){return t.scope?.beat||(Array.isArray(t.scope?.range)?t.scope.range[0]:null);}
function ticketAt(t){
  const bid=ticketBeat(t); const e=bid&&S.timing.items.find(x=>x.data.id===bid); if(e)return e.start;
  const i=S.project.scenes.findIndex(x=>x.id===t.scope?.scene); return i>=0?S.timing.scenes[i].start:null;
}
function diffTitle(t){return (t.preview?.applied||[]).map(a=>a.path.split('/').slice(-2).join('.')+' → '+JSON.stringify(a.value)).join('\n');}
function updateTicketsHeight(){
  const list=$('#tickets');
  document.documentElement.style.setProperty('--tk-h',(list&&!list.hidden?list.offsetHeight+8:0)+'px');
}
function renderTickets(){
  if(!S.timing)return;
  const open=S.tickets.filter(t=>!['applied','rejected','note','dismissed'].includes(t.status));
  S.notes=S.tickets.filter(t=>t.status==='note');
  const tot=total()||1;
  let host=$('#pins'); if(!host){host=document.createElement('div');host.id='pins';host.className='pins';$('#timeline').appendChild(host);}
  host.innerHTML=open.map(t=>{const at=ticketAt(t);return at==null?'':`<button class="pin ${t.status}" style="left:${at/tot*100}%" data-ticket="${t.id}" title="${esc(t.text)} · ${TICKET_ZH[t.status]||t.status}" aria-label="工单：${esc(t.text)}"></button>`;}).join('');
  let list=$('#tickets'); if(!list){list=document.createElement('ul');list.id='tickets';list.className='tickets';$('#cmd').appendChild(list);}
  const shown=open.slice(-4).reverse();
  const frag=document.createDocumentFragment();
  for(const t of shown){
    const whoLabel=roleWho({voice:'voicedir',script:'script',direct:'direct'}[t.assignee])||ROLE_ZH[t.assignee]||ROLE_ZH[t.route?.via]||'';
    let act='';
    const isPreview=t.status==='preview';
    const isDiffOpen=isPreview&&S.openTicketDiffs.has(t.id);
    if(t.status==='waiting-user'&&t.intent==='voice-qa'){const au=t.preview?.audio;const why=(t.preview?.issues||[]).map(i=>ISSUE_ZH[i]||i).join('、');act=`${au?`<button class="play" data-play="${esc(au)}" aria-label="试听候选录音">▶ 试听</button>`:''}<span class="diff" title="自检：${esc(why)}">${esc(why)}</span>`+`<button class="ok" data-route="${t.id}" data-role="accept">采纳</button><button data-route="${t.id}" data-role="revoice">重录</button><button data-route="${t.id}" data-role="script">交编剧改词</button>`;}
    else if(t.status==='waiting-user') act=(t.candidates||[]).map(c=>`<button data-route="${t.id}" data-role="${c}">${ROLE_ZH[c]||c}</button>`).join('');
    if(isPreview){
      const chgs=Array.isArray(t.preview?.changes)?t.preview.changes:fallbackChangesFromApplied(t.preview?.applied);
      const rj=t.preview?.rejected||[];
      act=`<button type="button" class="chg-toggle" data-toggle-diff="${esc(t.id)}" aria-expanded="${isDiffOpen}" title="${esc(diffTitle(t))}">改 ${chgs.length} 处${rj.length?` · 拦下 ${rj.length}`:''} ${isDiffOpen?'▴':'▾'}</button><button type="button" class="ok" data-accept="${esc(t.id)}">采纳</button><button type="button" data-reject="${esc(t.id)}">撤回</button>`;
    }
    if(t.status==='failed') act=`<span class="err">${esc(t.note||'')}</span>`;
    const bt=ticketBeat(t),bi=bt&&S.timing.items.find(x=>x.data.id===bt),lab=bi?`第${bi.scene+1}场「${(bi.data.translation||bi.data.text||'').slice(0,14)}…」 `:'';
    const li=document.createElement('li');
    li.className=`tk ${t.status}`;
    li.innerHTML=`<span class="tk-text" title="${esc(lab+t.text)}"><b>${esc(lab)}</b>${esc(t.text)}</span><span class="tk-st">${esc(whoLabel?whoLabel+' · ':'')}${esc(t.intent==='voice-qa'&&t.status==='waiting-user'?'等你试听':(TICKET_ZH[t.status]||t.status))}</span>${act}`;
    frag.append(li);
    if(isPreview){
      const chgs=Array.isArray(t.preview?.changes)?t.preview.changes:fallbackChangesFromApplied(t.preview?.applied);
      const rj=t.preview?.rejected||[];
      const diffEl=buildChangeListEl(chgs,rj,{
        tag:'li',
        hidden:!isDiffOpen,
        expandedAll:S.expandedTicketDiffs.has(t.id),
        onToggleExpand:exp=>{if(exp)S.expandedTicketDiffs.add(t.id);else S.expandedTicketDiffs.delete(t.id);},
        onResize:updateTicketsHeight,
      });
      diffEl.dataset.diffFor=t.id;
      frag.append(diffEl);
    }
  }
  list.replaceChildren(frag);
  list.hidden=!shown.length;
  updateTicketsHeight();
  const mine=open.find(t=>ticketBeat(t)===S.ctx?.beat);
  $('#route').textContent=mine?`${ROLE_ZH[mine.assignee]||''} ${TICKET_ZH[mine.status]||mine.status}`.trim():'';
}
async function sendCommand(text){
  text=text.trim(); if(!text||!S.ctx)return;
  if(!S.v11){ // 旧工程：意见记进审片数据，AI 可用 gws.py inbox 读到
    await api('/api/review/finding',{project:S.projectId,line:S.ctx.beat,scene:S.ctx.sceneIndex,severity:'info',code:'director-note',message:`[第${S.ctx.sceneIndex+1}场第${S.ctx.line+1}句 p${S.ctx.page} +${S.ctx.t}s] ${text}`,by:'human'});
    $('#route').textContent='已记进审片意见（旧工程不派单）'; $('#say').value=''; return;
  }
  const scope={scene:S.ctx.scene,beat:S.ctx.beat}; if(S.ctx.page>1)scope.page=S.ctx.page;
  const r=await api('/api/v11/ticket',{id:S.id,text,scope}); $('#say').value='';
  const t=r.ticket; $('#route').textContent=`${ROLE_ZH[t.assignee]||ROLE_ZH[t.route?.via]||''} ${TICKET_ZH[t.status]||t.status}`.trim();
  await loadTickets(); if(t.status==='applied') await afterChange();
}
async function resolveTicket(ticket,action,assignee){
  const r=await api('/api/v11/ticket/resolve',{id:S.id,ticket,action,...(assignee?{assignee}:{})});
  await loadTickets(); if(r.ticket?.status==='applied') await afterChange();
}
async function quick(kind){
  if(!S.v11) return toast('旧工程只能预览，先导入成 v11 作品');
  if(kind==='slower') return sendCommand('慢一点');
  if(kind==='faster') return sendCommand('快一点');
  if(kind==='revoice'){const line=beatAt(S.si,S.li);await api('/api/v11/run',{id:S.id,scope:{scene:S.project.scenes[S.si].id,beats:[line.id]},stages:['voice','align','preview'],force:true});$('#route').textContent='配音 · 已排队（新录一条）';}
}
async function exportFilm(force=false){
  if(!S.v11) return;
  const sum=summarizePrecheck(S.precheck);
  if(!force&&sum.total>0){
    setGuardOpen(true);
    if(sum.items[0]) locateGuardItem(sum.items[0]);
    return;
  }
  if(force&&sum.total>0){
    if(!confirm(`有 ${sum.total} 项未处理，跳过检查导出？交付记录会写明。`)) return;
  }
  const r=await api('/api/v11/export',force?{id:S.id,force:true}:{id:S.id});
  toast(r?.status==='blocked'||r?.error?('还不能导出：'+(r.reason||r.error||'')):(force?'已跳过检查并开始导出成片':'已开始导出成片'),4000);
}

// ---------- 放行闸 ----------
const GATE_ZH={released:'已放行',countdown:'静默中',waiting:'静默中',playable:'可播',drafting:'制作中',blocked:'等处理'};
function renderGate(){
  const g=$('#gate'); const sid=S.project?.scenes?.[S.si]?.id; const r=S.state?.release?.[sid];
  const counting=r&&(r.status==='countdown'||r.status==='waiting');
  g.className='gate'+(r?.status==='released'?' approved':counting?' waiting':'');
  g.textContent=!S.v11?'旧工程 · 只读':r?`本场 · ${GATE_ZH[r.status]||r.status}${counting&&r.remaining?` ${Math.ceil(r.remaining)}s`:''}`:'本场 · —';
}

// ---------- 事件与看板 ----------
// AI 编制：角色 → 供应方（三方默认 / 单一模型 / 自定义），看板泳道按实际用到的模型族排
const FAMILY={agy:'gemini','gemini-api':'gemini',gemini:'gemini','claude-cli':'claude','anthropic-api':'claude',claude:'claude',session:'claude','openai-compat':'openai',openai:'openai',antigravity:'antigravity'};
const FAMILY_ZH={gemini:'Gemini',claude:'Claude',openai:'OpenAI 兼容',antigravity:'反重力'};
const PROVIDER_ZH={agy:'Gemini · agy','gemini-api':'Gemini API','claude-cli':'Claude 命令行','anthropic-api':'Claude API','openai-compat':'OpenAI 兼容',session:'Claude 会话'};
const ROLE_TASK={outline:'大纲',script:'编剧',voicedir:'语音导演',direct:'分镜导演'};
function lanes(){const used=new Set(Object.values(S.agents||{agy:1,claude:1}).map(p=>FAMILY[p]||p));
  if(!S.agents){used.add('gemini');used.add('claude');}
  for(const e of S.events.slice(-200)){const f=FAMILY[e.agent];if(f)used.add(f);}
  return [...['gemini','claude','openai','antigravity'].filter(f=>used.has(f)).map(f=>[f,FAMILY_ZH[f]]),['tts','配音'],['qa','自检'],['render','渲染'],['rule','规则 / 编译']];}
function roleWho(role){const p=S.agents?.[role];return p?`${FAMILY_ZH[FAMILY[p]]||PROVIDER_ZH[p]||p} ${ROLE_TASK[role]}`:null;}
function crewText(){const a=S.agents;if(!a)return '';const fams=new Set(Object.values(a).map(p=>FAMILY[p]||p));
  return fams.size===1?`单一模型 · ${FAMILY_ZH[[...fams][0]]||[...fams][0]}`:`多模型 · ${[...fams].map(f=>FAMILY_ZH[f]||f).join(' + ')}`;}
// ---------- AI 编制选择 ----------
const CREW_OPTIONS=[
  {set:'trio',name:'三方协作',hint:'Gemini 写台本与语音指导，Claude 做分镜；失败按链路降级',needs:['agy','claude-cli']},
  {set:'single:claude-cli',name:'只用 Claude',hint:'Claude 命令行（本机已登录的会话）',needs:['claude-cli']},
  {set:'single:anthropic-api',name:'只用 Claude API',hint:'需要 ANTHROPIC_API_KEY',needs:['anthropic-api']},
  {set:'single:agy',name:'只用 Gemini',hint:'agy 命令行',needs:['agy']},
  {set:'single:gemini-api',name:'只用 Gemini API',hint:'需要 GEMINI_API_KEY',needs:['gemini-api']},
  {set:'single:openai-compat',name:'只用 OpenAI 兼容服务',hint:'需要 OPENAI_API_KEY 与 OPENAI_MODEL，可指向本地模型服务',needs:['openai-compat']},
];
function reasonZh(r){return String(r||'').replace(/^(.+?) missing$/,'未设置 $1').replace(/ or /g,' 或 ').replace(/not found/i,'未找到');}
function crewCurrent(){const a=S.sb?.agents;if(a==null)return 'inherit';return typeof a==='string'?a:'custom';}
function closeCrew(focus){const pop=$('#crew-pop');if(!pop||pop.hidden)return;pop.hidden=true;$('#crew').setAttribute('aria-expanded','false');if(focus)$('#crew').focus();}
async function openCrew(){
  const pop=$('#crew-pop'); if(!pop.hidden)return closeCrew();
  pop.innerHTML='<p class="crew-load">正在检查各模型是否可用…</p>'; pop.hidden=false; $('#crew').setAttribute('aria-expanded','true');
  let av={}; try{av=await api('/api/v11/agents?id='+encodeURIComponent(S.id));}catch{}
  const P=av.providers||{}, cur=crewCurrent();
  const row=o=>{const miss=o.needs.filter(p=>P[p]&&!P[p].available);const off=miss.length>0;
    const why=off?miss.map(p=>reasonZh(P[p].reason)).join('；'):o.hint;
    return `<label class="crew-opt${off?' off':''}"><input type="radio" name="crew" value="${o.set}"${cur===o.set?' checked':''}${off?' disabled':''}><span><b>${o.name}</b><small>${esc(why)}</small></span></label>`;};
  pop.innerHTML=`<fieldset><legend>AI 编制</legend>`
    +`<label class="crew-opt"><input type="radio" name="crew" value="inherit"${cur==='inherit'?' checked':''}><span><b>跟随全局设置</b><small>kbs-agents.json；没有就用三方协作</small></span></label>`
    +CREW_OPTIONS.map(row).join('')
    +(cur==='custom'?'<p class="crew-note">当前是按角色自定义的映射，选任一项会替换它。</p>':'')
    +`</fieldset><p class="crew-note">换编制只把已完成的 AI 阶段标成「可重跑」，不会自动重做。</p>`;
  pop.querySelector('fieldset').addEventListener('change',guarded(async e=>{
    const set=e.target.value; pop.querySelectorAll('input').forEach(i=>i.disabled=true);
    const r=await api('/api/v11/agents',{id:S.id,set});
    S.agents=r.agents||S.agents; S.sb.agents=set==='inherit'?null:set;
    closeCrew(true); renderBoard();
    toast(`已切换为「${set==='inherit'?'跟随全局设置':(CREW_OPTIONS.find(o=>o.set===set)?.name||set)}」`);
  }));
  pop.querySelector('input:checked,input:not([disabled])')?.focus();
}
function renderCrew(){const b=$('#crew');if(!b)return;b.hidden=!S.v11;b.textContent=(crewText()||'AI 编制')+' ▾';}
function laneOf(e){const a=e.agent||'';if(FAMILY[a])return FAMILY[a];if(/fish|irodori|tts/.test(a))return 'tts';if(/whisper|qa/.test(a))return 'qa';if(/render|chromium/.test(a))return 'render';if(/compile|rule|human/.test(a))return 'rule';return 'rule';}
function renderBoard(){
  $('#lanes').innerHTML=lanes().map(([k,name])=>{const L=S.lanes.get(k)||{};return `<div class="lane ${L.status||'idle'}"><b>${name}</b><span>${esc(L.msg||'空闲')}</span>${L.queued?`<em>排队 ${L.queued}</em>`:''}</div>`;}).join('');
  const s=S.state; renderCrew(); $('#crew').title=S.agents?Object.keys(ROLE_TASK).map(r=>`${ROLE_TASK[r]}：${PROVIDER_ZH[S.agents[r]]||S.agents[r]||'—'}`).join(String.fromCharCode(10)):''; $('#board-sum').textContent=s?`已配 ${s.voiced??'?'} / ${s.beats??'?'} 句 · 过期 ${s.stale??0} · 卡住 ${s.blocked??0} · 失败 ${s.failed??0}`:'';
}
function onEvent(e){
  S.events.push(e); const k=laneOf(e); const L=S.lanes.get(k)||{queued:0};
  if(e.status==='queued'||e.status==='pending')L.queued=(L.queued||0)+1;
  if(e.status==='running'){L.queued=Math.max(0,(L.queued||0)-1);}
  L.status=e.status; L.msg=e.msg||`${e.stage||''} ${e.scope?.beat||e.scope?.scene||''}`; S.lanes.set(k,L); renderBoard();
  if(['done','failed','blocked'].includes(e.status)&&['voice','align','preview','compile'].includes(e.stage)){clearTimeout(S.reloadTimer);S.reloadTimer=setTimeout(guarded(afterChange),600);}
  if(e.stage==='ticket'){clearTimeout(S.ticketTimer);S.ticketTimer=setTimeout(guarded(async()=>{await loadTickets();if(['done','applied','preview','failed'].includes(e.status))schedulePrecheck();if(e.status==='applied')refreshHistory();}),300);}
  if(e.stage==='patch'&&e.status==='done'){schedulePrecheck();refreshHistory();}
  if(['gate','approve'].includes(e.stage)){clearTimeout(S.gateTimer);S.gateTimer=setTimeout(guarded(async()=>{const p=await api('/api/v11/production?id='+encodeURIComponent(S.id));S.state=p.state;renderGate();renderBoard();}),400);}
}
function connectEvents(){
  S.source?.close(); S.lanes.clear(); renderBoard(); if(!S.v11)return;
  try{S.source=new EventSource(`/api/v11/events?id=${encodeURIComponent(S.id)}&since=0`);S.source.onmessage=m=>{try{onEvent(JSON.parse(m.data));}catch{}};}catch{}
}

// ---------- 绑定 ----------
function bind(){
  $('#production').onchange=e=>guarded(loadProduction)(e.target.value);
  $$('.mode [data-mode]').forEach(b=>b.onclick=()=>{if(!S.v11)return toast('旧工程没有制作模式');setMode(b.dataset.mode);});
  $('#play').onclick=()=>S.playing?stop():play();
  $('#prev').onclick=()=>stepBeat(-1); $('#next').onclick=()=>stepBeat(1);
  const tl=$('#timeline');
  const seekAt=x=>{const r=tl.getBoundingClientRect();seek((x-r.left)/r.width*total());};
  tl.onpointerdown=e=>{if(e.target.closest('.tick,.mark,.pin'))return;tl.setPointerCapture(e.pointerId);seekAt(e.clientX);tl.onpointermove=m=>seekAt(m.clientX);};
  tl.onpointerup=()=>{tl.onpointermove=null;};
  $('#ticks').onclick=e=>{const b=e.target.closest('.tick');if(b)selectBeat(+b.dataset.s,+b.dataset.l);};
  tl.onkeydown=e=>{if(e.key==='ArrowLeft')seek(S.time-5);if(e.key==='ArrowRight')seek(S.time+5);};
  $('#guard-first').onclick=()=>{const sum=summarizePrecheck(S.precheck);if(sum.items[0])locateGuardItem(sum.items[0]);};
  $('#guard-more').onclick=()=>setGuardOpen(!S.guardOpen);
  const activateGuardRow=row=>{
    const idx=Number(row?.dataset?.guardIdx);
    const sum=summarizePrecheck(S.precheck);
    if(Number.isInteger(idx)&&sum.items[idx]) locateGuardItem(sum.items[idx]);
  };
  $('#guard-list').addEventListener('click',e=>{
    const f=e.target.closest('[data-guard-force]');
    if(f){guarded(exportFilm)(true);return;}
    const row=e.target.closest('.gl');
    if(row) activateGuardRow(row);
  });
  $('#guard-list').addEventListener('keydown',e=>{
    if(e.key!=='Enter'&&e.key!==' ') return;
    const row=e.target.closest('.gl');
    if(row){e.preventDefault();activateGuardRow(row);}
  });
  $('#cmd').onsubmit=e=>{e.preventDefault();guarded(sendCommand)($('#say').value);};
  $$('[data-quick]').forEach(b=>b.onclick=()=>guarded(quick)(b.dataset.quick));
  $$('.tabs [data-dim]').forEach(b=>b.onclick=()=>{setDim(b.dataset.dim);renderBeat();});
  $('#fields').onchange=e=>{const el=e.target.closest('[data-key]');if(!el||!S.v11)return;const key=el.dataset.key;guarded(saveField)(key,readControl(el));};
  $('#cmd').addEventListener('click',e=>{const tg=e.target.closest('[data-toggle-diff]');if(tg){const tid=tg.dataset.toggleDiff;const open=!S.openTicketDiffs.has(tid);if(open)S.openTicketDiffs.add(tid);else S.openTicketDiffs.delete(tid);const diffEl=$$('#tickets [data-diff-for]').find(el=>el.dataset.diffFor===tid);if(diffEl)diffEl.hidden=!open;tg.setAttribute('aria-expanded',String(open));tg.textContent=tg.textContent.replace(/[▾▴]$/,open?'▴':'▾');updateTicketsHeight();return;}
    const pl=e.target.closest('[data-play]');if(pl){if(!S.au)S.au=new Audio();if(S.au.dataset?.src===pl.dataset.play&&!S.au.paused){S.au.pause();pl.textContent='▶ 试听';return;}S.au.src=pl.dataset.play;S.au.dataset.src=pl.dataset.play;S.au.play().catch(()=>{});pl.textContent='❚❚ 停';S.au.onended=()=>{pl.textContent='▶ 试听';};return;}
    const a=e.target.closest('[data-accept]'),r=e.target.closest('[data-reject]'),ro=e.target.closest('[data-route]');
    if(a)guarded(resolveTicket)(a.dataset.accept,'accept'); else if(r)guarded(resolveTicket)(r.dataset.reject,'reject'); else if(ro)guarded(resolveTicket)(ro.dataset.route,'route',ro.dataset.role);});
  $('#timeline').addEventListener('click',e=>{
    const mk=e.target.closest('.mark');
    if(mk){
      e.stopPropagation();
      const si=Number(mk.dataset.si), li=Number(mk.dataset.li), lineId=mk.dataset.line||'';
      const item=(S.precheck?.blockers||[]).find(b=>lineId&&b.line===lineId)||null;
      if(item) locateGuardItem(item);
      else if(Number.isInteger(si)&&Number.isInteger(li)){stop();document.body.classList.remove('no-drawer');setDim('act');selectBeat(si,li);if(lineId)flashMark(lineId);}
      return;
    }
    const p=e.target.closest('.pin');if(!p)return;e.stopPropagation();const t=S.tickets.find(x=>x.id===p.dataset.ticket);const bid=t&&ticketBeat(t);const it=bid&&S.timing.items.find(x=>x.data.id===bid);if(it)selectBeat(it.scene,it.line);
  });
  $('#undo').onclick=()=>guarded(doUndo)();
  $('#redo').onclick=()=>guarded(doRedo)();
  $('#export').onclick=()=>guarded(exportFilm)(false);
  $('#crew').onclick=()=>guarded(openCrew)();
  document.addEventListener('click',e=>{if(!e.target.closest('#crew-pop,#crew'))closeCrew();});
  document.addEventListener('keydown',e=>{if(e.key==='Escape'){closeCrew(true);if(S.guardOpen)setGuardOpen(false);}});
  $('#theme').onclick=()=>{const next=document.documentElement.dataset.theme==='dark'?'light':'dark';document.documentElement.dataset.theme=next;try{localStorage.setItem('director-theme',next);}catch{}};
  $('#fields').onclick=e=>{
    const ga=e.target.closest('[data-guard-action]');
    if(ga){
      if(!S.v11||ga.disabled) return;
      const act=ga.dataset.guardAction;
      ga.disabled=true;
      guarded(async()=>{
        try{
          if(act==='restore') await restoreActingCues();
          else if(act==='discard') await discardArchivedCues();
          else if(act==='suggest') await saveField(ga.dataset.targetKey,ga.dataset.value,'替换为当前衣装可用动作',ga.dataset.rowKey||null);
        }finally{ga.disabled=false;}
      })();
      return;
    }
    const b=e.target.closest('[data-lock]');if(!b||!S.v11)return;const locked=b.getAttribute('aria-pressed')==='true';guarded(patch)([{op:locked?'unlock':'lock',path:beatPath(b.dataset.lock)}],locked?'解锁':'锁住');
  };
  let resizeTimer=0;
  window.addEventListener('resize',()=>{clearTimeout(resizeTimer);resizeTimer=setTimeout(()=>renderTimelineMarks(),150);});
  $('#drawer-toggle').onclick=()=>document.body.classList.toggle('no-drawer');
  $('#board-toggle').onclick=()=>document.body.classList.toggle('no-board');
  document.addEventListener('keydown',e=>{
    if(e.target.closest('input,textarea,select,[contenteditable=""],[contenteditable="true"]')||e.target?.isContentEditable)return;
    if((e.ctrlKey||e.metaKey)&&!e.altKey){
      const k=e.key.toLowerCase();
      if(k==='z'&&!e.shiftKey){if(S.v11){e.preventDefault();if(!$('#undo')?.disabled)guarded(doUndo)();}return;}
      if((k==='z'&&e.shiftKey)||(k==='y'&&!e.shiftKey)){if(S.v11){e.preventDefault();if(!$('#redo')?.disabled)guarded(doRedo)();}return;}
    }
    if(e.key===' '){e.preventDefault();S.playing?stop():play();}
    else if(e.key==='k'||e.key==='K')stepBeat(-1); else if(e.key==='l'||e.key==='L')stepBeat(1);
    else if(e.key==='/'){e.preventDefault();stop();$('#say').focus();}
  });
  $('#say').addEventListener('focus',()=>{if(S.playing)stop();});
}

if(typeof document!=='undefined'){
  guarded(async()=>{
    bind(); S.catalog=await api('/api/catalog');
    S.stage=new Stage($('#stage'),S.catalog,{onWarning:m=>{$('#stage-note').textContent=m;$('#stage-note').hidden=false;}});
    await listProductions(); if(!S.productions.length)throw new Error('没有可用的作品或工程');
    const want=new URLSearchParams(location.search).get('id');
    await loadProduction(S.productions.some(p=>p.id===want)?want:S.productions[0].id);
    requestAnimationFrame(frame);
  })();
}
