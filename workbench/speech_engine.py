"""Shared Irodori synthesis and speech quality checks."""
import hashlib
import math
import os
import socket
import subprocess
import time
import uuid
from pathlib import Path

import requests
import core
from core import ROOT, asset_path, media_url

AUDIO = ROOT/'work/audio'
WORK = ROOT/'work/irodori'
QA_URL = 'http://127.0.0.1:7864'
LOCAL_IRODORI = 'http://127.0.0.1:8088'


def irodori_routing(*sources):
    """Extract speech routing metadata in order of caller precedence."""
    route = {}
    for source in sources:
        for key, fields in (('emotion', ('emotion', 'voiceStyle')), ('persona', ('persona',))):
            for field in fields:
                value = source.get(field)
                if key not in route and isinstance(value, str) and value.strip():
                    route[key] = value.strip()
    return route


def request_json(url,path,body=None,timeout=10):
    with requests.Session() as session:
        session.trust_env=False
        r=session.request('GET' if body is None else 'POST',url.rstrip('/')+path,json=body,timeout=timeout)
        r.raise_for_status();return r.json()

def ensure_qa():
    try:health=request_json(QA_URL,'/health')
    except Exception as exc:
        raise RuntimeError('CPU QA :7864 未就绪。请设置 SC_QA_DEVICE=cpu，再用配音环境运行 python -B speech_qa_server.py') from exc
    if not health.get('ready') or health.get('device')!='cpu':raise RuntimeError('QA :7864 必须以 SC_QA_DEVICE=cpu 启动，避免与 Irodori 争用显存')

def qa_audio(name,text,reading,*,number_kana=False):
    payload = {'name':name,'text':text,'expectedReading':reading}
    if number_kana:
        payload['numberKana'] = True
    result = request_json(QA_URL,'/check',payload,timeout=300)
    if number_kana and not result.get('numberKana'):
        raise RuntimeError('当前 CPU QA 服务不支持数字假名比较，请加载本次更新的 speech_qa_server.py')
    return result

def qa_passed(q):
    hum=q.get('humCount',len(q.get('unexpectedVocalizations',[])))
    peak=q.get('peak',q.get('acoustic',{}).get('peak',0))
    similarity=q.get('similarity',0)
    return bool(q.get('passed',True) and q.get('transcriptGate',{}).get('passed') and math.isfinite(similarity) and similarity>=.80 and hum==0 and not q.get('unexpectedVocalizations') and math.isfinite(peak) and peak>=.05)

def metadata(audio):
    from audio_tools import envelope
    from music import normalize
    path=core.asset_path(audio)
    duration=core.probe_audio(path);level=normalize(audio,'voice')
    return dict(audio=audio,audioPlayback=level['previewUrl'],audioDuration=duration,envelope=envelope(path),audioInputLufs=level['inputLufs'],audioTargetLufs=level.get('targetSourceLufs'))

def port_open(port):
    with socket.socket() as sock:
        sock.settimeout(.4);return sock.connect_ex(('127.0.0.1',port))==0

