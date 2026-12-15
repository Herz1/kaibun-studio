"""无头 agy 作业的提交、等待、回执及一次修复。"""
import json
import os
import re
import subprocess
from pathlib import Path
from core import CONFIG, ROOT
from .contracts import validated,fenced
from kbs.pipeline import diagnostics,events

HTTP_STATUS=(r'(?:\b(?:http(?:/[\d.]+)?(?:\s+(?:error|status))?|(?:status(?:[ _-]?code)?|httpError)["\']?)'
             r'\s*[:=]?|"code"\s*:)\s*')
QUOTA=re.compile(HTTP_STATUS+r'429\b|resource_exhausted|\bquota (?:exceeded|exhausted)\b|'
                 r'exhausted your (?:quota|capacity)|no antigravity account with quota|rate limit',re.I)
TRANSIENT=re.compile(HTTP_STATUS+r'(?:5[0-9]{2}|5xx)\b|empty conversation id|'
                     r'network|econnreset|econnrefused|eai_again|enotfound|socket hang up|'
                     r'timed?\s*out|connection (?:closed|reset|refused)|fetch failed|'
                     r'\b(?:bad gateway|service unavailable|gateway timeout|internal server error)\b',re.I)
LOG_CONTEXT=re.compile(r'^\s*(?:exit \d+, status|at\s+|\[?(?:debug|info|trace)\b[\]: ]|'
                       r'log:|last:|Traceback \(most recent call last\)|Node\.js v\d+\b)',re.I)
JSON_FIELD=re.compile(r'^\s*"[^"\r\n]+"\s*:')
LOG_TEXT=re.compile(r'[^\W_]')


def failure_cause(detail):
    lines=[line for line in detail.splitlines() if not LOG_CONTEXT.match(line)]
    json_lines=list(lines)
    while json_lines and '}' not in json_lines[-1] and not LOG_TEXT.search(json_lines[-1]):
        json_lines.pop()
    tail='\n'.join(json_lines).rstrip(' \t\r\n,;)]')
    if tail.endswith('}'):
        decoder=json.JSONDecoder()
        for start in reversed([m.start() for m in re.finditer(r'\{',tail)]):
            try:
                _,end=decoder.raw_decode(tail,start)
            except json.JSONDecodeError:
                continue
            if end==len(tail):
                return tail[start:]
    meaningful=[line for line in lines if LOG_TEXT.search(line)]
    block=[]
    for line in reversed(meaningful[-5:]):
        block.append(line.strip())
        if not (line[:1].isspace() or JSON_FIELD.match(line)):
            break
    return '\n'.join(reversed(block))


class JobFailure(RuntimeError):
    def __init__(self, log):
        self.cause = failure_cause(log)
        super().__init__(self.cause)
        self.stderr = log


def transient(exc):
    detail=exc.cause if isinstance(exc,JobFailure) else failure_cause(str(exc))
    return not isinstance(exc,ValueError) and not QUOTA.search(detail) and (
        isinstance(exc, (subprocess.TimeoutExpired, ConnectionError, TimeoutError)) or bool(TRANSIENT.search(detail)))


def home():
    return Path(os.environ.get('KAIBUN_AGY_HOME') or CONFIG.get('agy_home') or ROOT/'tools/agy')


def configured_model(tier):
    # agy-run reads these profiles from lib.mjs. Reading the model here keeps
    # planning offline and avoids invoking the agent just to compare versions.
    path=home()/'lib.mjs'
    if path.is_file():
        config=path.read_text(encoding='utf-8')
        match=re.search(r'^\s*'+re.escape(tier)+r'\s*:\s*\{[^}\n]*\bmodel\s*:\s*["\']([^"\']+)', config, re.M)
        if match:
            return match[1]
    return tier


def command(script,*args):
    proc=subprocess.run(['node',str(home()/script),*map(str,args)],capture_output=True,
                        encoding='utf-8',errors='replace',timeout=7200,env=diagnostics.session_environment())
    if proc.returncode:
        detail='\n'.join(filter(None,(proc.stderr,proc.stdout))).strip()
        raise RuntimeError(f'{script} (exit {proc.returncode}) '+detail)
    return proc.stdout


def failure_log(folder):
    def tail(path):
        with path.open('rb') as stream:
            stream.seek(max(0,path.stat().st_size-20000))
            return stream.read().decode('utf-8',errors='replace')
    log=folder/'agy.log'
    main=tail(log) if log.is_file() else ''
    _,separator,last=main.rpartition('===== attempt ')
    if separator and (attempt:=re.match(r'(\d+)\b',last)):
        cli=folder/f'agy.cli.{attempt[1]}.log'
        main=last.partition('\n')[2]
    else:
        cli=max(folder.glob('agy.cli.*.log'),key=lambda p:p.stat().st_mtime_ns,default=None)
    return '\n'.join([tail(cli) if cli and cli.is_file() else '',main]).strip()


def job(folder,stage,tier,prompt,key,scope):
    path=folder/'runs'/f'{stage}-{key}.md'
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(prompt,encoding='utf-8')
    launched=command('agy-run.mjs',tier,path,'--cwd',path.parent,'--name',stage+'-'+key[:12],'--detach')
    match=re.search(r'launched agy job ([a-zA-Z0-9_-]+)',launched)
    if not match:
        raise RuntimeError('agy 未返回作业编号 '+launched.strip())
    identity=match[1]
    run=home()/'data/runs'/identity
    verdict='fail'
    try:
        try:
            command('jobs.mjs','wait',identity)
        except RuntimeError as exc:
            log=failure_log(run)
            if log:
                raise JobFailure(log) from exc
            raise
        last=run/'last.md'
        if not last.is_file() or not last.stat().st_size:
            log=failure_log(run)
            if log:
                failure=JobFailure(log)
                if transient(failure) or QUOTA.search(failure.cause):
                    raise failure
            raise ValueError('agy 没有输出')
        result=validated(stage,fenced(last.read_text('utf-8-sig')))
        verdict='pass'
        return result
    finally:
        try:
            command('jobs.mjs','ack',identity,verdict,'kbs runtime')
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            msg=diagnostics.record(folder,'voicedir' if stage=='voice' else stage,scope,exc)
            events.emit(folder,scope,stage,'warning',msg,'gemini')


def call(folder,stage,tier,prompt,key,scope=None):
    from .providers import runtime
    return runtime.complete_provider(folder,'agy',stage,prompt,scope or {},key,tier=tier)
