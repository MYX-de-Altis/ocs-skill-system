"""Offline file protocol. Every committed event is replayed against the frozen case."""
import argparse, json, os, shutil, tempfile
from pathlib import Path
from engine import Session, digest
from offline import read, need

def write(p,d):
    with Path(p).open('x',encoding='utf8')as f:
        json.dump(d,f,ensure_ascii=False,indent=2,allow_nan=False)
        f.flush()
        os.fsync(f.fileno())

def machine(case,events,settings=None):
    scenario=read(case/'scenario.json')
    scenario['config'].update(settings or {})
    engine=Session(scenario,read(case/'freeze.json'))
    history=[]
    s=engine.d['initial']
    ctx=None
    mode='strategy'
    req=engine.request(s)
    for event in events:
        need(event['kind']==mode and event['token']==req['token'],'wrong step or stale response')
        if mode=='strategy':
            ctx=engine.begin(req,event)
            if not ctx['frontier']:
                ctx=engine.solve(ctx)
                history.append(ctx)
                mode='hold'
                req=dict(token=digest(ctx),message=s['stopped'] or 'No eligible strategic target')
                continue
        elif mode=='tactics':
            engine.advance(ctx,req,event)
        elif mode=='observe':
            a=ctx['best']
            need(a['id']==event['action'] and event['evidence'].strip(),'observation action or basis missing')
            o=event['outcome']
            ns=engine.update(s,ctx['decision']['choose'],a,o)
            need(ns==a['transitions'][o]['state'],'predicted and observed transition disagree')
            ctx['observation']=dict(event=event,before=digest(s),after=digest(ns),state=ns)
            s=ns
            mode='strategy'
            req=engine.request(s)
            ctx=None
            continue
        else:
            raise ValueError('closed simulation: cannot act for opponent')
        if ctx['frontier']:
            mode='tactics'
            req=engine.level(ctx)
        else:
            ctx=engine.solve(ctx)
            history.append(ctx)
            if ctx['best']:
                mode='observe'
                req=dict(token=digest(ctx),best=ctx['best'],state=s)
            else:
                mode='hold'
                req=dict(token=digest(ctx),message='No retained tactic')
    return dict(title=engine.d['title'],scope=engine.d['scope'],mode=mode,state=s,request=req,
                history=history,steps=len(events),chain=digest(events))

def template(result):
    r=result['request']
    k=result['mode']
    reply=dict(kind=k,token=r['token'])
    if k=='strategy':
        reply.update(scores={i:dict(p=None,why='')for i in r['goals']},choose=None,reason='')
    if k=='tactics':
        reply['ratings']={n['id']:{a['id']:dict(mass=None,help={x:None for x in a['transitions']},reason='')
            for a in n['actions']}for n in r['nodes']}
    if k=='observe':
        reply.update(action=r['best']['id'],outcome=None,evidence='')
    return reply

def display(r):
    print(f"{r['steps']:02}  {r['mode']}  {r['request']['token'][:12]}")
    q=r['request']
    if r['mode']=='strategy':print('candidate goals:',q['eligible'],'DG:',r['state']['dg'],'time:',r['state']['tick'])
    if r['mode']=='tactics':
        for n in q['nodes']:
            print(n['id'],n['goal'],n['state']['damaged'],'|',[(a['id'],round(a['p'],4))for a in n['actions']])
    if r['mode']=='observe':
        a=q['best']
        print('recommend',a['id'],a['label'],round(a['value'],4),list(a['transitions']))
    if r['mode']=='hold':print(q['message'])

def load(folder):
    events=[read(p)for p in sorted((folder/'events').glob('*.json'))]
    return events,machine(folder,events)

def outputs(folder,result):
    work=folder/'frames'/('%04d'%result['steps'])
    work.mkdir(exist_ok=True,parents=True)
    for name,doc in [('request',result['request']),('template',template(result))]:
        file=work/(name+'.json')
        if not file.exists():write(file,doc)
        else:need(read(file)==doc,'frame mismatch '+str(file))
    display(result)
    print('packet',work)

def init(case,folder,settings=None):
    for file in ('scenario.json','freeze.json'):
        need((case/file).is_file(),'case data missing')
    r=machine(case,[],settings)
    folder.mkdir(parents=True,exist_ok=False)
    (folder/'events').mkdir()
    shutil.copyfile(case/'freeze.json',folder/'freeze.json')
    scenario=read(case/'scenario.json')
    scenario['config'].update(settings or {})
    write(folder/'scenario.json',scenario)
    outputs(folder,r)

def commit(folder,event):
    events,r=load(folder)
    need(event.get('token')==r['request']['token'],'stale or repeated event')
    new=machine(folder,events+[event])
    f=folder/'events'/('%04d.json'%(len(events)+1))
    write(f,event)
    outputs(folder,new)
    return new

def render(folder):
    from report import report
    from audit import audit
    _,result=load(folder)
    result['audit']=audit(folder,result)
    for name,data in [('index.html',report(result)),('policy.json',json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2))]:
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf8',dir=folder,delete=False) as f:
            f.write(data)
        os.replace(f.name,folder/name)
    print('dashboard',folder/'index.html')

def main():
    p=argparse.ArgumentParser()
    sub=p.add_subparsers(dest='op')
    fields={'depth':int,'width':int,'max_states':int,'strategy_width':int,'strategy_depth':int,
            'mode':str,'mass':float,'min_help':float,'strategy_floor':float,'continuation':float}
    for name in ('new','submit','status','render','demo'):
        q=sub.add_parser(name)
        if name in ('new','demo'):q.add_argument('case',type=Path)
        q.add_argument('folder',type=Path)
        if name=='new':
            for key,kind in fields.items():q.add_argument('--'+key.replace('_','-'),type=kind)
        if name=='submit':q.add_argument('reply',type=Path)
    a=p.parse_args()
    if a.op in ('new','demo'):
        init(a.case,a.folder,{k:v for k,v in vars(a).items() if k in fields and v is not None})
        if a.op=='demo':
            for f in sorted((a.case/'reviews').glob('*.json')):
                commit(a.folder,read(f))
        render(a.folder)
    elif a.op=='status':outputs(a.folder,load(a.folder)[1])
    elif a.op=='render':render(a.folder)
    else:
        commit(a.folder,read(a.reply))
        render(a.folder)

if __name__=='__main__':main()

