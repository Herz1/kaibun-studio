import {Stage,timeline,locate} from './stage.js';
import {MusicPlayer} from './music.js';
import {WardrobePicker} from './wardrobe.js';

const $=s=>document.querySelector(s), $$=s=>[...document.querySelectorAll(s)];
$('#dialogue-theme').add(new Option('Gal 混合药丸字幕条','gal_pill'));
const escape=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const uid=()=>crypto.randomUUID().slice(0,8);
const format=s=>`${String(Math.floor(s/60)).padStart(2,'0')}:${(s%60).toFixed(1).padStart(4,'0')}`;
const reviewRequestedLine=new URLSearchParams(location.search).get('line');
let reviewLinePending=true;
let catalog,project,stage,si=0,li=0,castIndex=0,view='desk',assetTab='backgrounds',assetTag='',assetPage=0,voiceCharacter='madoka',provider='edge';
let playing=false,time=0,playStart=0,audioKey='',bgmKey='',busy=false,saveTimer,toastTimer,lastFrame=0,saveSequence=Promise.resolve();
let studioResources={};
let playbackRate=1,previewMode='live',exportVideos=[];
const audio=new Audio(),bgm=new Audio();bgm.loop=true;
const musicPlayer=new MusicPlayer();
const wardrobePicker=new WardrobePicker($('#outfit-select'),item=>{if(!item)return;labelingAsset=item.id;$('#label-name').value=item.nameZh||item.name;$('#label-tags').value=(item.tags||[]).join(', ');$('#label-dialog').showModal();});
let undo=[],savedRevision=0,revision=0;
const scene=()=>project.scenes[si],line=()=>scene().lines[li],cast=()=>scene().cast[castIndex];
const char=id=>catalog.characters.find(c=>c.id===id);
const voiceCharacters=()=>{
  const seen=new Map();
  for(const c of catalog.characters||[])seen.set(c.id,c);
  for(const extra of catalog.extraVoices||[]){
    if(!extra?.id)continue;
    if(seen.has(extra.id))seen.set(extra.id,{...extra,...seen.get(extra.id)});
    else seen.set(extra.id,extra);
  }
  return [...seen.values()];
};
const voiceChar=id=>voiceCharacters().find(c=>c.id===id);
const AVATAR_BADGE_LABELS={mano:'真乃',hiori:'灯织',meguru:'巡',kogane:'恋钟',mamimi:'摩美',sakuya:'咲耶',yuika:'结华',kiriko:'雾子',kaho:'果穗',chiyoko:'智代',juri:'树里',rinze:'凛世',natsuha:'夏叶',amana:'甘奈',tenka:'甜花',chiyuki:'千雪',asahi:'朝日',fuyuko:'冬优',mei:'爱依',toru:'透',madoka:'圆香',koito:'小糸',hinana:'雏菜',nichika:'日花',mikoto:'美琴',luca:'路加',hana:'羽那',haruki:'阳希',hazuki:'叶月',producer:'闪P',president:'社长',nami:'奈美'};
const isMaleVoice=c=>!!c&&(c.gender==='male'||['producer','president'].includes(c.personType)||['producer','president'].includes(c.id));
function avatarBadge(c,sizeClass=''){
  if(c?.avatar)return `<img src="${escape(c.avatar)}" alt="">`;
  const label=AVATAR_BADGE_LABELS[c?.id]||String(c?.nameZh||c?.name||'?').slice(0,2);
  const color=/^#[0-9a-f]{6}$/i.test(c?.color||'')?c.color:(isMaleVoice(c)?'#4a8fe0':'#8fa3bf');
  return `<span class="voice-avatar-badge ${isMaleVoice(c)?'is-male':''} ${sizeClass}" style="--avatar-accent:${escape(color)}">${escape(label)}</span>`;
}
function voiceRefSummaryText(c){
  const count=catalog?.references?.[c.id]||0;
  const isExtra=(catalog?.extraVoices||[]).some(v=>v.id===c.id);
  const group=c.group||(isMaleVoice(c)?'283 事务所':isExtra?'公开音色':'283 事务所');
  if(isExtra&&!count)return `公开音色 · Fish／Irodori`;
  return `${count} 段参考 · ${group}`;
}
let voiceRenderSeq=0;
function armInlineConfirm(button,confirmText,onConfirm){
  if(button.dataset.confirmArmed==='1'){
    clearTimeout(Number(button.dataset.confirmTimer||0));
    delete button.dataset.confirmArmed;
    button.classList.remove('is-armed');
    if(button.dataset.origText)button.textContent=button.dataset.origText;
    return onConfirm();
  }
  button.dataset.origText=button.textContent;
  button.dataset.confirmArmed='1';
  button.textContent=confirmText;
  button.classList.add('is-armed');
  const timer=setTimeout(()=>{
    delete button.dataset.confirmArmed;
    button.classList.remove('is-armed');
    if(button.dataset.origText)button.textContent=button.dataset.origText;
  },4000);
  button.dataset.confirmTimer=String(timer);
  return Promise.resolve();
}
function releaseCardAudio(container){
  container?.querySelectorAll('audio').forEach(player=>{
    try{player.pause();player.removeAttribute('src');player.load();}catch{}
  });
}
const speakerName=id=>voiceChar(id)?.nameZh||(id==='producer'?'制作人':id==='president'?'天井努':id==='narrator'?'旁白':id);
const emotions=[['calm','平静'],['happy','开心'],['shy','害羞'],['surprised','惊讶'],['sad','难过'],['angry','生气'],['thinking','思考']];
const providerName=id=>({fish:'Fish S2.1 Pro Free',irodori:'Irodori 角色音色',edge:'通用日语预听',voicevox:'VOICEVOX 四国めたん',import:'导入音频'}[id]||id);
const AUDIO_FIELDS=['audio','audioDuration','duration','envelope','audioProvider','audioVoiceCharacter','audioVoiceName','audioModel','audioFingerprint','audioVoiceStyle','audioTaggedText','audioAnnotationVersion','audioProsody','audioPlayback','audioInputLufs','audioTargetLufs','speechSegments','captionCues','captionAlignment','speechPauseBudget','speechQuality','performanceVersion','speechReview','speechGenerationStats','audioSourceRevision','speechAttemptReviews','speechAuditUrl','speechPreflight','wholeLineReview','speechCorrectionRounds','deliveryEmotion','deliveryIntent'];
function invalidateAudio(target){for(const key of AUDIO_FIELDS)if(key!=='duration')delete target[key];for(const key of ['speechContinuity','audioPostprocessReview','captionAlignment','continuityReview','contextReview','sourceAudioFingerprint','sourceSpeechAuditUrl','sourceWholeLineReview','continuityWholeReview'])delete target[key];}
function voiceKey(target,p=project){return JSON.stringify([target.text,target.translation,target.directionReason,target.deliveryContext,target.speaker,target.voiceCharacter||'',target.voiceProvider||'',target.duration,target.voiceStyle,target.voiceStyleManual,target.audioTake,target.emotion,target.speechRate,target.speechPolicy,p.defaultVoiceCharacter||'',p.ttsProvider||'edge']);}
function manualVoiceOptions(first){return `<option value="">${first}</option>`+voiceCharacters().map(c=>`<option value="${c.id}">${escape(c.nameZh)}</option>`).join('');}
let soundPlayers=[],lastCueTime=0;
let captionPlanTimer;
function refreshCaptionTiming(target){
 clearTimeout(captionPlanTimer);const origin=project,key=JSON.stringify([target.id,target.text,target.translation,target.audio]);
 const v9=origin.captionAlgorithm==='v9';
 delete target.captionAlignment;delete target.captionCues;
 if(!target.audio||(!v9&&(!target.speechSegments?.length||origin.performancePlugin?.captionTiming!=='semantic-pairs-word-time-v8')))return;
 captionPlanTimer=setTimeout(async()=>{try{const result=await api('/api/caption-plan',{line:v9?{...target,captionProject:origin.id}:target});if(project!==origin||JSON.stringify([target.id,target.text,target.translation,target.audio])!==key)return;if(result.status==='ready'){target.captionCues=result.captionCues;target.captionAlignment=result.captionAlignment;changed();renderTimeline();}}catch(error){if(project===origin)toast('字幕时序需检查：'+error.message);}},650);
}