class IrodoriManager:
    """Use a configured server or manage a locally launched process tree."""
    def __init__(self, *, work=None, url=None, allow_existing=True, checkpoint=None):
        self.work = Path(work) if work is not None else WORK
        self.url = (url or core.CONFIG['irodori_url']).rstrip('/')
        self.allow_existing = allow_existing
        self.checkpoint = checkpoint
        self.process = None
        self.log = None
        self.cold = True
        self.owned = []

    def remember_tree(self):
        import psutil
        if self.process is None:return
        try:
            root=psutil.Process(self.process.pid)
            self.owned=list({(p.pid,p.create_time()):p for p in self.owned+[root]+root.children(recursive=True)}.values())
        except psutil.NoSuchProcess:pass

    def start(self):
        launcher = ROOT/'start-irodori.ps1'
        if self.allow_existing:
            try:
                health = request_json(self.url, '/health', timeout=2)
            except requests.RequestException:
                health = {}
            if health.get('status') == 'ok':
                self.cold = False
                return
        if self.url == LOCAL_IRODORI and port_open(8088):
            raise RuntimeError(':8088 已被占用，请检查 Irodori 服务；本总控只关闭自己启动的进程')
        if self.url != LOCAL_IRODORI or not launcher.is_file():
            raise RuntimeError('Irodori 未就绪。请先启动 Irodori 并设置 irodori_url；自动启动需要 start-irodori.ps1')
        self.work.mkdir(parents=True,exist_ok=True)
        self.log=(self.work/'irodori-server.log').open('ab')
        command=['powershell','-NoProfile','-ExecutionPolicy','Bypass','-File',str(launcher),'-Model','large']
        if self.checkpoint:command.extend(['-Checkpoint',str(self.checkpoint)])
        self.process=subprocess.Popen(command,cwd=ROOT,stdout=self.log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.cold=True;deadline=time.monotonic()+120
        while time.monotonic()<deadline:
            if self.process.poll() is not None:raise RuntimeError('Irodori 启动退出，检查 irodori-server.log')
            try:
                health=request_json(self.url,'/health',timeout=min(2,max(.1,deadline-time.monotonic())))
                model=health.get('model',{})
                if health.get('status')=='ok':
                    if 'Irodori-TTS-v4-Large-Quantized' not in model.get('hf_checkpoint','') or model.get('model_device')!='cuda':raise ValueError('服务并非 CUDA v4 Large Quantized')
                    self.remember_tree();return
            except ValueError:raise
            except Exception:pass
            time.sleep(.5)
        raise TimeoutError('Irodori /health 超过 120 秒未就绪')

    def stop(self):
        if self.process is None:
            if self.log:self.log.close();self.log=None
            return
        process=self.process
        # 先请求非强制进程树退出，宽限后才终止本总控拥有的树。
        try:
            self.remember_tree()
            try:
                subprocess.run(['taskkill','/PID',str(process.pid),'/T'],capture_output=True,timeout=15)
                process.wait(timeout=10)
            except (subprocess.TimeoutExpired,OSError):
                # taskkill 自身失败也不能跳过已登记子进程的清理。
                try:
                    subprocess.run(['taskkill','/PID',str(process.pid),'/T','/F'],capture_output=True,timeout=15)
                    process.wait(timeout=15)
                except (subprocess.TimeoutExpired,OSError):pass
            # 即使 PowerShell 父进程先退出，也清理已登记、创建时间匹配的子进程。
            import psutil
            for child in reversed(self.owned):
                if child.is_running():
                    try:child.terminate()
                    except psutil.NoSuchProcess:pass
            _,alive=psutil.wait_procs(self.owned,timeout=5)
            for child in alive:
                try:child.kill()
                except psutil.NoSuchProcess:pass
            _,alive=psutil.wait_procs(alive,timeout=5)
            if alive:raise RuntimeError('Irodori 进程树仍未退出')
            deadline=time.monotonic()+20
            while port_open(8088) and time.monotonic()<deadline:time.sleep(.5)
            if port_open(8088):raise RuntimeError('Irodori 关闭后 :8088 未释放；停止后续生产')
        finally:
            self.process=None
            self.owned=[]
            if self.log:self.log.close();self.log=None

    def restart(self):self.stop();self.start()

def irodori_request(entry,seed,timeout,*,url=None,work=None,audio=None,prefix='irodori'):
    work = Path(work) if work is not None else WORK
    audio = Path(audio) if audio is not None else AUDIO
    url = (url or core.CONFIG['irodori_url']).rstrip('/')
    options = entry['irodori']
    body={'model':'irodori-tts','input':entry['input'],'voice':entry['speaker'],'response_format':'wav',
          'irodori':{**options, **irodori_routing(options, entry), 'seed':seed}}
    with requests.Session() as session:
        session.trust_env=False
        response=session.post(url+'/v1/audio/speech',json=body,timeout=timeout)
        response.raise_for_status();raw=response.content
    if not raw.startswith(b'RIFF'):raise ValueError('Irodori 未返回 WAV')
    name=prefix+'-'+core.safe_id(entry['id'])+'-'+hashlib.sha256(raw).hexdigest()[:20]+'.wav'
    destination=audio/name
    if not destination.exists():
        work.mkdir(parents=True, exist_ok=True)
        audio.mkdir(parents=True, exist_ok=True)
        source=work/(uuid.uuid4().hex+'.src.wav');converted=work/(uuid.uuid4().hex+'.wav')
        try:
            source.write_bytes(raw)
            core.run(['ffmpeg','-y','-v','error','-i',str(source),'-ar','48000','-ac','1',str(converted)],capture_output=True)
            os.replace(converted,destination)
        finally:
            source.unlink(missing_ok=True);converted.unlink(missing_ok=True)
    return {'file':name,'audio':media_url('audio',name),'seed':seed}
