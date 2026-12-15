"""Local Japanese transcription gate; audio never leaves this computer."""
import sys
import os
import json
import difflib
import re
import threading,gc
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from core import WORK, contained
os.environ['HF_HUB_DISABLE_XET']='1'
os.environ['NO_PROXY']='127.0.0.1,localhost'


def _configure_cuda_dlls():
    global torch_dlls
    if os.name != 'nt' or globals().get('torch_dlls') is not None:
        return
    # CTranslate2 needs cuBLAS/cuDNN from the active torch installation.
    try:
        from pathlib import Path
        import torch
        torch_lib = Path(torch.__file__).parent/'lib'
        if torch_lib.is_dir():
            torch_dlls = os.add_dll_directory(str(torch_lib))
            os.environ['PATH'] = str(torch_lib) + os.pathsep + os.environ.get('PATH', '')
    except (ImportError, OSError):
        pass


if __name__ == '__main__' and os.environ.get('SC_QA_DEVICE', 'cuda') == 'cuda':
    _configure_cuda_dlls()

from speech_qa_checks import (check_audio, whisper_model, comparison_numbers, reading_source,
                              QA_VERSION, reader, lock, kana)

device=os.environ.get('SC_QA_DEVICE','cuda')


def load_model(which, *, offline=False):
    if which == 'cuda':
        _configure_cuda_dlls()
    return whisper_model(which, WORK/'speech-qa-models', offline=offline)


class Handler(BaseHTTPRequestHandler):
 def log_message(self,*args):pass
 def do_GET(self):self.reply({'ready':True,'model':'faster-whisper-small-ja-'+device,'device':device,'qaVersion':QA_VERSION,'cpuThreads':4,'numberKana':True})
 def reply(self,value,code=200):
  raw=json.dumps(value,ensure_ascii=False).encode();self.send_response(code);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
 def do_POST(self):
  global model,device
  try:
   body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
   if self.path=='/device':
    requested=body.get('device','cpu')
    if requested not in ('cpu','cuda'):raise ValueError('invalid device')
    with lock:
     if requested!=device:
      model.model.unload_model();model=None;gc.collect();device=requested;model=load_model(device)
    self.reply({'ready':True,'device':device});return
   if self.path=='/reading':
    expected=re.sub(r'\s+','',comparison_numbers(reading_source(body['text'].replace('果穗','果穂'))));self.reply({'reading':''.join(p['hira'] for p in reader.convert(expected))});return
   path=contained(WORK/'audio',body['name'])
   self.reply(check_audio(path, body, model, analyze=self.path=='/analyze'))
  except Exception as e:
   import traceback;traceback.print_exc();sys.stderr.flush();self.reply({'error':str(e)},500)
if __name__ == '__main__':
    model = load_model(device)
    print('Japanese speech QA ready on 7864', flush=True)
    ThreadingHTTPServer(('127.0.0.1', 7864), Handler).serve_forever()
