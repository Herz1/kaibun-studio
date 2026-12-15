"""gws prod 的命令行入口。生产和工单任务在前台工作。"""
import argparse
import json
import sys
from pathlib import Path
from core import ROOT
from . import api,assets,creative,router
from .sb import model,compile,patch,history
from .pipeline import runner,workflow,control,diagnostics
from .agents import contracts,render
from .agents.providers import session


def window(value):
    return value if value=='after-scene' else float(value)


def agent_selection(value):
    if value.lstrip().startswith('{'):
        return json.loads(value)
    return value


def main(argv=None,root=ROOT):
    parser=argparse.ArgumentParser(prog='gws.py prod')
    parser.add_argument('--root',type=Path,default=root,help='使用独立的制作目录')
    commands=parser.add_subparsers(dest='command',required=True)
    commands.add_parser('assets-index')
    commands.add_parser('requests').add_argument('--open',action='store_true')
    for name in ('new','import','clone','status','resolve','patch','run','compile','rollback','cancel','ticket','tickets',
                 'claude-queue','claude-answer','approve','export','agents','verify-history'):
        sub=commands.add_parser(name)
        sub.add_argument('id',nargs='?' if name in ('new','agents') else None)
        if name=='new':
            sub.add_argument('--idea')
            sub.add_argument('--cast',nargs='*',default=[])
            sub.add_argument('--tone',default='')
            sub.add_argument('--style',default='')
            sub.add_argument('--length',choices=('short','medium','long'),default='short')
            sub.add_argument('--mode',choices=('manual','semi','auto'),default='semi')
            sub.add_argument('--voice-engine',dest='voiceEngine',choices=('fish','irodori'),default=argparse.SUPPRESS)
            sub.add_argument('--silence-window',dest='silenceWindow',type=window,default=90)
            sub.add_argument('--claude-calls',type=int)
            sub.add_argument('--agents',help='trio, single:<provider> or a JSON role map')
            sub.add_argument('--revision-of',dest='revisionOf')
            sub.add_argument('--no-reuse',action='store_true')
            creative.arguments(sub)
        if name=='agents':
            sub.add_argument('--set',dest='agent_override',help='Set a production override or use inherit')
        if name=='import':
            source=sub.add_mutually_exclusive_group(required=True)
            for kind in ('markup','bilingual','project'):
                source.add_argument('--'+kind)
            sub.add_argument('--revision-of',dest='revisionOf')
            sub.add_argument('--no-reuse',action='store_true')
        if name=='clone':
            sub.add_argument('--from',dest='source',required=True,help='来源分镜作品 ID')
            sub.add_argument('--no-reuse',action='store_true')
        if name=='resolve':
            sub.add_argument('ticket',nargs='?')
            sub.add_argument('action',nargs='?',choices=('accept','reject','route','reply','promote','dismiss'))
            sub.add_argument('--assignee')
            sub.add_argument('--text')
        if name in ('ticket','resolve','run','approve'):
            sub.add_argument('--scene',required=name in ('ticket','approve'))
        if name in ('ticket','resolve'):
            sub.add_argument('--beat')
        if name=='ticket':
            sub.add_argument('text')
            sub.add_argument('--page',type=int)
            sub.add_argument('--t',type=float)
            sub.add_argument('--range',nargs=2)
        if name=='tickets':
            sub.add_argument('--open',action='store_true')
            sub.add_argument('--notes',action='store_true')
        if name=='patch':
            sub.add_argument('patch',type=Path)
            sub.add_argument('--preview',action='store_true')
        if name=='run':
            sub.add_argument('--beats',nargs='+')
            sub.add_argument('--stages',nargs='+')
            sub.add_argument('--engine',choices=('fake','irodori','fish'))
            sub.add_argument('--dry-run',action='store_true')
            sub.add_argument('--no-reuse',action='store_true')
        if name in ('export','run'):
            sub.add_argument('--force',action='store_true')
        if name=='cancel':
            sub.add_argument('--run')
        if name=='rollback':
            sub.add_argument('revision')
        if name=='claude-answer':
            sub.add_argument('task')
            sub.add_argument('answer',type=Path)
    a=parser.parse_args(argv)
    try:
        out=execute(a,Path(a.root))
        print(json.dumps(out,ensure_ascii=False,indent=2))
        if a.command=='verify-history':
            return 0 if out['ok'] else 1
        return 2 if a.command in ('new','run') and (out.get('blocked') or out.get('failed')) else 0
    except (ValueError,KeyError,OSError,RuntimeError,TypeError) as exc:
        print(diagnostics.redact(str(exc)),file=sys.stderr)
        return 1


