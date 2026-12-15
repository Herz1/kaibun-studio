"""同机所有 CLI 和服务线程共享的通道槽位。"""
from contextlib import contextmanager, ExitStack
from pathlib import Path
import subprocess
import time
from filelock import FileLock, Timeout

SLOTS={'tts-fish':1,'tts-irodori':1,'qa-whisper':1,'render':1,'llm-gemini':2,'llm-claude':1,'llm-openai':1}
HEAVY={'tts-irodori':(12*1024,3500),'qa-whisper':(512,0),'render':(1024,512)}


def available(name):
    from gws import _memory
    ram,gpu=HEAVY.get(name,(0,0))
    free=_memory()['availableBytes']
    if ram and (free is None or free < ram*1024**2):
        return '等待可用内存'
    if gpu:
        try:
            result=subprocess.check_output(['nvidia-smi','--query-gpu=memory.free','--format=csv,noheader,nounits'],
                                           timeout=5,stderr=subprocess.DEVNULL,text=True)
            if int(result.splitlines()[0])<gpu:
                return '等待可用显存'
        except (OSError,ValueError,subprocess.SubprocessError,IndexError):
            return '等待显存检测'
    return ''


@contextmanager
def acquire(root,name,notify=lambda msg:None,probe=available,interval=.5):
    folder=Path(root)/'work'/'kbs-channels'
    folder.mkdir(parents=True,exist_ok=True)
    previous=None
    from .control import checkpoint
    while True:
        checkpoint()
        reason='等待 '+name+' 通道'
        for slot in range(SLOTS[name]):
            with ExitStack() as stack:
                try:
                    stack.enter_context(FileLock(str(folder/f'{name}-{slot}.lock'),timeout=0))
                    if name in HEAVY:
                        stack.enter_context(FileLock(str(folder/'exclusive.lock'),timeout=0))
                except Timeout:
                    continue
                reason=probe(name)
                if reason:
                    break
                yield
                return
        if previous!=reason:
            notify(reason)
            previous=reason
        time.sleep(interval)
