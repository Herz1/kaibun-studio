"""Claude CLI and Anthropic Messages structured-output adapters."""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from core import CONFIG
from kbs.pipeline import diagnostics
from . import contracts,gemini_api

CLI_MODEL = 'opus'
MESSAGES_MODEL = 'claude-opus-5-5'


class CLIError(RuntimeError):
    def __init__(self, result, detail):
        output='\n'.join(filter(None,(result.stderr,result.stdout)))
        self.stdout,self.stderr=result.stdout,result.stderr
        validation=re.search(r'\bschema\b|\bvalidation\b|invalid (?:json|structured output)',detail,re.I)
        usage=any(re.search(r"\b(?:(?:usage|rate)[ -]limit|hit (?:your|the) limit|"
                            r"limit (?:reached|exceeded)|exceeded (?:your |the )?(?:usage|rate) limit)\b",
                            line,re.I) for line in detail.splitlines()
                  if not re.match(r'^\s*usage:',line,re.I))
        self.retryable=bool(result.returncode and not (validation or usage))
        label='usage limit' if usage else 'Claude CLI'
        super().__init__(f'{label} (exit {result.returncode}): '+(detail.strip() or output.strip() or '没有输出'))


def discover():
    override=os.environ.get('KAIBUN_CLAUDE_CLI') or CONFIG.get('claude_cli')
    if override:
        return Path(override) if Path(override).is_file() else None
    base=os.environ.get('KAIBUN_CLAUDE_DATA') or CONFIG.get('claude_data')
    if base:
        paths=Path(os.path.expandvars(base)).glob('claude_*/claude-code/*/*/claude.exe')
        discovered=max((p for p in paths if p.is_file()),
                       key=lambda p:tuple(map(int,re.findall(r'\d+',p.parents[1].name))),default=None)
        if discovered:
            return discovered
    binary=shutil.which('claude')
    return Path(binary) if binary else None


def cli(exe,prompt,cwd,stage='direct',schema=None):
    args=[str(exe),'-p',prompt,'--model',CLI_MODEL,'--output-format','json','--json-schema',
          json.dumps(schema or contracts.schema(stage),separators=(',',':')),'--tools','','--max-turns','1']
    # 超出 Windows 命令行长度时，-p 从标准输入接收相同的完整提示词。
    stdin=None
    if len(subprocess.list2cmdline(args))>30000:
        del args[2]
        stdin=prompt
    result=subprocess.run(args,cwd=cwd,input=stdin,capture_output=True,encoding='utf-8',errors='replace',
                          timeout=1800,env=diagnostics.session_environment())
    if result.returncode:
        output=result.stdout
        try:
            raw=json.loads(output)
            if isinstance(raw,dict):
                output=str(raw.get('result') or raw.get('errors') or raw.get('message') or '')
        except (ValueError,TypeError):
            pass
        raise CLIError(result,'\n'.join(filter(None,(result.stderr,output))))
    try:
        raw=json.loads(result.stdout)
        if not isinstance(raw,dict):
            raise ValueError('Claude 输出须为对象')
        if raw.get('is_error'):
            raise CLIError(result,str(raw.get('result') or raw.get('errors') or raw))
        value=raw.get('structured_output',raw.get('result'))
        return contracts.validated(stage,json.loads(value) if isinstance(value,str) else value),raw.get('total_cost_usd')
    except ValueError as exc:
        exc.stdout,exc.stderr=result.stdout,result.stderr
        raise


def messages(prompt,stage='direct',schema=None):
    data=gemini_api.post('https://api.anthropic.com/v1/messages',
              dict(model=MESSAGES_MODEL,max_tokens=8192,messages=[dict(role='user',content=prompt)],
                   tools=[dict(name=stage,description='提交结构化结果',input_schema=schema or contracts.schema(stage))],
                   tool_choice=dict(type='tool',name=stage)),
              {'x-api-key':os.environ['ANTHROPIC_API_KEY'],'anthropic-version':'2023-06-01'})
    content=data.get('content') if isinstance(data,dict) else None
    if not isinstance(content,list):
        raise ValueError('Anthropic 未返回工具调用')
    value=next((p.get('input') for p in content if isinstance(p,dict)
                and p.get('type')=='tool_use' and p.get('name',stage)==stage),None)
    return contracts.validated(stage,value),None


def remaining(folder):
    from .providers.budget import remaining
    return remaining(folder,'claude-cli')


def queue(folder):
    from .providers.session import queue
    return queue(folder)


def answer(folder,task,value):
    from .providers.session import answer
    return answer(folder,task,value)


def call(folder,prompt,key,scope):
    from .providers.runtime import complete
    return complete(folder,'direct',prompt,key,scope)