def execute(a,root):
    cmd=a.command
    if cmd=='assets-index':
        return {'count':len(assets.manifest(root))}
    if cmd=='requests':
        return assets.requests(root,a.open)
    if cmd=='agents':
        folder=api.load_folder(a.id,root) if a.id else None
        if a.agent_override is not None:
            if folder is None:
                raise ValueError('--set 需要作品 ID')
            return api.set_agents(folder,agent_selection(a.agent_override),root)
        return api.availability(folder,root)
    if cmd=='new':
        args=vars(a).copy()
        if a.agents is not None:
            args['agents']=agent_selection(a.agents)
        if a.claude_calls is not None:
            args['budget']={'claudeCalls':a.claude_calls}
        folder=workflow.create(root,args)
        return runner.summary(folder) if a.mode=='manual' or a.source=='owned_draft' else runner.run(folder)
    if cmd=='import':
        kind=next(k for k in ('markup','bilingual','project') if getattr(a,k))
        return api.import_production(a.id,kind,path=getattr(a,kind),root=root,
                                     revision_of=a.revisionOf,voice_reuse=False if a.no_reuse else None)
    if cmd=='clone':
        return api.clone_production(a.source,a.id,voice_reuse=False if a.no_reuse else None,root=root)
    folder=api.load_folder(a.id,root)
    if cmd=='verify-history':
        return history.verify(folder)
    if cmd=='compile':
        p=compile.publish(folder)
        return {'projectId':p['id'],'scenes':len(p['scenes'])}
    if cmd=='run':
        return runner.run(folder,{'scene':a.scene,'beats':a.beats},a.stages,a.engine,force=a.force,dry_run=a.dry_run,
                          reuse=not a.no_reuse)
    if cmd=='patch':
        return (patch.preview_patch if a.preview else patch.apply_patch)(folder,model.read(a.patch))
    if cmd=='status':
        return runner.summary(folder)
    if cmd=='rollback':
        return patch.rollback(folder,a.revision)
    if cmd=='cancel':
        return control.cancel(folder,a.run)
    if cmd=='tickets':
        return router.tickets(folder,a.open,notes=a.notes)
    if cmd=='ticket':
        scope={k:getattr(a,k) for k in ('scene','beat','page','t','range') if getattr(a,k) is not None}
        return router.submit(folder,a.text,scope,wait=True)
    if cmd=='approve':
        return api.request('POST','approve',vars(a),root)
    if cmd=='export':
        return render.export(folder,a.force)
    if cmd=='claude-queue':
        return session.queue(folder)
    if cmd=='claude-answer':
        row=session.answer(folder,a.task,model.read(a.answer))
        if row['scope'].get('ticket'):
            return router.work(folder,row['scope']['ticket'],wait=True)
        if row['scope'].get('beats'):
            role=contracts.role_for(row.get('stage','direct'))
            runner.run(folder,row['scope'],[role,'voice','align','preview','mix'])
            return workflow.finish(folder)
        return runner.run(folder)
    if a.ticket:
        return router.resolve(folder,a.ticket,a.action,a.assignee,a.text,wait=True)
    out=model.read(folder/'resolved.json')[a.scene]
    return out[a.beat] if a.beat else out


if __name__=='__main__':
    raise SystemExit(main())
