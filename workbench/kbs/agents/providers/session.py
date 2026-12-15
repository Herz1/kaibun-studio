"""Role-aware human handoff stored in the existing session queue."""
from kbs.pipeline import diagnostics,events
from kbs.sb import model
from .. import contracts
from . import config


def path_for(folder,task):
    return folder/'claude-queue'/(model.safe_id(task)+'.json')


def queue(folder):
    return [row for path in sorted((folder/'claude-queue').glob('*.json'))
            if (row:=model.read(path)) and row['status']=='waiting-claude']


def delegated(folder,stage,row):
    chain = config.effective(folder.parent.parent,model.read(folder/'storyboard.json'))[contracts.role_for(stage)]
    after_session = chain[chain.index('session')+1:] if 'session' in chain else ()
    if row.get('status')=='delegate' and any(p in ('agy','gemini-api') for p in after_session):
        return after_session
    return ()


def answer(folder,task,value):
    path = path_for(folder,task)
    with model.guard(folder):
        row = model.read(path)
        if not row or row['status']!='waiting-claude':
            raise ValueError('任务未在等待')
        stage = row.get('stage','direct')
        if value=={'delegate':'gemini'}:
            if not delegated(folder,stage,{**row,'status':'delegate'}):
                raise ValueError('当前供应商配置不允许转交 Gemini')
            row['status'] = 'delegate'
        else:
            diagnostics.check_provider_output(value)
            row.update(answer=contracts.validated(stage,value),status='answered')
        model.write(path,row)
        events.emit(folder,row['scope'],contracts.role_for(stage),row['status'],'会话交回 '+task,'human')
        return row


def enqueue(folder,stage,scope,key,prompt):
    path = path_for(folder,key)
    with model.guard(folder):
        if path.exists():
            return
        role = contracts.role_for(stage)
        row = dict(id=key,scope=scope,stage=stage,status='waiting-claude',prompt=prompt)
        if not scope.get('ticket') and scope.get('scene') not in (None,'production'):
            from kbs import router
            ticket = router.initial(folder,role+' 等待人工会话',scope,'rule')
            router.save(folder,ticket,'waiting-claude',taskId=key,assignee=stage,intent='会话队列',
                        route=dict(via='claude-queue',matched=[role]),note='等待人工会话')
            row['trackingTicket'] = ticket['id']
        model.write(path,row)
