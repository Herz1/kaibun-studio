"""Execute one configured route and validate the original role contract."""
import os
import shutil
import subprocess

from kbs.pipeline import channels,control,diagnostics,events
from kbs.sb import model
from .. import claude_director,contracts,gemini_agy,gemini_api,retry
from . import budget,config,http,openai_compat,session,structured


ACTORS = {'claude-cli':'claude','anthropic-api':'claude','agy':'gemini',
          'gemini-api':'gemini','openai-compat':'openai','session':'session'}
CHANNELS = {'claude-cli':'llm-claude','anthropic-api':'llm-claude','agy':'llm-gemini',
            'gemini-api':'llm-gemini','openai-compat':'llm-openai'}


class Completion(dict):
    def __init__(self,value,provider):
        super().__init__(value)
        self.provider = provider


def availability(provider):
    if provider=='claude-cli':
        return (True,'Claude CLI found') if claude_director.discover() else (False,'Claude CLI missing')
    if provider=='agy':
        found = all((gemini_agy.home()/name).is_file() for name in ('agy-run.mjs','jobs.mjs'))
        if not found:
            return False,'agy-run.mjs or jobs.mjs missing'
        return (True,'Node and agy scripts found') if shutil.which('node') else (False,'Node missing from PATH')
    names = {'anthropic-api':('ANTHROPIC_API_KEY',),'gemini-api':('GEMINI_API_KEY','GOOGLE_API_KEY'),
             'openai-compat':('OPENAI_API_KEY',)}[provider]
    present = next((name for name in names if os.environ.get(name)),None)
    if not present:
        return False,' or '.join(names)+' missing'
    if provider=='openai-compat':
        if not openai_compat.model():
            return False,'OPENAI_MODEL missing'
        try:
            openai_compat.endpoint()
        except ValueError:
            return False,'OPENAI_BASE_URL invalid'
        return True,present+' and OPENAI_MODEL present'
    return True,present+' present'


def table(folder=None):
    rows = {}
    for provider in config.PROVIDERS:
        available,reason = availability(provider)
        rows[provider] = dict(available=available,reason=reason,
                              remaining=budget.remaining(folder,provider) if folder else None)
    return rows


def configured_model(provider,stage,scope):
    if provider=='claude-cli':
        return claude_director.CLI_MODEL
    if provider=='anthropic-api':
        return claude_director.MESSAGES_MODEL
    if provider=='agy':
        tier = 'write' if stage=='direct' else contracts.tier_for(stage,scope)
        return gemini_agy.configured_model(tier)
    if provider=='gemini-api':
        return gemini_api.configured_model()
    try:
        endpoint = openai_compat.endpoint()
    except ValueError:
        endpoint = None
    return openai_compat.model(),endpoint


def journal(folder,stage,scope,provider,status,message):
    message = diagnostics.redact(message)
    events.emit(folder,scope,contracts.role_for(stage),status,message,provider)
    if stage=='direct' and scope.get('ticket'):
        from kbs import router
        with model.guard(folder):
            row=model.select(router.tickets(folder),scope['ticket'])
            router.save(folder,row,row['status'],note=message,directorRoute=[*row.get('directorRoute',[]),message])


def complete_provider(folder,provider,stage,prompt,scope,key,*,tier=None):
    """Use the same budget, validator and retry policy for every role."""
    schema = contracts.schema(stage)
    role = contracts.role_for(stage)
    tier = tier or ('write' if provider=='agy' and stage=='direct' else contracts.tier_for(stage,scope))
    if provider=='agy' and stage=='direct':
        prompt = '不要运行任何命令，不要读写文件。所需信息全部在下文。\n\n'+prompt
    if provider=='agy':
        prompt = structured.plain_prompt(prompt,schema)
    repaired = False
    shaped = True

    def failed(exc):
        if isinstance(exc,budget.Exhausted):
            return str(exc)
        return diagnostics.record(folder,role,scope,exc)

    def invoke():
        with budget.reserve(folder,provider,key,tier) as usage:
            if provider=='agy':
                value = gemini_agy.job(folder,stage,tier,prompt,key,scope)
            elif provider=='claude-cli':
                exe = claude_director.discover()
                if not exe:
                    raise FileNotFoundError('Claude CLI missing')
                (folder/'runs'/f'{stage}-{key}.md').write_text(prompt,encoding='utf-8')
                value,cost = claude_director.cli(exe,prompt,folder/'runs',stage,schema)
                if type(cost) in (int,float):
                    usage['total_cost_usd'] = cost
            elif provider=='anthropic-api':
                value,_ = claude_director.messages(prompt,stage,schema)
            elif provider=='gemini-api':
                value = gemini_api.invoke(stage,prompt,schema,shaped=shaped)
            else:
                value = openai_compat.invoke(stage,prompt,schema,shaped=shaped)
            value = contracts.validated(stage,value)
            diagnostics.check_provider_output(value)
            return value

    def repair():
        nonlocal prompt,repaired,shaped
        try:
            return invoke()
        except (ValueError,RuntimeError) as exc:
            rejected = http.rejected_schema(exc)
            can_repair = provider in ('agy','anthropic-api','gemini-api','openai-compat')
            if repaired or not can_repair or not (isinstance(exc,ValueError) or rejected):
                raise
            failed(exc)
            repaired = True
            if provider in ('gemini-api','openai-compat'):
                shaped = False
            prompt += '\n\n上次输出未通过校验，请重新输出完整 JSON。\n'+diagnostics.message(exc)
        control.checkpoint()
        return invoke()

    def transient(exc):
        if provider=='agy':
            return gemini_agy.transient(exc)
        if provider=='claude-cli':
            return isinstance(exc,subprocess.TimeoutExpired) or isinstance(exc,claude_director.CLIError) and exc.retryable
        return http.transient(exc)

    prompt = diagnostics.redact(prompt)
    with channels.acquire(folder.parent.parent,CHANNELS[provider]):
        value = retry.call(repair,transient,failed,lambda msg:journal(folder,stage,scope,provider,'retry',msg))
    journal(folder,stage,scope,provider,'done',provider+' 完成')
    return Completion(value,provider)


def route(folder,stage):
    return config.effective(folder.parent.parent,model.read(folder/'storyboard.json'))[contracts.role_for(stage)]


def complete(folder,stage,prompt,key,scope,chain=None):
    chain = chain or route(folder,stage)
    task = model.read(session.path_for(folder,key))
    if task:
        if task['status']=='answered':
            return Completion(contracts.validated(stage,task['answer']),'session')
        chain = session.delegated(folder,stage,task)
        if not chain:
            raise contracts.Waiting(key)
        journal(folder,stage,scope,'session','fallback','第 4 级 · 规则与 Gemini')
    errors = []
    for provider in chain:
        if provider=='session':
            session.enqueue(folder,stage,scope,key,diagnostics.redact(prompt))
            journal(folder,stage,scope,'session','waiting-claude','等待人工会话 '+key)
            raise contracts.Waiting(key)
        found,reason = availability(provider)
        if not found:
            errors.append(reason)
            journal(folder,stage,scope,provider,'fallback',reason)
            continue
        try:
            return complete_provider(folder,provider,stage,prompt,scope,key)
        except control.Cancelled:
            raise
        except (ValueError,RuntimeError,OSError,subprocess.SubprocessError,KeyError,TypeError) as exc:
            message = diagnostics.message(exc)
            errors.append(message)
            journal(folder,stage,scope,provider,'fallback',provider+' '+message)
    raise RuntimeError('; '.join(errors) or '没有可运行的供应商')
