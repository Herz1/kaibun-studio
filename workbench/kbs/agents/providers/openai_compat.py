"""Chat Completions adapter for OpenAI-compatible hosts."""
import os
from urllib.parse import urlsplit

from . import http,structured


def endpoint():
    base = os.environ.get('OPENAI_BASE_URL','https://api.openai.com/v1').strip().rstrip('/')
    parsed = urlsplit(base)
    if (parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username is not None or parsed.port==0
            or parsed.query or parsed.fragment):
        raise ValueError('OPENAI_BASE_URL 须为不含账号或查询参数的 HTTP(S) 地址')
    return base if parsed.path.endswith('/chat/completions') else base+'/chat/completions'


def model():
    return os.environ.get('OPENAI_MODEL','').strip()


def invoke(stage,prompt,schema,*,shaped):
    body = {'model':model(),'messages':[]}
    if shaped:
        body['response_format'] = {'type':'json_schema','json_schema':{
            'name':stage,'strict':True,'schema':structured.wire_schema(schema,strict=True)}}
        prompt = structured.prompt_for(stage,prompt)
    else:
        prompt = structured.plain_prompt(prompt,schema)
    body['messages'].append({'role':'user','content':prompt})
    data = http.post(endpoint(),body,{'Authorization':' '.join(('Bearer', os.environ['OPENAI_API_KEY']))})
    try:
        raw = data['choices'][0]['message']['content']
    except (TypeError,IndexError,KeyError):
        raise ValueError('Chat Completions 未返回 message.content') from None
    value = structured.parse(raw)
    return structured.restore(schema,value) if shaped else value
