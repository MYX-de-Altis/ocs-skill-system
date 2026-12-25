"""Preview or commit one local batch. Caller must obtain the user's approval via the host."""
import os, sys, argparse, subprocess, json
from pathlib import Path
from ocs import CORE, read, emit, need, sha, signature, session, wire, current, check_answer
from vsav import match, engine_flags

def call(args):
    cmd=[sys.executable,'-B',str(CORE/'vassal/turn.py')]+[str(x) for x in args]
    cp=subprocess.run(cmd,env=dict(os.environ,PYTHONIOENCODING='utf-8'),stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    need(cp.returncode==0,cp.stderr.decode('utf8','replace')[-2200:])
    return json.loads(cp.stdout.decode('utf-8-sig'))

def check_verified(c,expected,phase,mod):
    need(c['module']==mod and c['vsav'] and c['vlog'] and c['phase']==phase,'Mismatch in module, output or phase')
    v=c['verification']
    need(v['status']=='MATCH' and v['states']>0 and v['steps']==len(expected['actions'])>0,'Replay mismatch')
    need(len(v['sop'])==v['steps'] and v['sop'][-1]==phase,'Replay SoP mismatch')

def prepare(a,s):
    i=s.s['open']
    links=s.s['links']
    need(i and i['kind'] in ('EXECUTE','ADVANCE'),'Need a pending EXECUTE or ADVANCE')
    need(s.s['permission']=='execute' and links.get('memory') and not links.get('trial'),'Planning only')
    versions=match(a.vsav,a.module,a.engine,a.version_exception,a.download)
    need(versions['status']=='READY',json.dumps(versions,ensure_ascii=False))
    a.module,a.engine=Path(versions['module']),Path(versions['engine'])
    previous=a.vsav.with_name('checkpoint.json')
    if a.vsav.name=='turn.vsav' and previous.is_file():
        need(not read(previous).get('field',{}).get('test'),'Trial save cannot be committed')
    need(i['snapshot'] and sha(a.vsav)==i['snapshot']==s.s['snapshot'],'Input VSAV changed')
    store,context,rules,batch=wire.mem()
    m=store.get(links['memory'])
    cam=next(r['data'] for r in m['records'].values() if r['kind']=='campaign' and r['until'] is None)
    need(not m['simulation_only'] and cam['side_permissions'].get(m['viewer'])=='execute','No execution authority')
    need(m['viewer']==s.s['side'] and m['checkpoint']['module']==sha(a.module),'Wrong side/module')
    need(not context.issues(m),'Incomplete memory or rules')
    docs=rules.load()
    need(not rules.stale(docs) and m['library']==context.stamp(m,docs)['library'],'Check rule set')
    side=m['viewer']
    phase=i['clock']['sop']
    out=a.folder/'batches'/i['id']
    need(m['snapshot']==i['snapshot'] or (out.is_dir() and m['snapshot']==read(out/'checkpoint.json')['vsav']),
         'Memory has moved independently')
    n='OCS_'+signature([s.s['game'],side,i])[:24]
    if i['kind']=='ADVANCE':
        need(phase!=33 and not s.s['pending'],'Date rollover or pending decision requires explicit native handling')
        target=i['to']['sop']
        need(target==phase+1,'Unapproved phase jump')
        order={'sha256':i['snapshot'],'actions':[dict(action='phase',expected=phase,next=target,event=n)]}
        if i['clock']['first']:order['actions'][0]['first']=i['clock']['first']
    else:
        target=phase
        order=dict(sha256=i['snapshot'],id=n,authority=[side])
        if i['mode']=='resume':
            ans=i['answer']
            p=ans['pending']
            check_answer(s.s,p,ans['decision'])
            need(a.vsav.name=='turn.vsav' and previous.is_file(),'Resume requires the original checkpoint')
            checkpoint=read(previous)
            need(checkpoint.get('vsav')==i['snapshot'] and checkpoint.get('pending')==p,
                 'Resume checkpoint changed')
            order['answer']=ans['decision']
        else:
            need(s.actor()==side and not s.s['pending'],'Not our window')
            item=s.s['items'][i['item']]
            need(i['batch']==item['batch'] and set(i['batch'])=={'tasks'},'Only parameter tasks')
            order['tasks']=i['batch']['tasks']
            # Never take authority, dice, phase corrections or arbitrary actions from a model.
            if not out.exists():
                packet=context.assemble(m,docs,'execute',item.get('memory'),item.get('topics',()),assets=item.get('assets',()))
                context.recheck(m,packet,docs)
    ticket=dict(instruction=i['id'],game=s.s['game'],side=side,clock=i['clock'],order=order,versions=versions,
                module=sha(a.module),profile=sha(a.profile),target_phase=target,
                memory_seq=s.s['facts'].get('memory.seq'),output=str(out.resolve()))
    if not out.exists():
        need(m['seq']==ticket['memory_seq'] and m['checkpoint']['phase']==phase,'Memory revision changed')
        need(m['checkpoint'].get('pending')==s.s['pending'],'Pending decision changed')
    return out,ticket

def commit(a,s):
    out,ticket=prepare(a,s)
    token=signature(ticket)
    if a.op=='preview':return dict(ticket=ticket,approval_token=token,mode='preview')
    need(a.token==token and (a.source or '').strip(),'Need matching approval token and approval source')
    root=out.parent
    root.mkdir(parents=True,exist_ok=True)
    approval=root/(out.name+'.approval.json')
    if approval.exists():
        need(read(approval)['ticket']==ticket,'Changed batch, preserve original journal')
    else:
        need(not out.exists() and not (root/(out.name+'.journal')).exists(),'Unknown output or journal')
        with approval.open('x',encoding='utf8') as f:
            json.dump(dict(ticket=ticket,source=a.source),f,ensure_ascii=False)
    req=root/(out.name+'.json')
    if not req.exists():
        with req.open('x',encoding='utf8') as f:json.dump(ticket['order'],f)
    need(read(req)==ticket['order'],'Order changed')
    flags=engine_flags(ticket['versions'])
    native='actions' in ticket['order']
    if not out.exists():
        call(flags+(['apply',a.vsav,req,out] if native else ['resolve',a.vsav,req,out,'--profile',a.profile]))
    manifest=read(out/'request.json')
    data=manifest['request']
    need(manifest['module']==ticket['module'] and data['sha256']==sha(a.vsav)==ticket['order']['sha256'],'Start mismatch')
    if native:need(data==ticket['order'],'Different phase order')
    else:
        need(data['intent']['order']==ticket['order'] and data['intent']['profile_sha']==ticket['profile'],'Different tactical order')
    cp=read(out/'checkpoint.json')
    check_verified(cp,data,ticket['target_phase'],ticket['module'])
    replay=cp['verification']
    need(sha(out/'turn.vsav')==cp['vsav'] and sha(out/'turn.vlog')==cp['vlog'],'Outputs changed after replay')
    wire.executed(s,out)
    return dict(verified=replay,engine=cp.get('engine'),fallbacks=cp.get('fallbacks',[]),vsav=str(out/'turn.vsav'),vlog=str(out/'turn.vlog'),
                pending=cp.get('pending'),next=current(s))

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('op',choices=['preview','commit'])
    for name in ('folder','vsav','module'):
        p.add_argument(name,type=Path)
    p.add_argument('engine',type=Path,nargs='?')
    p.add_argument('--version-exception',help=argparse.SUPPRESS)
    p.add_argument('--download',choices=['manual','local'],default='local')
    p.add_argument('--profile',type=Path,default=CORE/'vassal/sector.json')
    p.add_argument('--token')
    p.add_argument('--source')
    a=p.parse_args()
    try:
        for key in ('folder','vsav','module','profile'):
            setattr(a,key,getattr(a,key).resolve())
        s=session(a.folder)
        try:
            result=commit(a,s)
            s.db.commit()
        finally:s.db.close()
        emit(result)
    except Exception as e:
        emit(dict(error=str(e),action='Stop. Reconcile the same batch, journal and original dice.'),True)
        sys.exit(2)