async function api(url,data) {
  const response=await fetch(url,data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
  const result=await response.json();if(!response.ok)throw new Error(result.error||'操作失败');return result;
}
function toast(message){clearTimeout(toastTimer);$('#toast').textContent=message;$('#toast').hidden=false;toastTimer=setTimeout(()=>$('#toast').hidden=true,5000);}
async function guarded(fn){try{return await fn();}catch(error){toast(error.message);console.error(error);}}
function checkpoint(){undo.push(JSON.stringify(project));while(undo.length>15||undo.length>1&&undo.reduce((n,s)=>n+s.length,0)>8*1024*1024)undo.shift();}
function changed(){revision++;$('#save-status').textContent='正在保存…';clearTimeout(saveTimer);saveTimer=setTimeout(()=>guarded(save),900);}
async function save(){clearTimeout(saveTimer);const snapshot=structuredClone(project),r=revision;saveSequence=saveSequence.catch(()=>{}).then(()=>api('/api/project',snapshot));await saveSequence;savedRevision=r;$('#save-status').textContent=r===revision?'已保存到本地':'有修改待保存';}
function edit(fn,{render=true}={}){checkpoint();fn();changed();if(render)renderDesk();else renderTimeline();}
function stop(){playing=false;audio.pause();bgm.pause();musicPlayer.stop();for(const player of soundPlayers)player.pause();soundPlayers=[];audioKey='';bgmKey='';$('#play').textContent='▶ 连续预览';}
function showResource(selector, resource, fragment=''){
  const link=$(selector);
  link.hidden=!resource;
  if(!resource){link.removeAttribute('href');return;}
  link.href=resource.url+fragment;
  link.textContent=resource.label+' ↗';
}
async function refreshVideos(){
  [exportVideos,studioResources]=await Promise.all([api('/api/videos'),api('/api/studio-resources').catch(()=>({}))]);
  showResource('#performance-review-link',studioResources.performance);
  showResource('#voice-compare-link',studioResources.voice);
  $('#video-select').innerHTML='<option value="">选择已导出成片</option>'+exportVideos.slice().reverse().map(v=>`<option value="${escape(v.url)}">${escape(v.title)} · ${v.height||1080}p · ${Math.round(v.bytes/1024/1024)} MB</option>`).join('');
  let current=exportVideos.filter(v=>v.projectId===project?.id).at(-1);
  if(!current&&project?.voiceComparisonPending){
    current=(studioResources.previewProjects||[]).map(id=>exportVideos.find(v=>v.projectId===id)).find(Boolean);
  }
  if(current){$('#video-select').value=current.url;$('#export-player').src=current.url;}
  else $('#export-player').removeAttribute('src');
}
function setPreviewMode(mode){stop();$('#export-player').pause();previewMode=mode;$('#stage').hidden=mode==='video';$('#export-player').hidden=mode!=='video';$('#stage-loading').hidden=mode==='video';$('#preview-mode').value=mode;}
function seekLive(value,autoplay=true){stop();time=Math.min(timeline(project).total,Math.max(0,Number(value)));const entry=locate(project,time);si=entry.scene;li=entry.line;renderDesk();$('#seek').value=time;$('#play-time').textContent=format(time);if(autoplay&&time<timeline(project).total)togglePlay();}
let annotationTimer,annotationSequence=0;
function renderAnnotation(){
  clearTimeout(annotationTimer);const target=line(),sequence=++annotationSequence;
  if(target.lockedAudio){$('#speech-annotation-status').textContent='固定预录音频，保留现有标题朗读';$('#speech-annotation').value='';$('#speech-preflight-notes').textContent='';return;}
  annotationTimer=setTimeout(async()=>{try{const result=await api('/api/performance-plan',{line:target,provider:project.ttsProvider});if(sequence!==annotationSequence)return;$('#speech-annotation').value=result.speechUnits.map((s,i)=>`${i+1}. [${s.style}] ${s.rate}× · 段后停顿 ${s.pauseAfter}s\n${s.taggedText}`).join('\n\n');const p=result.preflight;$('#speech-annotation-status').textContent=`${providerName(p.provider)} · ${p.status==='blocked'?'预审阻止生成':p.status==='corrected'?'预审已纠正':'预审通过'} · ${result.speechUnits.length} 个语义短句 · ${result.captionPages.length} 页字幕`;$('#speech-preflight-notes').textContent=[...new Set([...p.corrections.map(x=>x.message),...p.issues.map(x=>x.message)])].join('\n')||'读音、语气与段落长度未发现冲突。生成后逐段和整句复查，异常段自动重试。';$('#performance-pages').textContent=result.captionPages.join(' / ');if(!target.captionAlignment&&result.captionCues?.length)target.captionCues=result.captionCues;}catch(error){if(sequence===annotationSequence)$('#speech-annotation-status').textContent=error.message;}},180);
}
const soundCategory=s=>({'game-music':'游戏音乐','galgame-music':'Galgame 纯音乐','imported-music':'自备音乐','sound-effects':'音效'}[s.category]||'其他');
function soundOptions(kind,selected){
  const sounds=catalog.sounds.filter(s=>s.kind===kind&&s.available!==false&&!s.jingle),groups=[...new Set(sounds.map(soundCategory))];
  return '<option value="">'+(kind==='bgm'?'沿用前曲 / 未设置':'不使用')+'</option>'+groups.map(group=>`<optgroup label="${group}">${sounds.filter(s=>soundCategory(s)===group).map(s=>`<option value="${escape(s.url)}" ${s.url===selected?'selected':''}>${escape(s.name)}</option>`).join('')}</optgroup>`).join('');
}
function setView(name){view=name;$$('.view').forEach(e=>e.classList.toggle('active',e.id===name+'-view'));$$('[data-view]').forEach(e=>e.classList.toggle('active',e.dataset.view===name));stop();if(name==='assets')renderAssets();if(name==='voices')renderVoices();if(name==='tools')guarded(renderTools);}
async function refreshCatalog(){catalog=await api('/api/catalog');if(stage)stage.catalog=catalog;$('#source-label').textContent=`${catalog.stats.characters} 人 · ${catalog.stats.localOutfits} 套本地衣装 · ${catalog.stats.backgrounds} 张背景`;if(project){renderDesk();renderAssets();}return catalog;}

function renderDesk(){
  if(!project)return;
  si=Math.min(si,project.scenes.length-1);li=Math.max(0,Math.min(li,scene().lines.length-1));castIndex=Math.max(0,Math.min(castIndex,scene().cast.length-1));
  $('#project-title').value=project.title;
  $('#scene-count').textContent=project.scenes.length+' SCENES';
  $('#scene-select').innerHTML=project.scenes.map((s,i)=>`<option value="${i}">${String(i+1).padStart(2,'0')} / ${escape(s.name)}</option>`).join('');$('#scene-select').value=si;
  $('#scene-name').value=scene().name||'';
  $('#line-list').innerHTML=scene().lines.map((l,i)=>`<button class="line-card ${i===li?'active':''}" data-line="${i}" style="--speaker:${escape(/^#[0-9a-f]{6}$/i.test(char(l.speaker)?.color||'')?char(l.speaker).color:'#8fa3bf')}"><span class="line-number">${String(i+1).padStart(2,'0')}</span><strong>${escape(speakerName(l.speaker))}</strong><p>${escape(l.translation||l.text||'未填写台词')}</p><span class="duration">${Number(l.duration||3).toFixed(1)}s ${l.audio?'♫':''}</span></button>`).join('');
  $('#speaker-select').innerHTML=catalog.characters.map(c=>`<option value="${c.id}">${escape(c.nameZh)}</option>`).join('')+'<option value="producer">制作人</option><option value="president">天井努（社长）</option><option value="narrator">旁白</option>';
  $('#speaker-select').value=line()?.speaker||'narrator';$('#line-text').value=line()?.text||'';$('#line-translation').value=line()?.translation||'';$('#line-duration').value=line()?.duration||3;
  $('#line-voice').innerHTML=manualVoiceOptions('自动：跟随说话人');$('#line-voice').value=line()?.voiceCharacter||'';
  $('#line-provider').value=line()?.voiceProvider||'';$('#line-provider').disabled=!!line()?.lockedAudio;
  $('#line-pre-gap').value=line()?.preGap??0;$('#line-post-gap').value=line()?.postGap??.3;$('#line-rate').value=line()?.speechRate??'';$('#scene-blank-gap').value=scene().backgroundPause??0;
  $('#default-voice').innerHTML=manualVoiceOptions('未指定：需要手动选择');$('#default-voice').value=project.defaultVoiceCharacter||'';
  const routed=voiceChar(line()?.voiceCharacter)||voiceChar(line()?.speaker)||voiceChar(project.defaultVoiceCharacter);
  $('#line-voice-hint').textContent=line()?.lockedAudio?`固定音频：${line().audioVoiceName||'预录音频'}；批量配音会保留此段`:routed?`${line()?.voiceCharacter?'手动指定':'自动匹配'}：${routed.nameZh}`:'旁白请手动指定音色，或设置默认音色';
  $('#speak-line').disabled=!!line()?.lockedAudio;$('#line-voice').disabled=!!line()?.lockedAudio;
  $('#review-line').disabled=!!line()?.lockedAudio||!line()?.audio;
  $('#retry-line').disabled=!!line()?.lockedAudio;
  $('#line-audio-state').textContent=line()?.audio?`已配音 · ${providerName(line().audioProvider)||'导入音频'}${line().audioVoiceName?' · '+line().audioVoiceName:''} · ${Number(line().audioDuration||line().duration).toFixed(1)} 秒${!line().lockedAudio&&!line().wholeLineReview?.passed&&!line().audioPostprocessReview?.passed?' · 旧录音预览，尚未按当前预审与整句复查重生成':''}`:'';
  $('#show-dialogue').checked=project.showDialogue!==false;$('#typewriter').checked=!!project.typewriter;
  const style=project.dialogueStyle||{};
  $('#dialogue-theme').value=style.theme||'narcissuu';$('#dialogue-max-lines').value=style.maxLines||2;$('#subtitle-show-speaker').checked=!!style.showSpeaker;
  $('#dialogue-mode').value=style.mode||'zh';$('#dialogue-size').value=style.fontSize||64;$('#dialogue-size-value').textContent=(style.fontSize||64)+' px';$('#dialogue-height').value=style.boxHeight||340;$('#dialogue-height-value').textContent=(style.boxHeight||340)+' px';
  $('#transition-select').innerHTML=(catalog.transitions||[{id:'none',name:'直接切换'}]).map(t=>`<option value="${t.id}">${t.name}</option>`).join('');$('#transition-select').value=scene().transition?.type||'none';$('#transition-duration').value=scene().transition?.duration??.6;
  $('#current-scene-label').textContent=`SCENE ${String(si+1).padStart(2,'0')} / ${scene().name||''}`;
  const background=catalog.backgrounds.find(b=>b.url===scene().background);
  $('#background-preview').style.backgroundImage=scene().background?`url("${scene().background}")`:'';
  $('#background-name').textContent=background?.name||'未选择背景';
  $('#cast-list').innerHTML=scene().cast.map((c,i)=>{const info=char(c.character);const sil=catalog.silhouettes[c.character];const avatar=info?.avatar||sil?.url;return `<div class="cast-row ${i===castIndex?'active':''}" data-cast="${i}">${avatar?`<img src="${escape(avatar)}" alt="">`:avatarBadge(info||{id:c.character,nameZh:speakerName(c.character)},'mini')}<span>${escape(speakerName(c.character))}</span><button data-remove-cast="${i}" title="移除此角色">×</button></div>`;}).join('')||'<p class="hint">本场没有出场角色，可使用旁白。</p>';
  renderCastControls();renderAnimations();
  $('#emotion-grid').innerHTML=emotions.map(([id,name])=>`<button class="${(line()?.emotion||'calm')===id?'active':''}" data-emotion="${id}">${name}</button>`).join('');
  $('#bgm-select').innerHTML=soundOptions('bgm',scene().bgm);$('#se-select').innerHTML=soundOptions('se',scene().se);$('#bgm-volume').value=scene().bgmVolume??.25;
  $('#bgm-volume-value').textContent=`${Math.round((scene().bgmVolume??.25)/.25*100)}% 参考音量`;$('#continuous-music').checked=project.continuousMusic!==false;
  $('#npc-mode').checked=scene().npcMode!=='cast';
  $('#line-bgm-select').innerHTML=soundOptions('bgm',scene().musicCues?.find(c=>c.lineId===line()?.id)?.url);$('#line-se-select').innerHTML=soundOptions('se',scene().soundCues?.find(c=>c.lineId===line()?.id)?.url);
  $('#voice-style').value=line()?.voiceStyle||'auto';
  $('#eye-direction').value=line()?.eyeDirection||'auto';$('#acting-notes').value=line()?.actingNotes||'';
  $('#micro-acting').checked=project.performancePlugin?.microActing===true;$('#music-ducking').checked=project.mixSettings?.ducking===true;
  $('#performance-enabled').checked=project.performancePlugin?.enabled!==false;$('#performance-intensity').value=project.performancePlugin?.intensity??.65;
  $('#performance-summary').textContent=`${line()?.speechSegments?.length||0} 个标点分句 · 字幕上限 17 字 · ${line()?.speechQuality?.passed?'配音质检通过':'生成后按音频节奏联动'}`;
  renderAnnotation();
  $('#cue-summary').textContent=`${scene().musicCues?.length||0} 处音乐变化 · ${scene().soundCues?.length||0} 处音效`;
  $('#character-intro').textContent=char(cast()?.character)?.intro||'选择出场角色查看基本设定。';
  $('#direction-notes').textContent=line()?.directionReason||scene().stagingNotes||'可以手动选择表情、语气、服饰与音乐；导入中日对照稿后会自动编排。';
  provider=['fish','irodori'].includes(project.ttsProvider)?project.ttsProvider:'edge';$('#tts-provider').value=provider;
  renderTimeline();
  updateWardrobeStatus(catalog.wardrobeSync||{});
}
function updateWardrobeStatus(status){const button=$('#download-all-outfits');if(!button)return;button.disabled=!!status.running;button.textContent=status.running?`衣装下载中 ${status.processed}/${status.total}`:'↓ 下载全部衣装';$('#wardrobe-status').textContent=status.total?`已处理 ${status.processed}/${status.total} · ${status.failed?.length||0} 个源站异常 · 可断点续传`:'';}
function renderCastControls(){
  const member=cast(),character=char(member?.character);
  $('#outfit-select').innerHTML=character?catalog.outfits.filter(o=>o.idolId===character.idolId&&o.available).map(o=>`<option value="${o.id}">${escape(o.nameZh||o.name)} · ${o.category==='stand_costume'?'演出服':'私服'}</option>`).join(''):'';
  if(member)$('#outfit-select').value=member.outfit;
  $('#outfit-state').textContent=character?'更多服饰可从素材库按需下载。':'';
  for(const id of ['cast-x','cast-y','cast-scale','cast-flip','cast-framing','outfit-select'])$('#'+id).disabled=!member||(id==='outfit-select'&&member.type==='silhouette');
  $('#cast-x').value=member?.x??0.5;$('#cast-scale').value=member?.scale??1;$('#cast-flip').checked=!!member?.flip;
  $('#cast-y').value=member?.y??.12;$('#position-y-label').textContent=Math.round(Number(member?.y??.12)*100)+'%';$('#cast-framing').value=member?.framing||'knees';
  wardrobePicker.update(character?catalog.outfits.filter(o=>o.idolId===character.idolId&&o.available):[],member?.outfit);
  $('#position-label').textContent=Math.round(Number(member?.x??0.5)*100)+'%';$('#scale-label').textContent=Number(member?.scale??1).toFixed(2)+'×';
}
let animationsKey='';
function renderAnimations(force=false){
  const names=stage?.animations(line()?.speaker)||[];const key=JSON.stringify([names,line()?.motion,line()?.face,line()?.mouth]);if(!force&&key===animationsKey)return;animationsKey=key;
  for(const [selector,field,filter] of [['#motion-select','motion',n=>!n.startsWith('face_')&&!n.startsWith('lip_')],['#face-select','face',n=>n.startsWith('face_')||n==='blank'],['#mouth-select','mouth',n=>n.startsWith('lip_')]]){
    $(selector).innerHTML='<option value="">自动匹配</option>'+names.filter(filter).map(n=>`<option value="${escape(n)}">${escape(n)}</option>`).join('');$(selector).value=line()?.[field]||'';
  }
}
function renderTimeline(){
  const {items,total}=timeline(project);$('#total-duration').textContent=`${items.length} 句 · ${total.toFixed(1)}s`;
  $('#end-time').textContent=format(total);$('#seek').max=total;$('#voice-count').textContent=items.filter(e=>e.data.audio).length+'/'+items.length+' 句已配音';
  $('#timeline-blocks').innerHTML=items.map(e=>`<button class="timeline-block ${e.scene===si&&e.line===li?'active':''}" style="flex:${Math.max(1,e.end-e.start)}" data-seek="${e.start}" data-si="${e.scene}" data-li="${e.line}"><b>${escape(speakerName(e.data.speaker))}</b><span>${e.data.audio?'♫ ':''}${(e.end-e.start).toFixed(1)}s</span></button>`).join('');
}
function selectLine(s,l){stop();si=s;li=l;const member=scene().cast.findIndex(c=>c.character===line()?.speaker);if(member>=0)castIndex=member;time=timeline(project).items.find(e=>e.scene===si&&e.line===li)?.start||0;$('#seek').value=time;$('#play-time').textContent=format(time);renderDesk();}

async function loadProject(id){stop();if(project&&revision!==savedRevision)await save();const next=await api('/api/project?id='+encodeURIComponent(id));if(!next)throw new Error('工程不存在');project=next;si=li=castIndex=0;time=0;undo=[];revision=savedRevision=0;
  $('#review-link').href='/review.html?project='+encodeURIComponent(id);
  if(reviewLinePending){reviewLinePending=false;if(reviewRequestedLine){const targetScene=project.scenes.findIndex(s=>s.lines.some(l=>l.id===reviewRequestedLine));if(targetScene>=0){si=targetScene;li=scene().lines.findIndex(l=>l.id===reviewRequestedLine);const member=scene().cast.findIndex(c=>c.character===line()?.speaker);if(member>=0)castIndex=member;time=timeline(project).items.find(e=>e.scene===si&&e.line===li)?.start||0;$('#seek').value=time;$('#play-time').textContent=format(time);}}}
  renderDesk();$('#project-select').value=id;$('#save-status').textContent='已读取本地工程';$('#raw-script').value=toScript();history.replaceState(null,'','/?project='+encodeURIComponent(id));await refreshVideos();}
async function refreshProjects(selected){const list=await api('/api/projects');$('#project-select').innerHTML=list.map(p=>`<option value="${p.id}">${escape(p.title)}</option>`).join('');if(selected)$('#project-select').value=selected;return list;}
function toScript(){return project.scenes.filter(s=>!s.lines.every(l=>l.lockedAudio)).map(s=>`[${s.name||'新场景'}]\n${s.background?'@bg '+s.background+'\n':''}${s.bgm?'@bgm '+s.bgm+'\n':''}${s.transition?'@transition '+s.transition.type+' '+s.transition.duration+'\n':''}\n`+s.lines.map(l=>`${char(l.speaker)?.short||speakerName(l.speaker)}：\n${l.text}\n${l.translation?'# '+l.translation+'\n':''}${l.voiceCharacter?'@voice '+l.voiceCharacter+'\n':''}@emotion ${l.emotion||'calm'}\n${l.voiceStyle?'@tone '+l.voiceStyle+'\n':''}${l.motion?'@motion '+l.motion+'\n':''}${l.face?'@face '+l.face+'\n':''}${l.mouth?'@mouth '+l.mouth+'\n':''}${s.musicCues?.find(c=>c.lineId===l.id)?'@music '+s.musicCues.find(c=>c.lineId===l.id).url+'\n':''}${s.soundCues?.find(c=>c.lineId===l.id)?'@se '+s.soundCues.find(c=>c.lineId===l.id).url+'\n':''}@duration ${l.duration||3}`).join('\n\n')).join('\n\n');}

function sharedAssetBadge(item){
  if(!item.shared&&!item.redraw)return '';
  return `<span class="badge shared-asset-badge" title="${escape(item.sourceDescription||'')}">${item.redraw?'重绘':'分享'}</span>`;
}

function renderAssets(){
  if(!catalog)return;
  $('#bg-count').textContent=catalog.backgrounds.length;$('#outfit-count').textContent=catalog.outfits.length;
  const characterFilter=$('#asset-character').value;$('#asset-character').innerHTML='<option value="">全部角色</option>'+catalog.characters.map(c=>`<option value="${c.idolId}">${escape(c.nameZh)}</option>`).join('');$('#asset-character').value=characterFilter;
  $('#asset-character').hidden=assetTab!=='outfits';$('#asset-kind').hidden=assetTab==='outfits';
  $$('[data-asset-tab]').forEach(e=>e.classList.toggle('active',e.dataset.assetTab===assetTab));
  const search=$('#asset-search').value.trim().toLowerCase();let items=assetTab==='sounds'&&['参考曲目','Galgame 纯音乐'].includes(assetTag)?[...catalog.sounds.filter(s=>s.category==='galgame-music'),...(catalog.soundCandidates||[]).filter(s=>s.category==='galgame-music'),...catalog.musicReferences.filter(r=>assetTag==='参考曲目'||r.category==='galgame-reference')]:assetTab==='sounds'?[...catalog.sounds,...catalog.soundCandidates||[]]:catalog[assetTab]||[];
  $('#sound-cache-status').hidden=assetTab!=='sounds';const cache=catalog.soundCache;$('#sound-cache-status').textContent=cache?`配乐与音效素材／缓存：${(cache.usedBytes/1e6).toFixed(1)} MB / ${(cache.limitBytes/1e9).toFixed(1)} GB · 仅在选择时下载单曲，不下载整张专辑。`:'';
  const tags=assetTab==='backgrounds'?['全部','事务所','练习室','学校','街道','公园','房间','白天','黄昏','夜晚','角色背景']:assetTab==='outfits'?['全部','本地可用','未下载','源站暂缺','私服','演出服']:['全部','游戏音乐','Galgame 纯音乐','音效','参考曲目','日常','伤感','温馨','紧张','搞笑'];
  $('#asset-tags').innerHTML=tags.map(t=>`<button data-tag="${t==='全部'?'':t}" class="${assetTag===t||!assetTag&&t==='全部'?'active':''}">${t==='bgm'?'BGM':t==='se'?'音效':t}</button>`).join('');
  items=items.filter(item=>{
    const c=catalog.characters.find(c=>c.idolId===item.idolId);
    const hay=[item.name,item.id,item.work,item.artist,c?.name,c?.nameZh,c?.short,c?.group,...item.tags||[]].join(' ').toLowerCase();
    if(search&&!hay.includes(search))return false;
    if(assetTab==='outfits'&&characterFilter&&String(item.idolId)!==characterFilter)return false;
    if(!assetTag)return true;
    if(assetTab==='backgrounds')return item.tags?.includes(assetTag);
    if(assetTab==='outfits')return assetTag==='本地可用'?item.available:assetTag==='未下载'?!item.available&&!item.sourceUnavailable:assetTag==='源站暂缺'?!!item.sourceUnavailable:item.category===(assetTag==='演出服'?'stand_costume':'stand');
    if(assetTag==='游戏音乐')return item.category==='game-music';if(assetTag==='Galgame 纯音乐')return true;if(assetTag==='参考曲目')return !!item.referenceVideos;if(assetTag==='音效')return item.kind==='se'||item.jingle;
    const mood={'日常':'日常|轻快|明快|day|school|afternoon','伤感':'悲伤|伤感|忧|history|cold|breath|lilac','温馨':'温馨|浪漫|安心|relief|comfort|friendship','紧张':'紧张|严肃|tension|blood','搞笑':'搞笑|喜剧|ふざけ|fripper|happy'}[assetTag];return mood?new RegExp(mood,'i').test(hay):item.kind===assetTag;
  });
  const totalPages=Math.max(1,Math.ceil(items.length/30));assetPage=Math.min(assetPage,totalPages-1);
  $('#asset-grid').innerHTML=items.slice(assetPage*30,assetPage*30+30).map(item=>{
    if(assetTab==='backgrounds')return `<article class="asset-card"><img class="asset-card-image" loading="lazy" src="${escape(item.url)}" alt="${escape(item.nameZh||item.name)}"><div class="asset-card-body"><b>${escape(item.nameZh||item.name)}</b>${sharedAssetBadge(item)}<small>${escape(item.tags?.join(' · ')||item.origin)}</small><div class="card-actions"><a href="${escape(item.sourceUrl||item.url)}" target="_blank" rel="noreferrer">来源 ↗</a><button class="text-button" data-label-asset="${escape(item.id)}">标注</button>${item.origin==='import'?`<button class="text-danger asset-delete-btn" data-delete-import="${escape(item.id)}" data-delete-name="${escape(item.nameZh||item.name)}">删除</button>`:''}<button class="primary" data-use-bg="${escape(item.id)}">用于本场</button></div></div></article>`;
    if(assetTab==='outfits')return `<article class="asset-card outfit">${item.thumbnail?`<img loading="lazy" class="asset-card-image" src="${escape(item.thumbnail)}" alt="${escape(item.nameZh||item.name)}">`:`<div class="asset-card-image asset-card-placeholder">${item.available?'✦':'↓'}</div>`}<div class="asset-card-body"><b>${escape(item.nameZh||item.name)}</b>${sharedAssetBadge(item)}<small>${escape(item.type)} · ${item.category==='stand_costume'?'演出服':'私服'} · ${item.available?'本地可用':item.sourceUnavailable?'源站暂缺':'未下载'}</small><div class="card-actions"><span class="hint">${escape(item.id)}</span><button class="${item.available?'primary':'secondary'}" data-use-outfit="${escape(item.replacementId||item.id)}" ${item.sourceUnavailable&&!item.replacementId?'disabled':''}>${item.available?'用于本场':item.replacementId?'使用现行版':item.sourceUnavailable?'源站暂缺':'下载衣装'}</button></div></div></article>`;
    if(item.downloadCandidate)return `<article class="asset-card"><div class="asset-card-body"><b>${escape(item.name)}</b><small>${escape(item.work||item.artist||'候选音源')} · ${escape(item.tags?.join(' · ')||'')}</small><p class="hint">${item.downloadable?'按需下载单曲 · MP3 128 kbps':'候选目录，待核验下载源或导入本地音源'}</p><div class="card-actions"><a href="${escape(item.sourceUrl)}" target="_blank" rel="noreferrer">来源 ↗</a><button class="primary" data-download-sound="${item.id}" ${item.downloadable?'':'disabled'}>${item.downloadable?'下载并用于本场':'需绑定本地音源'}</button></div></div></article>`;
    if(item.referenceVideos)return `<article class="asset-card"><div class="asset-card-body"><b>${escape(item.nameZh||item.name)}</b>${sharedAssetBadge(item)}<small>${escape(item.work||'Narcissuu 简介配乐记录')} · ${item.available?'已绑定本地音源':'待导入音源'}</small><div class="card-actions"><a href="${escape(item.referenceVideos[0].url)}" target="_blank" rel="noreferrer">视频出处 ↗</a><button class="secondary" data-bind-reference="${item.id}">导入 / 绑定</button>${item.available?`<button class="primary" data-use-reference="${item.id}">用于本场</button>`:''}</div></div></article>`;
    return `<article class="asset-card"><div class="asset-card-body"><b>${escape(item.nameZh||item.name)}</b>${sharedAssetBadge(item)}<small>${soundCategory(item)} · ${escape(item.tags?.join(' · ')||'')}${item.silent?' · 静音占位，不参与自动配乐':item.jingle?' · 短提示音':''}</small>${item.available!==false?`<audio controls preload="none" src="${escape(item.previewUrl||item.url)}" ${item.kind==='bgm'?'data-calibrated-bgm':''}></audio>`:''}<div class="card-actions">${item.sourceUrl?`<a href="${escape(item.sourceUrl)}" target="_blank" rel="noreferrer">来源 ↗</a>`:''}<button class="text-button" data-label-asset="${escape(item.id)}">标注名称 / 氛围</button>${item.origin==='import'?`<button class="text-danger asset-delete-btn" data-delete-import="${escape(item.id)}" data-delete-name="${escape(item.nameZh||item.name)}">删除</button>`:''}<button class="primary" data-use-sound="${escape(item.id)}" ${item.available===false?'disabled':''}>用于本场</button></div></div></article>`;
  }).join('')||'<div class="empty-state">还没有符合条件的素材。<br>可以调整筛选，或导入你准备好的图片与声音。</div>';
  $('#asset-pagination').innerHTML=totalPages>1?Array.from({length:totalPages},(_,i)=>`<button data-page="${i}" class="${i===assetPage?'active':''}">${i+1}</button>`).join(''):'';
  $$('[data-calibrated-bgm]').forEach(player=>player.volume=.25);
}

async function watchJob(jobId,onComplete){
  $('#job-tray').hidden=false;$('#job-result').innerHTML='';
  while(true){
    const job=await api('/api/job?id='+jobId);$('#job-label').textContent=job.label||'正在处理';$('#job-progress').value=job.progress||0;$('#job-message').textContent=job.log?.at(-1)||'等待执行…';
    if(job.status==='completed'){$('#job-message').textContent='已完成';if(onComplete)await onComplete(job.result);return job.result;}
    if(job.status==='failed')throw new Error(job.error||'任务失败');
    await new Promise(resolve=>setTimeout(resolve,1200));
  }
}
async function sync(kind,id){const result=await api('/api/sync',{kind,id});return watchJob(result.jobId,async()=>{await refreshCatalog();if(view==='voices')await renderVoices();toast('素材同步已完成');});}
async function voiceLine(){
  const target=line();if(!target)throw new Error('先选择一句台词');const signature=voiceKey(target),origin=project;
  const spoken=project.performancePlugin?.captionTiming==='semantic-pairs-word-time-v8'?{...target,speechPauseBudget:'edge-budget-v8'}:target;
  const result=await api('/api/speech',{line:spoken,provider,defaultVoiceCharacter:project.defaultVoiceCharacter});
  await watchJob(result.jobId,async speech=>{if(project!==origin||voiceKey(target)!==signature){toast('合成完成；台词或音色已修改，未覆盖当前工程');return;}checkpoint();Object.assign(target,speech);changed();renderDesk();audio.src=speech.audioPlayback||speech.audio;await audio.play();});
}
async function openBatchSpeech(){
  const result=await api('/api/speech-plan',{project,provider});
  $('#batch-provider-label').textContent=providerName(provider);
  $('#batch-plan').innerHTML=result.lines.map(item=>`<div class="batch-plan-row"><span>${item.scene+1}.${item.line+1}</span><strong>${escape(item.nameZh||item.name)}</strong><small>${item.mode==='manual'?'手动':item.mode==='default'?'默认音色':'自动识别'}${item.current?' · 已匹配':''}</small></div>`).join('')||'<p class="hint">没有可配音的台词</p>';
  $('#batch-speech-dialog').showModal();
}
async function batchSpeech(){
  const origin=project,snapshot=structuredClone(project),keys=new Map(snapshot.scenes.flatMap(s=>s.lines.map(l=>[l.id,voiceKey(l,snapshot)])));
  await save();
  const request=await api('/api/speech-project',{project:snapshot,provider,scope:$('#batch-scope').value});
  $('#batch-speech-dialog').close();
  await watchJob(request.jobId,async result=>{
    if(project!==origin){toast('批量配音已完成，结果保存在任务记录中');return;}
    const updates=new Map(result.project.scenes.flatMap(s=>s.lines.filter(l=>l.audio).map(l=>[l.id,l])));let merged=0,skipped=0;checkpoint();
    for(const s of project.scenes)for(const l of s.lines){const update=updates.get(l.id);if(!update)continue;if(voiceKey(l)!==keys.get(l.id)){skipped++;continue;}for(const key of AUDIO_FIELDS)if(update[key]!==undefined)l[key]=update[key];merged++;}
    changed();renderDesk();await save();toast(`批量配音完成：更新 ${merged} 句${skipped?'，保留 '+skipped+' 句进行中的修改':''}`);
  });
}
async function importFile(file,kind,character,extra={}){
  if(!file)return null;
  if(file.size>60*1024*1024)throw new Error('文件超过 60MB；请先转为压缩音频再导入');
  const data=await new Promise((resolve,reject)=>{const r=new FileReader();r.onload=()=>resolve(r.result.split(',')[1]);r.onerror=reject;r.readAsDataURL(file);});
  const item=await api('/api/import',{name:file.name,data,kind,character,...extra});await refreshCatalog();return item;
}

async function renderVoices(){
  const seq=++voiceRenderSeq;
  const activeId=voiceCharacter;
  const allChars=voiceCharacters();
  $('#voice-list').innerHTML=allChars.map(c=>`<button data-voice="${escape(c.id)}" class="voice-person ${c.id===activeId?'active':''}">${avatarBadge(c)}<span><strong>${escape(c.nameZh)}</strong><small>${escape(voiceRefSummaryText(c))}</small></span></button>`).join('');
  const c=voiceChar(activeId);
  const displayName=c?.nameZh||activeId;
  $('#voice-name').textContent=displayName+' · 角色音色';
  $('#voice-description').textContent=c?.intro||c?.selectionReason||'';
  const importLabel=$('#import-ref-label');
  if(importLabel)importLabel.textContent=`＋ 导入参考音频到「${displayName}」`;
  const hasMemory=catalog.characters.some(x=>x.id===activeId)||['producer','president'].includes(activeId);
  showResource('#character-memory-link',hasMemory&&studioResources.memory,'#'+encodeURIComponent(activeId));
  const [data,status]=await Promise.all([api('/api/character?id='+encodeURIComponent(activeId)),api('/api/status')]);
  if(seq!==voiceRenderSeq)return;
  const refItems=data.references||[];
  const imported=catalog.sounds.filter(s=>s.kind==='voice'&&s.character===activeId);
  const totalCount=refItems.length+imported.length;
  const totalSeconds=[...refItems,...imported].reduce((sum,item)=>sum+(Number(item.seconds)||0),0);
  const moveOptions='<option value="">移至其他角色…</option>'+allChars.filter(x=>x.id!==activeId).map(x=>`<option value="${escape(x.id)}">${escape(x.nameZh)}</option>`).join('');
  const summaryHtml=totalCount?`<div class="voice-ref-summary"><span>当前共 <strong>${totalCount}</strong> 段参考音频${totalSeconds>0?`（累计约 ${totalSeconds.toFixed(1)} 秒）`:''}</span>${imported.length?`<button type="button" class="ref-clear-btn" data-clear-refs="imported">清空手动导入 (${imported.length})</button>`:''}</div>`:'';
  const syncedHtml=refItems.map(r=>`<div class="ref-card"><div class="ref-card-head"><div class="ref-meta"><p class="ref-title">${escape(r.text||r.file)}</p><div class="ref-tags"><span class="ref-tag">游戏原声</span>${Number(r.seconds)>0?`<span class="ref-duration">${Number(r.seconds).toFixed(1)}s</span>`:''}${r.sourceUrl?`<a class="ref-source" href="${escape(r.sourceUrl)}" target="_blank" rel="noreferrer">剧情来源 ↗</a>`:''}</div></div><div class="ref-actions"><button type="button" class="ref-delete-btn" data-delete-ref-kind="synced" data-delete-ref-file="${escape(r.file)}" data-delete-ref-name="${escape(r.text||r.file)}">删除</button></div></div><audio controls preload="none" src="/media/library/voices/${encodeURIComponent(activeId)}/${encodeURIComponent(r.file)}"></audio></div>`).join('');
  const importedHtml=imported.map(r=>`<div class="ref-card is-imported"><div class="ref-card-head"><div class="ref-meta"><p class="ref-title">${escape(r.name)}</p><div class="ref-tags"><span class="ref-tag is-import">手动导入</span>${Number(r.seconds)>0?`<span class="ref-duration">${Number(r.seconds).toFixed(1)}s</span>`:''}</div></div><div class="ref-actions"><select class="ref-move-select" data-move-ref="${escape(r.id)}" data-move-name="${escape(r.name)}" aria-label="将此参考音频移至其他角色">${moveOptions}</select><button type="button" class="ref-delete-btn" data-delete-ref-kind="imported" data-delete-ref-id="${escape(r.id)}" data-delete-ref-name="${escape(r.name)}">删除</button></div></div><audio controls preload="none" src="${escape(r.url)}"></audio></div>`).join('');
  $('#voice-ref-list').innerHTML=totalCount?(summaryHtml+syncedHtml+importedHtml):'<p class="hint voice-ref-empty">当前角色还没有参考音频。可点击上方「导入参考音频」添加干净人声，或获取游戏原声参考；通用预听音色无需参考音频。</p>';
  const pill=$('#irodori-status');
  pill.textContent=status.irodori.ready?'本机服务在线':'Irodori 尚未启动';
  pill.classList.toggle('is-online',!!status.irodori.ready);
  pill.classList.toggle('is-offline',!status.irodori.ready);
  $('#irodori-detail').textContent=status.irodori.ready?`服务 ${status.irodoriUrl} · 当前服务已连接，可直接试听与生成角色配音。`:`服务 ${status.irodoriUrl} · 尚未检测到服务，请先启动本地 Irodori 服务后再试听或生成。`;
  $('#fish-status').textContent=status.fish.configured?`已连接现有 Key · ${status.fish.mappedVoices} 人映射 · ${status.fish.model}`:'尚未找到 Fish Key';
}
async function testVoice(engine){const request=await api('/api/speech',{line:{speaker:voiceCharacter,text:$('#voice-test-text').value},provider:engine});await watchJob(request.jobId,async result=>{$('#voice-test-audio').src=result.audio;$('#voice-test-audio').hidden=false;await $('#voice-test-audio').play();});}
async function renderTools(){const s=await api('/api/status');$('#tool-status').innerHTML=[['Spine 3.6',`${catalog.stats.localOutfits} 套本地衣装就绪`],['FFmpeg',s.ffmpeg?'已安装 · H.264 / AAC':'未安装'],['Fish S2.1 Pro Free',s.fish.configured?`${s.fish.mappedVoices} 人音色 · Key 已配置`:'未找到 Key'],['Irodori 服务',s.irodori.ready?'本机服务在线':'请启动配置的 Irodori 服务']].map(([a,b])=>`<div class="tool-card"><b>${a}</b><span>${b}</span></div>`).join('');$('#paths-note').textContent=`制作台：${s.root} ｜ 原素材：${s.source} ｜ 成品：${s.outputs}`;}

// Narcissuu 工程音效时间解析：与 studio/mixing.py 的 effect_events 保持一致（支持 scene 场首与 speech-end 语音尾锚点）
function resolveNarcissuuSoundEvents(scene,entries,start,end){
  const byId=new Map(entries.map(e=>[e.data.id,e]));
  const cues=[...(scene.se?[{url:scene.se}]:[]),...(scene.soundCues||[])];
  const events=[];
  for(const cue of cues){
    if(!cue?.url)continue;
    const entry=byId.get(cue.lineId);
    if(cue.lineId&&!entry)continue;
    let anchor=entry&&cue.anchor!=='scene'?entry.start:start;
    if(entry&&cue.anchor==='speech-end'){
      const lineData=entry.data||{};
      const speechDur=Number(lineData.audioDuration)||Math.max(0,Number(lineData.duration||0)-Number(lineData.postGap||0));
      anchor+=Math.min(entry.end-entry.start,speechDur);
    }
    const at=Math.max(start,anchor+Number(cue.offset||0));
    const volume=Math.max(0,Math.min(.65,Number(cue.volume??.3)));
    if(at<end&&volume)events.push({...cue,time:at,volume});
  }
  return events;
}
function syncPlayback(){
  const current=locate(project,time),l=current.data,s=project.scenes[current.scene],offset=time-current.start;
  if(si!==current.scene||li!==current.line){si=current.scene;li=current.line;renderDesk();}
  const key=`${si}/${li}`;
  if(time<current.start){audio.pause();audioKey='';}else if(audioKey!==key){audio.pause();audioKey=key;if(l.audio){audio.src=l.audioPlayback||l.audio;audio.currentTime=Math.max(0,Math.min(offset,l.audioDuration||offset));audio.play().catch(()=>{});}}
  const timing=timeline(project),span=timing.scenes[si],sceneEntries=timing.items.filter(e=>e.scene===si),byId=new Map(sceneEntries.map(e=>[e.data.id,e]));
  musicPlayer.sync(project,time,catalog,playbackRate);
  const isNarcissuu=project.dialogueStyle?.theme==='narcissuu'||(!project.dialogueStyle?.theme&&project.stylePreset==='narcissuu');
  if(isNarcissuu){
    for(const ev of resolveNarcissuuSoundEvents(s,sceneEntries,span.start,span.end)){if(ev.time>lastCueTime&&ev.time<=time){const source=catalog.sounds.find(x=>x.url===ev.url);const player=new Audio(source?.previewUrl||ev.url);player.volume=ev.volume;player.playbackRate=playbackRate;player.play().catch(()=>{});if(ev.maxSeconds)setTimeout(()=>player.pause(),Number(ev.maxSeconds)/playbackRate*1000);soundPlayers.push(player);}}
  }else{
    const cues=[...(s.soundCues||[])];if(s.se)cues.push({url:s.se,offset:0});
    for(const cue of cues){const e=byId.get(cue.lineId),at=(e?e.start:span.start)+Number(cue.offset||0);if(at>lastCueTime&&at<=time){const source=catalog.sounds.find(x=>x.url===cue.url);const player=new Audio(source?.previewUrl||cue.url);player.volume=Number(cue.volume??.3);player.playbackRate=playbackRate;player.play().catch(()=>{});if(cue.maxSeconds)setTimeout(()=>player.pause(),Number(cue.maxSeconds)/playbackRate*1000);soundPlayers.push(player);}}
  }
  lastCueTime=time;soundPlayers=soundPlayers.filter(p=>!p.ended);
}
function togglePlay(){if(previewMode==='video'){const player=$('#export-player');if(player.paused)player.play().catch(e=>toast(e.message));else player.pause();return;}if(playing){stop();return;}const total=timeline(project).total;if(time>=total-0.05)time=0;playing=true;playStart=performance.now()/1000-time/playbackRate;lastCueTime=time-.001;audio.playbackRate=playbackRate;audioKey=bgmKey='';$('#play').textContent='Ⅱ 暂停预览';}
async function frame(now){
  requestAnimationFrame(frame);if(busy||!stage||!project||view!=='desk'||now-lastFrame<33)return;lastFrame=now;busy=true;
  try{
    if(previewMode==='video')return;
    if(playing){time=(performance.now()/1000-playStart)*playbackRate;const total=timeline(project).total;if(time>=total){time=total;stop();}else syncPlayback();$('#seek').value=time;$('#play-time').textContent=format(time);await stage.draw(project,time);}
    else if(!audio.paused&&line()?.audio&&audio.src===new URL(line().audioPlayback||line().audio,location.href).href){const entry=timeline(project).items.find(e=>e.scene===si&&e.line===li);await stage.draw(project,entry.start+Math.min(audio.currentTime,line().duration-0.01));}
    else await stage.draw(project,time,{sceneIndex:si,lineIndex:li,stillText:false});
    $('#stage-loading').hidden=true;renderAnimations();
  }catch(error){$('#stage-warning').textContent=error.message;$('#stage-warning').hidden=false;}finally{busy=false;}
}

$$('[data-view]').forEach(b=>b.onclick=()=>setView(b.dataset.view));
$('#open-assets').onclick=()=>setView('assets');$('#refresh-catalog').onclick=()=>guarded(async()=>{await refreshCatalog();toast('已刷新本机素材');});
$('#save-project').onclick=()=>guarded(async()=>{await save();toast('工程已保存到本地');});
$('#project-title').oninput=e=>edit(()=>project.title=e.target.value,{render:false});
$('#project-select').onchange=e=>guarded(()=>loadProject(e.target.value));
$('#new-project').onclick=()=>guarded(async()=>{await save();const next=structuredClone(project);next.id='story-'+uid();next.title='新怪文书';next.scenes=[{id:uid(),name:'事务所 / 白天',background:scene().background,cast:structuredClone(scene().cast.slice(0,1)),lines:[{id:uid(),speaker:scene().cast[0]?.character||'narrator',text:'',translation:'',emotion:'calm',duration:3}]}];await api('/api/project',next);await refreshProjects(next.id);await loadProject(next.id);});
$('#undo').onclick=()=>{if(!undo.length)return toast('没有可撤销的修改');stop();project=JSON.parse(undo.pop());changed();renderDesk();};
$('#scene-select').onchange=e=>selectLine(Number(e.target.value),0);$('#scene-name').oninput=e=>edit(()=>scene().name=e.target.value,{render:false});
$('#line-list').onclick=e=>{const b=e.target.closest('[data-line]');if(b)selectLine(si,Number(b.dataset.line));};
$('#timeline-blocks').onclick=e=>{const b=e.target.closest('[data-seek]');if(b)selectLine(Number(b.dataset.si),Number(b.dataset.li));};
$('#add-line').onclick=()=>edit(()=>{scene().lines.push({id:uid(),speaker:line()?.speaker||scene().cast[0]?.character||'narrator',text:'',translation:'',emotion:'calm',duration:3.5});li=scene().lines.length-1;});
$('#delete-line').onclick=()=>{if(scene().lines.length<2)return toast('每个场景至少保留一句台词');edit(()=>scene().lines.splice(li,1));};
$('#add-scene').onclick=()=>edit(()=>{const s=structuredClone(scene());s.id=uid();s.name='新场景';s.lines=[{id:uid(),speaker:scene().cast[0]?.character||'narrator',text:'',translation:'',emotion:'calm',duration:3.5}];project.scenes.push(s);si=project.scenes.length-1;li=0;});
$('#duplicate-scene').onclick=()=>edit(()=>{const s=structuredClone(scene());s.id=uid();s.name+=' / 副本';project.scenes.splice(si+1,0,s);si++;li=0;});
$('#delete-scene').onclick=()=>{if(project.scenes.length<2)return toast('工程至少保留一个场景');edit(()=>{project.scenes.splice(si,1);si=Math.max(0,si-1);li=0;});};
for(const [selector,field] of [['#line-text','text'],['#line-translation','translation']])$(selector).oninput=e=>{checkpoint();line()[field]=e.target.value;if(field==='text')invalidateAudio(line());else refreshCaptionTiming(line());renderAnnotation();changed();renderTimeline();};
$('#line-duration').onchange=e=>{const d=Number(e.target.value);if(d<0.4||d>300)return toast('时长需为 0.4–300 秒');if(line().audioDuration&&d<line().audioDuration)return toast('时长不能短于配音；请调整语速并重新生成，避免截断词句');edit(()=>{line().duration=d;if(line().audioDuration)line().postGap=d-line().audioDuration;});};
$('#line-pre-gap').onchange=e=>edit(()=>line().preGap=Math.max(0,Math.min(5,Number(e.target.value))));
$('#line-post-gap').onchange=e=>edit(()=>{line().postGap=Math.max(0,Math.min(5,Number(e.target.value)));if(line().audioDuration)line().duration=line().audioDuration+line().postGap;});
$('#line-rate').onchange=e=>edit(()=>{if(e.target.value==='')delete line().speechRate;else line().speechRate=Math.max(.7,Math.min(1.3,Number(e.target.value)));invalidateAudio(line());});
$('#scene-blank-gap').onchange=e=>edit(()=>{scene().backgroundPause=Math.max(0,Math.min(4,Number(e.target.value)));scene().actorFade=scene().backgroundPause ? .22 : 0;});
$('#speaker-select').onchange=e=>edit(()=>{line().speaker=e.target.value;invalidateAudio(line());const i=scene().cast.findIndex(c=>c.character===e.target.value);if(i>=0)castIndex=i;});
$('#line-voice').onchange=e=>edit(()=>{line().voiceCharacter=e.target.value;invalidateAudio(line());});
$('#default-voice').onchange=e=>edit(()=>{project.defaultVoiceCharacter=e.target.value;});
$('#batch-speech-open').onclick=()=>guarded(openBatchSpeech);$('#batch-speech-start').onclick=()=>guarded(batchSpeech);
$('#speak-line').onclick=()=>guarded(voiceLine);$('#tts-provider').onchange=e=>{provider=e.target.value;project.ttsProvider=provider;changed();renderAnnotation();};
$('#line-provider').onchange=e=>edit(()=>{line().voiceProvider=e.target.value;invalidateAudio(line());});
$('#preflight-project').onclick=()=>guarded(async()=>{const origin=project,snapshot=structuredClone(project),keys=new Map(snapshot.scenes.flatMap(s=>s.lines.map(l=>[l.id,voiceKey(l,snapshot)])));const result=await api('/api/preflight-project',{project:snapshot,provider});if(project!==origin)return;checkpoint();const updates=new Map(result.project.scenes.flatMap(s=>s.lines.map(l=>[l.id,l])));let skipped=0;for(const s of project.scenes)for(const l of s.lines){if(voiceKey(l)!==keys.get(l.id)){skipped++;continue;}const update=updates.get(l.id);for(const key of ['speechPreflight','deliveryEmotion','deliveryIntent']){if(update[key]!==undefined)l[key]=update[key];else delete l[key];}}changed();renderDesk();const r=result.report.summary;$('#project-preflight-status').textContent=`整稿 ${r.lines} 句 · ${r.autoCorrected} 句预审纠正 · ${r.blocked} 句需修订${skipped?' · 保留 '+skipped+' 句正在编辑的修改':''}`;await save();toast(r.blocked?'预审完成：问题句已标出，生成前须修订':'整稿预审完成，原台词和字幕已保留');});
$('#retry-line').onclick=()=>guarded(async()=>{edit(()=>{line().audioTake=Number(line().audioTake||0)+1;invalidateAudio(line());});await voiceLine();});
$('#review-line').onclick=()=>guarded(async()=>{const target=line(),signature=voiceKey(target),origin=project;const response=await api('/api/review-speech',{line:target,provider,defaultVoiceCharacter:project.defaultVoiceCharacter});await watchJob(response.jobId,async result=>{if(project!==origin||voiceKey(target)!==signature)return toast('审查完成，当前台词已修改，结果保留在任务记录中');checkpoint();Object.assign(target,result.audioResult);changed();renderDesk();await save();toast(result.regenerated?'问题句或旧调用已自动重生成并通过审查':'当前音声通过审查，无需重新生成');});});
$('#play-line').onclick=()=>guarded(async()=>{if(!line()?.audio)throw new Error('本句还没有配音');stop();audio.src=line().audioPlayback||line().audio;await audio.play();});
$('#mode-script').onclick=()=>{$('#raw-script').value=toScript();$('#cards-mode').hidden=true;$('#script-mode').hidden=false;$('#mode-script').classList.add('active');$('#mode-cards').classList.remove('active');};
$('#mode-cards').onclick=()=>{$('#cards-mode').hidden=false;$('#script-mode').hidden=true;$('#mode-cards').classList.add('active');$('#mode-script').classList.remove('active');};
$('#compile-script').onclick=()=>guarded(async()=>{try{const compiled=await api('/api/compile',{text:$('#raw-script').value,project});checkpoint();project=compiled;si=li=0;changed();renderDesk();$('#compile-error').textContent='';toast('已应用台本');}catch(error){$('#compile-error').textContent=error.message;throw error;}});
$('#choose-background').onclick=$('#background-preview').onclick=()=>{assetTab='backgrounds';setView('assets');};
$('#cast-list').onclick=e=>{const remove=e.target.closest('[data-remove-cast]');if(remove){edit(()=>scene().cast.splice(Number(remove.dataset.removeCast),1));return;}const row=e.target.closest('[data-cast]');if(row){castIndex=Number(row.dataset.cast);renderDesk();}};
$('#add-cast').onclick=()=>{$('#cast-options').innerHTML=[...catalog.characters,...Object.entries(catalog.silhouettes).map(([id,s])=>({id,nameZh:s.name,avatar:s.url}))].map(c=>`<button class="cast-option" data-add-character="${escape(c.id)}">${avatarBadge(c,'dialog-avatar')}<span>${escape(c.nameZh)}</span></button>`).join('');$('#cast-dialog').showModal();};
$('#cast-options').onclick=e=>{const b=e.target.closest('[data-add-character]');if(!b)return;const id=b.dataset.addCharacter,c=char(id),silhouette=catalog.silhouettes[id];if(scene().cast.some(x=>x.character===id))return toast('角色已经出场');if(scene().cast.length>=4)return toast('每场最多支持四名角色');edit(()=>{scene().cast.push({character:id,...(silhouette?{type:'silhouette'}:{outfit:c.defaultOutfit}),x:0.5,y:.12,scale:1.04,flip:false});castIndex=scene().cast.length-1;});$('#cast-dialog').close();};
$('#outfit-select').onchange=e=>edit(()=>cast().outfit=e.target.value);
$('#export-stand').onclick=()=>guarded(async()=>{if(!cast())throw new Error('请先选择出场角色');const png=await stage.transparentStand(cast());const r=await api('/api/frame',{data:png.split(',')[1]});$('#job-tray').hidden=false;$('#job-label').textContent='透明立绘已保存';$('#job-message').textContent=r.path;$('#job-result').innerHTML=`<a href="${r.url}" target="_blank">打开透明 PNG ↗</a>`;toast('透明全身立绘已保存到本地');});
for(const [selector,field] of [['#cast-x','x'],['#cast-y','y'],['#cast-scale','scale']])$(selector).oninput=e=>{checkpoint();cast()[field]=Number(e.target.value);changed();renderCastControls();};
$('#cast-framing').onchange=e=>edit(()=>cast().framing=e.target.value);
$('#cast-flip').onchange=e=>edit(()=>cast().flip=e.target.checked);
$('#emotion-grid').onclick=e=>{const b=e.target.closest('[data-emotion]');if(b)edit(()=>{line().emotion=b.dataset.emotion;line().voiceStyle='auto';line().voiceStyleManual=false;invalidateAudio(line());delete line().motion;delete line().face;delete line().mouth;});};
for(const [selector,field] of [['#motion-select','motion'],['#face-select','face'],['#mouth-select','mouth']])$(selector).onchange=e=>edit(()=>{line()[field]=e.target.value;line()[field+'Manual']=!!e.target.value;});
for(const [selector,field] of [['#bgm-select','bgm'],['#se-select','se']])$(selector).onchange=e=>edit(()=>scene()[field]=e.target.value);
$('#bgm-volume').oninput=e=>{scene().bgmVolume=Number(e.target.value);$('#bgm-volume-value').textContent=`${Math.round(scene().bgmVolume/.25*100)}% 参考音量`;changed();};
$('#continuous-music').onchange=e=>edit(()=>project.continuousMusic=e.target.checked);
$('#npc-mode').onchange=e=>edit(()=>scene().npcMode=e.target.checked?'auto':'cast');
$('#show-dialogue').onchange=e=>edit(()=>project.showDialogue=e.target.checked);$('#typewriter').onchange=e=>edit(()=>project.typewriter=e.target.checked);
$('#dialogue-mode').onchange=e=>edit(()=>{project.dialogueStyle={...project.dialogueStyle,mode:e.target.value};});
$('#dialogue-theme').onchange=e=>edit(()=>{project.dialogueStyle={...project.dialogueStyle,theme:e.target.value};});
$('#dialogue-max-lines').onchange=e=>edit(()=>{project.dialogueStyle={...project.dialogueStyle,maxLines:Number(e.target.value)};});
$('#subtitle-show-speaker').onchange=e=>edit(()=>{project.dialogueStyle={...project.dialogueStyle,showSpeaker:e.target.checked};});
for(const [id,key] of [['dialogue-size','fontSize'],['dialogue-height','boxHeight']])$('#'+id).oninput=e=>{project.dialogueStyle={...project.dialogueStyle,[key]:Number(e.target.value)};$('#'+id+'-value').textContent=e.target.value+' px';changed();};
$('#edit-caption').onclick=()=>{$('#caption-editor').value=line()?.translation||line()?.text||'';$('#caption-edit-dialog').showModal();};$('#stage').ondblclick=()=>$('#edit-caption').click();
$('#caption-editor').oninput=e=>{line().translation=e.target.value;$('#line-translation').value=e.target.value;refreshCaptionTiming(line());changed();renderTimeline();};
$('#transition-select').onchange=e=>edit(()=>scene().transition={...scene().transition,type:e.target.value,duration:Number($('#transition-duration').value||.6)});
$('#transition-duration').onchange=e=>edit(()=>scene().transition={...scene().transition,duration:Number(e.target.value)});
$('#preview-transition').onclick=()=>{stop();time=timeline(project).scenes[si].start;togglePlay();};
for(const [id,key] of [['line-bgm-select','musicCues'],['line-se-select','soundCues']])$('#'+id).onchange=e=>edit(()=>{scene()[key]=(scene()[key]||[]).filter(c=>c.lineId!==line().id);if(e.target.value)scene()[key].push({lineId:line().id,url:e.target.value,volume:key==='musicCues'?(scene().bgmVolume??.25):.45});});
$('#voice-style').onchange=e=>edit(()=>{line().voiceStyle=e.target.value;line().voiceStyleManual=e.target.value!=='auto';invalidateAudio(line());});
$('#eye-direction').onchange=e=>edit(()=>line().eyeDirection=e.target.value);
$('#acting-notes').onchange=e=>edit(()=>line().actingNotes=e.target.value);
$('#micro-acting').onchange=e=>edit(()=>project.performancePlugin={...project.performancePlugin,microActing:e.target.checked});
$('#music-ducking').onchange=e=>edit(()=>project.mixSettings={version:'voice-first-v6',threshold:.06,ratio:2.5,attackMs:25,releaseMs:550,musicPresenceDb:-2.8,...project.mixSettings,ducking:e.target.checked});
$('#show-facts').onclick=()=>guarded(async()=>{const id=cast()?.character||line()?.speaker;if(!char(id))throw new Error('请选择偶像角色');const d=await api('/api/character?id='+id);$('#facts-content').textContent=d.facts||'没有角色资料';$('#facts-dialog').showModal();});
$('#play').onclick=togglePlay;$('#seek').oninput=e=>{if(previewMode==='video'){$('#export-player').currentTime=Number(e.target.value);}else seekLive(e.target.value,false);};
$('#seek').onchange=e=>{if($('#seek-autoplay').checked){if(previewMode==='video')$('#export-player').play().catch(()=>{});else if(!playing)togglePlay();}};
$('#playback-rate').onchange=e=>{const resume=playing;stop();playbackRate=Number(e.target.value);$('#export-player').playbackRate=playbackRate;audio.playbackRate=playbackRate;if(resume)togglePlay();};
$('#preview-mode').onchange=e=>setPreviewMode(e.target.value);
$('#video-select').onchange=e=>{if(e.target.value){$('#export-player').src=e.target.value;setPreviewMode('video');}};
$('#refresh-videos').onclick=()=>guarded(refreshVideos);
$('#export-player').ontimeupdate=e=>{if(previewMode!=='video')return;time=e.target.currentTime;$('#seek').max=e.target.duration||1;$('#seek').value=time;$('#play-time').textContent=format(time);$('#end-time').textContent=format(e.target.duration||0);};
$('#export-player').onseeked=e=>{if($('#seek-autoplay').checked&&previewMode==='video')e.target.play().catch(()=>{});};
$('#performance-enabled').onchange=e=>edit(()=>project.performancePlugin={...project.performancePlugin,enabled:e.target.checked});
$('#performance-intensity').oninput=e=>{project.performancePlugin={...project.performancePlugin,intensity:Number(e.target.value)};changed();};
$('#capture-frame').onclick=()=>guarded(async()=>{const r=await api('/api/frame',{data:$('#stage').toDataURL('image/png').split(',')[1]});toast('画面已保存到 outputs');$('#job-tray').hidden=false;$('#job-label').textContent='画面已保存';$('#job-message').textContent=r.path;$('#job-result').innerHTML=`<a href="${r.url}" target="_blank">打开 PNG ↗</a>`;});
$('#fullscreen').onclick=()=>$('.stage-wrap').requestFullscreen();
$$('[data-asset-tab]').forEach(b=>b.onclick=()=>{assetTab=b.dataset.assetTab;assetTag='';assetPage=0;renderAssets();});
$('#asset-search').oninput=()=>{assetPage=0;renderAssets();};$('#asset-character').onchange=()=>{assetPage=0;renderAssets();};
$('#asset-tags').onclick=e=>{const b=e.target.closest('[data-tag]');if(b){assetTag=b.dataset.tag;assetPage=0;renderAssets();}};
$('#asset-pagination').onclick=e=>{const b=e.target.closest('[data-page]');if(b){assetPage=Number(b.dataset.page);renderAssets();$('#asset-grid').scrollIntoView({behavior:'smooth'});}};
let labelingAsset='';
$('#asset-grid').onclick=e=>guarded(async()=>{
  const referenceButton=e.target.closest('[data-bind-reference]');if(referenceButton){bindingReference=referenceButton.dataset.bindReference;const ref=catalog.musicReferences.find(r=>r.id===bindingReference);$('#music-reference-title').textContent=ref.name;$('#music-bind-select').innerHTML='<option value="">选择本地音乐</option>'+catalog.sounds.filter(s=>s.kind==='bgm'&&s.available!==false).map(s=>`<option value="${s.id}">${escape(s.name)}</option>`).join('');$('#music-reference-dialog').showModal();return;}
  const useReference=e.target.closest('[data-use-reference]');if(useReference){const ref=catalog.musicReferences.find(r=>r.id===useReference.dataset.useReference);edit(()=>{scene().bgm=ref.url;scene().bgmVolume=.25;});toast('音乐已用于当前场景');return;}
  const labelButton=e.target.closest('[data-label-asset]');if(labelButton){const item=[...catalog.backgrounds,...catalog.sounds,...catalog.outfits].find(x=>x.id===labelButton.dataset.labelAsset);labelingAsset=item.id;$('#label-name').value=item.name;$('#label-tags').value=(item.tags||[]).join(', ');$('#label-dialog').showModal();return;}
  const deleteImportButton=e.target.closest('[data-delete-import]');if(deleteImportButton){await armInlineConfirm(deleteImportButton,'确认删除？',async()=>{releaseCardAudio(deleteImportButton.closest('.asset-card'));await api('/api/import/delete',{id:deleteImportButton.dataset.deleteImport});await refreshCatalog();toast(`已删除素材「${deleteImportButton.dataset.deleteName||''}」`);});return;}

  const bgButton=e.target.closest('[data-use-bg]');if(bgButton){const b=catalog.backgrounds.find(x=>x.id===bgButton.dataset.useBg);edit(()=>scene().background=b.url);setView('desk');return;}
  const outfitButton=e.target.closest('[data-use-outfit]');if(outfitButton){let o=catalog.outfits.find(x=>x.id===outfitButton.dataset.useOutfit);if(!o.available){await sync('outfit',o.id);o=catalog.outfits.find(x=>x.id===o.id);}const c=catalog.characters.find(c=>c.idolId===o.idolId);edit(()=>{let i=scene().cast.findIndex(x=>x.character===c.id);if(i<0){if(scene().cast.length>=4)throw new Error('每场最多四名角色，请先移除一个');scene().cast.push({character:c.id,outfit:o.id,x:0.5,y:0,scale:1,flip:false});i=scene().cast.length-1;}scene().cast[i].outfit=o.id;castIndex=i;});setView('desk');return;}
  const requestedSound=e.target.closest('[data-download-sound]');if(requestedSound){guarded(async()=>{const r=await api('/api/sound-download',{id:requestedSound.dataset.downloadSound});await watchJob(r.jobId,async sound=>{await refreshCatalog();edit(()=>{scene()[sound.kind==='bgm'?'bgm':'se']=sound.url;if(sound.kind==='bgm')scene().bgmVolume=.25;});toast('已按需下载并用于本场');});});return;}
  const soundButton=e.target.closest('[data-use-sound]');if(soundButton){const s=catalog.sounds.find(x=>x.id===soundButton.dataset.useSound);edit(()=>{scene()[s.kind==='bgm'&&!s.jingle?'bgm':'se']=s.url;if(s.kind==='bgm'&&!s.jingle)scene().bgmVolume=.25;});toast('声音已用于当前场景');}
});
let bindingReference='';
$('#music-bind-save').onclick=()=>guarded(async()=>{await api('/api/music-bind',{reference:bindingReference,sound:$('#music-bind-select').value});await refreshCatalog();$('#music-reference-dialog').close();toast('已绑定本地音乐');});
$('#music-reference-file').onchange=e=>guarded(async()=>{const item=await importFile(e.target.files[0],'bgm',undefined,{category:'galgame-music'});if(!item)return;await api('/api/music-bind',{reference:bindingReference,sound:item.id});await refreshCatalog();e.target.value='';$('#music-reference-dialog').close();toast('音乐已导入并绑定');});
$('#label-save').onclick=()=>guarded(async()=>{await api('/api/asset-label',{id:labelingAsset,name:$('#label-name').value,tags:$('#label-tags').value.split(/[,，]/)});await refreshCatalog();$('#label-dialog').close();toast('标注已保存到本地');});
$('#sync-sounds').onclick=()=>{setView('assets');assetTab='sounds';assetTag='Galgame 纯音乐';assetPage=0;renderAssets();};
$('#download-all-outfits').onclick=()=>guarded(()=>sync('outfits-all'));
setInterval(()=>{if(view==='assets')guarded(async()=>{const state=await api('/api/wardrobe-status');updateWardrobeStatus(state);if(state.running&&state.processed%10<5)await refreshCatalog();});},15000);
$('#sync-backgrounds').onclick=()=>guarded(()=>sync('backgrounds'));$('#sync-outfits').onclick=()=>guarded(()=>sync('outfits'));$('#asset-file').onchange=e=>guarded(async()=>{const selected=$('#asset-kind').value;await importFile(e.target.files[0],selected==='galgame'?'bgm':selected,undefined,selected==='galgame'?{category:'galgame-music'}:{});e.target.value='';renderAssets();toast('素材已保存到本地');});
$('#line-audio-file').onchange=e=>guarded(async()=>{const item=await importFile(e.target.files[0],'se');const r=await api('/api/audio-info',{url:item.url});edit(()=>Object.assign(line(),r,{audio:item.url,audioProvider:'import'}));e.target.value='';});
$('#voice-list').onclick=e=>{const b=e.target.closest('[data-voice]');if(b){voiceCharacter=b.dataset.voice;guarded(renderVoices);}};
$('#voice-ref-list').onclick=e=>guarded(async()=>{
  const delBtn=e.target.closest('[data-delete-ref-kind]');
  if(delBtn){
    await armInlineConfirm(delBtn,'确认删除？',async()=>{
      releaseCardAudio(delBtn.closest('.ref-card'));
      const kind=delBtn.dataset.deleteRefKind;
      if(kind==='imported'){
        await api('/api/voice-ref/delete',{kind:'imported',id:delBtn.dataset.deleteRefId});
      }else{
        await api('/api/voice-ref/delete',{kind:'synced',character:voiceCharacter,file:delBtn.dataset.deleteRefFile});
      }
      await refreshCatalog();
      await renderVoices();
      toast(`已删除参考音频「${delBtn.dataset.deleteRefName||''}」`);
    });
    return;
  }
  const clearBtn=e.target.closest('[data-clear-refs]');
  if(clearBtn){
    await armInlineConfirm(clearBtn,'确认清空？',async()=>{
      releaseCardAudio($('#voice-ref-list'));
      const res=await api('/api/voice-ref/clear',{character:voiceCharacter,scope:clearBtn.dataset.clearRefs||'imported'});
      await refreshCatalog();
      await renderVoices();
      toast(`已清空 ${res.removed||0} 段手动导入的参考音频`);
    });
  }
});
$('#voice-ref-list').onchange=e=>guarded(async()=>{
  const moveSelect=e.target.closest('[data-move-ref]');
  if(!moveSelect||!moveSelect.value)return;
  const targetId=moveSelect.value;
  const targetName=voiceChar(targetId)?.nameZh||targetId;
  const fileName=moveSelect.dataset.moveName||'';
  releaseCardAudio(moveSelect.closest('.ref-card'));
  moveSelect.disabled=true;
  try{
    await api('/api/voice-ref/move',{id:moveSelect.dataset.moveRef,character:targetId});
    await refreshCatalog();
    await renderVoices();
    toast(`已将「${fileName}」移至「${targetName}」`);
  }finally{
    moveSelect.disabled=false;
  }
});
$('#sync-voice-ref').onclick=()=>guarded(()=>sync('references',voiceCharacter));$('#sync-all-refs').onclick=()=>guarded(()=>sync('references'));
$('#reference-file').onchange=e=>guarded(async()=>{
  const files=[...(e.target.files||[])];
  if(!files.length)return;
  const targetId=voiceCharacter;
  const targetName=voiceChar(targetId)?.nameZh||targetId;
  for(const file of files){
    await importFile(file,'voice',targetId);
  }
  e.target.value='';
  await renderVoices();
  toast(files.length>1?`已导入 ${files.length} 段参考音频到「${targetName}」`:`已导入「${files[0].name}」到「${targetName}」`);
});
$('#voice-test-edge').onclick=()=>guarded(()=>testVoice('edge'));$('#voice-test-irodori').onclick=()=>guarded(()=>testVoice('irodori'));$('#voice-test-fish').onclick=()=>guarded(()=>testVoice('fish'));
$('#export-open').onclick=()=>{const t=timeline(project);$('#export-summary').textContent=`${project.scenes.length} 场 · ${t.items.length} 句 · 约 ${format(t.total)} · 配音引擎：${providerName(provider)}`;$('#export-dialog').showModal();};
$('#export-start').onclick=()=>guarded(async()=>{const button=$('#export-start');button.disabled=true;try{await save();const request=await api('/api/export',{project,options:{width:Number($('#export-width').value),fps:Number($('#export-fps').value),quality:Number($('#export-quality').value),synthesize:$('#export-speech').checked,speechScope:$('#export-speech-scope').value,provider}});$('#export-dialog').close();await watchJob(request.jobId,async result=>{$('#job-result').innerHTML=`<a href="${result.url}" target="_blank">打开 MP4 ↗</a><a href="${result.subtitle}" download>双语字幕</a><a href="${result.project}" download>工程 JSON</a>`;$('#job-message').textContent=result.path;toast('MP4 和双语字幕已导出到 outputs');await loadProject(project.id);});}finally{button.disabled=false;}});
function download(name,data,type='application/json'){const blob=new Blob([data],{type});const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000);}
$('#export-json').onclick=()=>guarded(async()=>{await save();const r=await api('/api/project-copy',{project});toast('工程副本已保存到 outputs');$('#job-tray').hidden=false;$('#job-label').textContent='工程已导出';$('#job-message').textContent=r.path;$('#job-result').innerHTML=`<a href="${r.url}" target="_blank">查看工程 JSON ↗</a>`;});
$('#project-file').onchange=e=>guarded(async()=>{const file=e.target.files[0];const text=await file.text();let p;if(/\.(md|txt)$/i.test(file.name)){p=await api('/api/direct-script',{text,name:file.name});await refreshCatalog();}else{if(file.name.toLowerCase().endsWith('.json'))p=JSON.parse(text);else p=await api('/api/import-yaml',{text});p.id='import-'+uid();await api('/api/project',p);}await refreshProjects(p.id);await loadProject(p.id);e.target.value='';toast(p.directorReport?'已识别台本并自动编排分镜、服饰、表情和音乐':'工程已导入');});
$$('[data-close]').forEach(b=>b.onclick=()=>$('#'+b.dataset.close).close());$('#job-hide').onclick=()=>$('#job-tray').hidden=true;
document.addEventListener('keydown',e=>{if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='s'){e.preventDefault();guarded(save);}if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='z'&&!['TEXTAREA','INPUT'].includes(document.activeElement.tagName)){e.preventDefault();$('#undo').click();}if(e.code==='Space'&&!['INPUT','TEXTAREA','SELECT','BUTTON'].includes(document.activeElement.tagName)&&!$('dialog[open]')){e.preventDefault();togglePlay();}});
window.addEventListener('beforeunload',e=>{if(revision!==savedRevision){e.preventDefault();e.returnValue='';}});

guarded(async()=>{
  await refreshCatalog();
  const projects=await refreshProjects();
  stage=new Stage($('#stage'),catalog,{onWarning:message=>{$('#stage-warning').textContent=message;$('#stage-warning').hidden=false;}});
  requestAnimationFrame(frame);
  if(!projects.length){
    $('#stage-loading').textContent='还没有工程。可以导入中日台本，或在导演台立项。';
    return;
  }
  const requested=new URLSearchParams(location.search).get('project');
  await loadProject(projects.some(p=>p.id===requested)?requested:projects[0].id);
});
