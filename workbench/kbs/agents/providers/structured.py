"""Translate JSON Schema to the supported wire subsets and restore domain JSON."""
import json

from .. import contracts


def parse(raw):
    if not isinstance(raw,str):
        raise ValueError('供应商未返回 JSON 文本')
    raw = raw.strip()
    return contracts.fenced(raw) if raw.startswith('```') else json.loads(raw)


def wire_schema(spec, *, strict):
    if 'anyOf' in spec:
        alternatives = spec['anyOf']
        if not strict and len(alternatives)==2 and {'type':'null'} in alternatives:
            return {**wire_schema(next(s for s in alternatives if s!={'type':'null'}),strict=False),'nullable':True}
        return {'anyOf':[wire_schema(s,strict=strict) for s in alternatives]}
    shape = {k:spec[k] for k in ('type','enum') if k in spec}
    if 'enum' in shape:
        shape.setdefault('type','string')
    if shape.get('type')=='object':
        required = spec.get('required',[])
        properties = {}
        for name,child in spec['properties'].items():
            field = name if child else 'valueJson'
            value = wire_schema(child,strict=strict) if child else {'type':'string'}
            if strict and name not in required:
                if 'anyOf' in value:
                    if {'type':'null'} not in value['anyOf']:
                        value['anyOf'].append({'type':'null'})
                else:
                    value = {'anyOf':[value,{'type':'null'}]}
            properties[field] = value
        shape.update(properties=properties,required=list(properties) if strict else required)
        if strict:
            shape['additionalProperties'] = False
    if shape.get('type')=='array':
        shape['items'] = wire_schema(spec['items'],strict=strict)
    return shape


def prompt_for(stage, prompt):
    if stage!='direct':
        return prompt
    return (prompt+'\n\n结构化响应的字段名为 valueJson。对 set 操作，请把原 value 编码为 JSON 字符串'
            '（例如数字 1.2 写成 "1.2"，对象和字符串也用 JSON 编码）。unset 操作留空或用 null。')


def restore(spec, value):
    if 'anyOf' in spec:
        kind = {dict:'object',list:'array',str:'string',type(None):'null'}.get(type(value))
        child = next((s for s in spec['anyOf'] if s.get('type')==kind),None)
        return restore(child,value) if child else value
    if isinstance(value,list) and spec.get('type')=='array':
        return [restore(spec['items'],item) for item in value]
    if not isinstance(value,dict) or spec.get('type')!='object':
        return value
    properties = spec['properties']
    restored = dict(value)
    for name,child in properties.items():
        if not child and 'valueJson' in restored:
            encoded = restored.pop('valueJson')
            if encoded is not None:
                try:
                    restored[name] = json.loads(encoded)
                except (ValueError,TypeError):
                    # Keep the unknown field so this op is rejected independently.
                    restored['valueJson'] = encoded
        elif name in restored:
            item = restored[name]
            permits_null = {'type':'null'} in child.get('anyOf',[])
            if item is None and child and name not in spec.get('required',[]) and not permits_null:
                del restored[name]
            else:
                restored[name] = restore(child,item)
    return restored


def plain_prompt(prompt, schema):
    return (prompt+'\n\n只输出一个 JSON 对象，按此 JSON Schema 填写。\n'
            +json.dumps(schema,ensure_ascii=False,separators=(',',':')))
