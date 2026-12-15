"""Short test piece: a few V9 scenes rendered with current staging (base) and with the
reference-style staging (cued), same voices, for side-by-side review and the motion metric.

  python -B make_short_test.py [--scenes 3 4 21] [--variants base cued] [--render]
Writes projects/short-test-<variant>.json and, with --render, outputs/short-test-<variant>.mp4
plus outputs/motion-short-test-<variant>.json.
"""
import argparse,copy,json,subprocess,sys,time
from core import ROOT,WORK,PROJECTS,OUTPUTS,CONFIG,read_json,atomic_json,timeline,run,catalog,resolve_ffmpeg
from audio_tools import mix_project
import stage_gate

STAGING={
 'base':{},
 'cued':{'plugin':{'bodyPolicy':'caption-cued','stageMotion':True,'stageMotionStrength':1.0},
         'cast':{'framing':'chest','scale':.92,'y':.17},'scene':{'backgroundPause':0,'actorFade':0,'transition':{'type':'stripes','duration':.7}}},
}

def build(variant,scenes,source=None):
 from core import safe_id
 source=source or CONFIG.get('legacy_projects', {}).get('shortTestSource')
 if not source:raise ValueError('请用 --project 指定短片测试的来源工程')
 src=read_json(PROJECTS/f'{safe_id(source)}.json')
 if src is None:raise FileNotFoundError('找不到来源工程：'+source)
 p=copy.deepcopy(src);rule=STAGING[variant]
 p['scenes']=[copy.deepcopy(src['scenes'][i]) for i in scenes]
 p.update(id=f'short-test-{variant}',title=f'短篇测试 · {variant}',revisionOf=source)
 p['performancePlugin']={**p.get('performancePlugin',{}),**rule.get('plugin',{})}
 for s in p['scenes']:
  s.update(copy.deepcopy(rule.get('scene',{})))
  for c in s.get('cast',[]):c.update(rule.get('cast',{}))
 atomic_json(PROJECTS/f'{p["id"]}.json',p);return p

def render(p,analyze=True,output=None,*,allow_stage_issues=None,job=None):
 job=job or p['id']
 from core import safe_id
 folder=WORK/'jobs'/safe_id(job)
 stage_gate.enforce(p,folder/'stage-gate.json',allow_stage_issues)
 atomic_json(folder/'project.json',p);atomic_json(folder/'catalog.json',catalog())
 duration=timeline(p)[1];mix_project(p,folder/'mix.wav')
 out=output or OUTPUTS/f'{job}.mp4';out.parent.mkdir(parents=True,exist_ok=True);started=time.time()
 with (folder/'render.log').open('w',encoding='utf-8') as log:
  run(['node',str(ROOT/'render_video.mjs'),'--url',f'http://127.0.0.1:{CONFIG["port"]}/render.html?job={job}','--job',str(folder),'--output',str(out),'--width','1920','--fps','30','--quality','21','--duration',str(duration),'--playwright',CONFIG['playwright_module'],'--ffmpeg-bin',resolve_ffmpeg(),*stage_gate.worker_options(allow_stage_issues)],stdout=log,stderr=log)
 print('RENDERED',out,round(duration,1),'s in',round(time.time()-started),'s',flush=True)
 if analyze:
  analysis=ROOT/'reference_motion_analysis.py'
  if analysis.is_file():
   subprocess.run([sys.executable,'-B',str(analysis),str(out),'--name',job],check=True)
  else:
   print('未安装参考动作分析工具，已保留成片',file=sys.stderr)
 return out

if __name__=='__main__':
 a=argparse.ArgumentParser();a.add_argument('--scenes',type=int,nargs='+',default=[3,4,21]);a.add_argument('--variants',nargs='+',default=['base','cued']);a.add_argument('--render',action='store_true');a.add_argument('--project');a.add_argument('--allow-stage-issues');a=a.parse_args()
 for v in a.variants:
  p=build(v,a.scenes,a.project);print('BUILT',p['id'],round(timeline(p)[1],1),'s',flush=True)
  if a.render:render(p,allow_stage_issues=a.allow_stage_issues)
