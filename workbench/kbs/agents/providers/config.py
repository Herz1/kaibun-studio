"""Resolve production overrides into the same ordered routes for all callers."""
from kbs.sb import model

ROLES = ('outline','script','voicedir','direct')
PROVIDERS = ('claude-cli','anthropic-api','agy','gemini-api','openai-compat')
TRIO = {
    'outline': ('agy','gemini-api'),
    'script': ('agy','gemini-api'),
    'voicedir': ('agy','gemini-api'),
    'direct': ('claude-cli','anthropic-api','session','agy','gemini-api'),
}


def routes(selection):
    if selection=='trio':
        return TRIO
    if isinstance(selection,str) and selection.startswith('single:'):
        provider = selection.split(':',1)[1]
        if provider in PROVIDERS:
            return {role:(provider,'session') for role in ROLES}
    if isinstance(selection,dict) and set(selection)==set(ROLES):
        for chain in selection.values():
            if (not isinstance(chain,list) or not chain
                    or any(not isinstance(p,str) or p not in PROVIDERS for p in chain)
                    or len(set(chain))!=len(chain)):
                break
        else:
            return {role:(*selection[role],'session') for role in ROLES}
    raise ValueError('agents 须为 trio、single:<provider> 或四个角色各自的有序供应商列表')


def effective(root, board=None):
    selection = (board or {}).get('agents')
    if selection is None:
        selection = model.read(root/'kbs-agents.json','trio')
    return routes(selection)


def primary(root, board=None):
    return {role:chain[0] for role,chain in effective(root,board).items()}
