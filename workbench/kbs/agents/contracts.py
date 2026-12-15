"""角色输出契约与内容寻址缓存。"""
import json
import re
import uuid
from hashlib import sha256
from pathlib import Path
from kbs.sb import model
from kbs.pipeline import graph, events, diagnostics


def schema(stage):
    result=model.read(Path(__file__).with_name('schemas')/(stage+'.json'))
    if stage=='script':
        def inline(spec):
            if '$ref' in spec:
                return inline(model.SCHEMA['$defs'][spec['$ref'].rsplit('/',1)[1]])
            if 'properties' in spec:
                return {**spec,'properties':{k:inline(v) for k,v in spec['properties'].items()}}
            if 'items' in spec:
                return {**spec,'items':inline(spec['items'])}
            return spec
        defs=model.SCHEMA['$defs']
        result['properties']['lore']=inline(defs['scene_lore'])
        result['properties']['beats']['items']['properties']['lore']=inline(defs['beat_lore'])
    return result


def legacy_version(stage):
    from . import prompts
    prompt_hash=sha256(prompts.template_path(stage).read_bytes()).hexdigest()
    return graph.digest(prompt_hash,schema(stage))


def tier_for(stage,scope):
    return {'outline':'write','script':'write','voice':'write' if scope.get('ticket') else 'create','direct':'opus'}[stage]


def role_for(stage):
    return 'voicedir' if stage=='voice' else stage


def version(stage,scope=None,*,template_version=None,chain=None):
    from .providers import config,runtime
    scope = scope or {}
    default = config.TRIO[role_for(stage)]
    chain = chain or default
    models = [runtime.configured_model(p,stage,scope) for p in chain if p!='session']
    parts = [template_version or legacy_version(stage),tier_for(stage,scope),models]
    if chain==default and models[-1]=='gemini-2.5-pro':
        # Preserve the shipped trio completion versions on existing productions.
        models.pop()
    else:
        parts.append(chain)
    return graph.digest(*parts)


def validated(stage, data):
    contract=schema(stage)
    if stage=='direct':
        fields=contract['properties']
        # The provider still receives the full contract. Process malformed ops locally
        # alongside valid ones whenever the response envelope can be read.
        contract={**contract,'properties':{**fields,'ops':{**fields['ops'],'items':{}}}}
    model.check(data,contract,stage)
    return data


def validate_direct_op(op,spec):
    model.check(op,spec,'direct/ops')
    if op['op']=='set' and 'value' not in op:
        raise ValueError('set 缺少 value')
    if not op['reason'].strip():
        raise ValueError('分镜操作须说明理由')


def fenced(raw):
    match=re.search(r'^[ \t]*```json[ \t]*\r?\n(.*?)^\s*```[ \t]*$',raw,re.M|re.S|re.I)
    if not match:
        raise ValueError('缺少 JSON 代码块')
    return json.loads(match[1])


class Waiting(Exception):
    def __init__(self,task):
        super().__init__('等待人工会话 '+task)
        self.task=task


def ask(folder,stage,prompt,scope,*,force=False,resume=None,input_key=None,chain=None):
    from .providers import runtime
    chain = chain or runtime.route(folder,stage)
    tier=tier_for(stage,scope)
    key=(None if force else resume) or graph.digest(stage,tier,version(stage,scope,chain=chain),input_key,prompt,
                                                     uuid.uuid4().hex if force else None)
    cache=folder/'agents'/stage/(key+'.json')
    cache.parent.mkdir(parents=True,exist_ok=True)
    with model.mutex(cache.with_suffix('.lock')):
        result=model.read(cache)
        if result is None:
            result=runtime.complete(folder,stage,prompt,key,scope,chain)
            provider=getattr(result,'provider',chain[0])
            diagnostics.check_provider_output(result)
            model.write(cache,dict(provider=provider,response=validated(stage,result)))
            return result
        events.emit(folder,scope,role_for(stage),'cached','命中角色输入哈希')
        if 'response' not in result:
            return validated(stage,result)
        value=validated(stage,result['response'])
        diagnostics.check_provider_output(value)
        return runtime.Completion(value,result['provider'])
