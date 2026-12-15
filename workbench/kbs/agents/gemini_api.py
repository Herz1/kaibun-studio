"""Generative Language API adapter. Keys enter requests only through a header."""
import os
from urllib.parse import quote

from .providers import structured
from .providers.http import post


def key():
    return os.environ.get('GEMINI_API_KEY') or os.environ.get('GOOGLE_API_KEY')


def configured_model():
    return os.environ.get('GEMINI_MODEL','').strip() or 'gemini-2.5-pro'


def invoke(stage,prompt,schema,*,shaped):
    credential = key()
    if not credential:
        raise ValueError('Gemini 直连未配置')
    generation = {}
    if shaped:
        generation = {'responseMimeType':'application/json',
                      'responseSchema':structured.wire_schema(schema,strict=False)}
        prompt = structured.prompt_for(stage,prompt)
    else:
        prompt = structured.plain_prompt(prompt,schema)
    payload = {'contents':[{'parts':[{'text':prompt}]}]}
    if generation:
        payload['generationConfig'] = generation
    name = quote(configured_model().removeprefix('models/'),safe='')
    data = post('https://generativelanguage.googleapis.com/v1beta/models/'+name+':generateContent',
                payload,{'x-goog-api-key':credential})
    try:
        parts = data['candidates'][0]['content']['parts']
        raw = ''.join(p.get('text','') for p in parts if not p.get('thought'))
    except (AttributeError,TypeError,IndexError,KeyError):
        raise ValueError('Gemini 未返回候选文本') from None
    value = structured.parse(raw)
    return structured.restore(schema,value) if shaped else value
