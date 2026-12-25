"""OCS 2.1. Local, host-driven, no autonomous model calls. Python 3.6+."""
import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from contextlib import closing, contextmanager

S = Path(__file__).resolve().parent
H = S/'tools/ocs-decision-harness'
sys.path.insert(0, str(H))
from perception import reader
from model import core, summary

os.environ.update(OCS_EMBED_DISABLE='1', PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1')
for key in ('OCS_TOOL_CATALOGS','OCS_PYTHON'):
    os.environ.pop(key,None)
VERSION='ocs-play/2.1'
def need(ok,msg):
    if not ok:
        raise ValueError(msg)

def enc(data):
    return json.dumps(data,ensure_ascii=False,separators=(',',':'),allow_nan=False)

def read(path):
    if str(path)=='-':
        return json.loads(sys.stdin.buffer.read().decode('utf-8-sig'))
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))

def write(path,obj):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=str(path.parent),delete=False) as f:
        f.write(enc(obj).encode('utf8'))
    os.replace(f.name,str(path))

def sha(path):
    m=hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(1048576),b''):
            m.update(chunk)
    return m.hexdigest()

def cli(script,*args,**kw):
    cmd=[sys.executable,'-B',str(script)]+list(map(str,args))
    p=subprocess.run(cmd,input=enc(kw['data']).encode('utf8') if 'data' in kw else b'',
                     stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    if p.returncode:
        raise ValueError((p.stderr or p.stdout).decode('utf8','replace')[-1800:])
    return json.loads(p.stdout.decode('utf-8-sig'))

@contextmanager
def lock(root):
    path=root/'active.lock'
    try:
        f=path.open('x')
    except FileExistsError:
        raise ValueError('Busy or interrupted. Inspect active.lock, process, approval and journal before recovery.')
    with f:
        f.write(str(os.getpid()))
    try:
        yield
    finally:
        path.unlink()

def mem():
    sys.path.insert(0,str(H/'memory'))
    import store,batch,rules,context
    return store,batch,rules,context

def snapshot_index(root,path,side):
    fp=sha(path)
    dest=root/'index'/(fp+'.sqlite')
    if dest.exists():
        return fp
    snap=reader.read_save(path,viewer=side)
    need(snap['source']['sha256']==fp and sha(path)==fp,'Input changed during scan')
    dest.parent.mkdir(exist_ok=True)
    tmp=dest.with_suffix('.'+str(os.getpid())+'.tmp')
    with closing(sqlite3.connect(str(tmp))) as db:
        db.execute('create table pieces (id text primary key,hex text,side text,name text,category text,body text)')
        db.executemany('insert into pieces values (?,?,?,?,?,?)',
            [(str(p['id']),p['hex'],p['side'],p['name'],p['category'],enc(p)) for p in snap['pieces']])
        db.execute('create index cells on pieces(hex,side)')
        db.execute('create table meta(data text)')
        db.execute('insert into meta values(?)',(enc(reader.summary(snap)),))
        db.commit()
    tmp.rename(dest)
    return fp

def index(root,fp):
    return sqlite3.connect((root/'index'/(fp+'.sqlite')).as_uri()+'?mode=ro',uri=True)

def meta(root,fp):
    with closing(index(root,fp)) as db:
        return json.loads(db.execute('select data from meta').fetchone()[0])

def board(root,fp,params):
    need(not set(params)-{'id','hex','side','name','category','limit','offset'},'Unsupported board selector')
    size=int(params.get('limit',8))
    offset=int(params.get('offset',0))
    need(1<=size<=20 and offset>=0,'limit 1..20, offset >=0')
    where,vals=[],[]
    for k in ('id','hex','side','name','category'):
        if k in params:
            where.append('instr(lower(name),lower(?))>0' if k=='name' else k+'=?')
            vals.append(str(params[k]))
    need(where,'Specify hex, id, name, side or category')
    sql=' from pieces where '+' and '.join(where)
    with closing(index(root,fp)) as db:
        count=db.execute('select count(*)'+sql,vals).fetchone()[0]
        rows=db.execute('select body'+sql+' order by id limit ? offset ?',vals+[size,offset])
        return dict(snapshot=fp,matched=count,offset=offset,pieces=[json.loads(row[0]) for row in rows],
                    next_offset=offset+size if count>offset+size else None)

def bind(root,settings):
    if settings.get('index'):
        os.environ['OCS_RULE_INDEX']=str(root/'rules.json.gz')

def pack(a):
    root=a.root
    cfg=read(a.config)
    vsav=a.vsav.resolve()
    side=cfg['side']
    need(side in ('Axis','Allied') and cfg.get('game'),'Need game and side')
    keys='game side directions clock authors permission delegated defaults stop budget facts semantic_cache scenario intent goals'
    goals=cfg.pop('goals',[])
    need(isinstance(goals,list),'goals must be a list')
    need(not set(cfg)-set(keys.split()),'Unsupported config fields: '+str(sorted(set(cfg)-set(keys.split()))))
    cfg['sides']=['Axis','Allied']
    mode=cfg.setdefault('permission','plan_only')
    need(mode in ('plan_only','execute'),'Bad permission')
    need(not root.exists(),'Use a new directory. Existing packs reopen with brief or next.')
    if mode=='execute':
        need(a.module and a.index and a.engine and (a.memory or a.setup),
             'Execution needs --module --index --engine and --memory or --setup with campaign permissions')
    root.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(root.parent)) as tmp:
        base=Path(tmp)/'pack'
        base.mkdir()
        save=base/'start.vsav'
        shutil.copyfile(str(vsav),str(save))
        fp=snapshot_index(base,save,side)
        need(fp==sha(vsav),'Save changed during import')
        summary0=meta(base,fp)
        phase=summary0['clock']['phase']
        cpfile=vsav.with_name('checkpoint.json')
        published=vsav.name=='turn.vsav' and cpfile.is_file()
        cp=read(cpfile) if published else {}
        if cp:
            need(cp['vsav']==fp and cp['verification']['status']=='MATCH','Unverified source')
            need(not cp.get('field',{}).get('test') or mode=='plan_only','Test branch is not live')
        clock=cfg.setdefault('clock',{})
        clock.setdefault('turn',1)
        clock.setdefault('sop',phase)
        clock.setdefault('first',cp.get('first'))
        need(type(clock['sop']) is int and 0<=clock['sop']<=33 and
             clock['first'] in ('Axis','Allied',None) and type(clock['turn']) is int and clock['turn']>0,'Invalid clock')
        if cp.get('first'):
            need(clock['first']==cp['first'],'First side differs from checkpoint')
        warnings=[]
        if clock['sop']!=phase:
            need(mode=='plan_only','Phase differs from VSAV. Reconcile the legacy tracker before execution.')
            warnings.append('Planning clock differs from raw tracker.')
        if clock['sop']>=3 and not clock['first']:
            need(mode=='plan_only','Specify first side before execution')
            warnings.append('First side unknown.')
        cfg.update(snapshot=fp,pending=cp.get('pending'))
        delegated=cfg.setdefault('delegated',[])
        need(isinstance(delegated,list) and all(isinstance(x,str) and x for x in delegated),
             'delegated must be a list of explicit decision names')
        need(isinstance(cfg.get('facts',{}),dict),'facts must be an object')
        authors=cfg.get('authors',{})
        need(isinstance(authors,dict) and set(authors)<=set(('L4','ORG','L3','L2','L1','L0')) and
             all(x in ('player','model') for x in authors.values()),'Invalid authors')
        cfg.setdefault('directions',[])
        settings=dict(schema=VERSION,side=side,game=cfg['game'],initial=fp,mode=mode,
                      clock=clock,warning=warnings,notes=[],intent=cfg.pop('intent',''),pending=cfg['pending'])
        need(isinstance(settings['intent'],str),'intent must be text')
        need(isinstance(cfg['directions'],list) and all(isinstance(k,str) and k for k in cfg['directions'])
             and len(set(cfg['directions']))==len(cfg['directions']),'Expected unique direction IDs')
        if not cfg['directions'] and not a.plan:
            warnings.append('Set directions in the ORG proposal before L3.')
        for n,path in enumerate(a.note):
            text=path.read_text(encoding='utf-8-sig')
            key='note'+str(n+1)
            write(base/'notes'/(key+'.json'),text)
            settings['notes'].append(dict(id=key,name=path.name,chars=len(text)))
        for k,path in [('plan',a.plan),('profile',a.profile)]:
            if path:
                data=read(path)
                if k=='plan':
                    need(data.get('side')==side,'Wrong side for direction board')
                    cfg['directions']=[x['id'] for x in data['directions']]
                shutil.copyfile(str(path),str(base/(k+'.json')))
                settings[k]=True
        if a.index:
            shutil.copyfile(str(a.index),str(base/'rules.json.gz'))
            settings['index']=True
            bind(base,settings)
        if a.module:
            from vsav import meta as identity
            info=identity(a.module)
            need(info['name']==summary0['module']['name'],'VMOD and VSAV game mismatch')
            settings.update(module=str(a.module.resolve()),module_sha=sha(a.module))
        if a.engine:
            need(a.engine.is_dir(),'Engine path must be a local installation directory')
            settings['engine']=str(a.engine.resolve())
        if a.setup or a.memory or mode=='execute':
            need(a.index and a.module and not (a.setup and a.memory),'Use --index --module and only one memory source')
            store,batch,rules,context=mem()
            docs=rules.load()
            need(not rules.stale(docs),'Stale rule source')
            library={k:d['sha256'] for k,d in docs.items()}
            if a.memory:
                m=store.get(a.memory)
                need(m['viewer']==side and m['scope'].split('/')[0]==cfg['game'] and m['snapshot']==fp
                     and m['library']==library and m['checkpoint']['module']==settings['module_sha'],
                     'Memory game, side, rules, module or save mismatch')
                need(not context.issues(m),'Memory provenance not verified')
                need(m['checkpoint'].get('pending')==cfg['pending'],'Pending mismatch')
                if m['batches']:
                    verified=Path(m['batches'][-1]['root'])
                    need(published and read(verified/'checkpoint.json')==cp,'Use the matching published turn.vsav')
            else:
                m=store.fresh(cfg['game'],side)
                m['library']=library
                batch.start(m,vsav,a.module,clock['first'])
                if published:
                    checked,req,receipt=batch.inspect_batch(vsav.parent)
                    need(checked==cp and cp['module']==settings['module_sha'],'Batch provenance mismatch')
                    m.update(checkpoint=cp,batches=[receipt],actions={x['event']:x for x in req['actions']})
            need(m['checkpoint']['phase']==clock['sop'] and m['checkpoint']['first']==clock['first'],'Clock mismatch')
            db=base/'memory.sqlite'
            store.create(db,m)
            if a.setup:
                m=store.change(db,read(a.setup))
                need(m['library']==library,'Setup points to a different rule library')
            rule_status=m['records'][m['ruleset']]['data']
            if rule_status.get('coverage')!='complete' or rule_status.get('missing'):
                warnings.append('Incomplete rule coverage. Reconcile scenario and optional rules before execution.')
            if mode=='execute':
                cam=next(x['data'] for x in store.active(m).values() if x['kind']=='campaign')
                need(cam['side_permissions'].get(side)=='execute' and not m['simulation_only'],'Campaign grant missing')
                need(not context.issues(m),'Unverified execution input')
                need(rule_status.get('coverage')=='complete' and not rule_status.get('missing'),'Reconcile enabled rules first')
                from vsav import match
                versions=match(vsav,a.module,a.engine)
                need(versions['status']=='READY',versions.get('reason','Engine unavailable'))
                if cp.get('field',{}).get('profile'):
                    need(sha(base/'profile.json' if a.profile else H/'vassal/sector.json')==cp['field']['profile'],
                         'Pending sector profile mismatch')
            if not m['batches']:
                # Keep the cloned ledger usable even if the original loose save moves.
                def local_copy(s):
                    s['origin']['vsav']=str(root/'start.vsav')
                    return dict(type='pack',snapshot=fp)
                store.update(db,m['seq'],local_copy)
            for rec in store.active(m).values():
                acceptance=rec['data'].get('acceptance') or {}
                if acceptance.get('spec') and rec.get('visibility') in (side,'public'):
                    spec=acceptance['spec']
                    need(acceptance.get('goal',spec['id'])==spec['id'] and
                         acceptance.get('rev',spec['rev'])==spec['rev'],'Acceptance revision mismatch')
                    if spec not in goals:goals.append(spec)
            settings['memory']=True
        if not settings.get('memory'):
            warnings.append('Planning only. No linked campaign ledger.')
        if goals:
            import adjudicate
            cfg['goals']=adjudicate.validate(goals)
            settings['goal_count']=len(goals)
        write(base/'config.json',cfg)
        write(base/'bundle.json',settings)
        write(base/'manifest.json',{str(p.relative_to(base).as_posix()):sha(p) for p in base.rglob('*') if p.is_file()})
        base.rename(root)
    return brief(root,settings)

def state(root):
    db=root/'run/loop.sqlite'
    if not db.exists():return None
    with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)) as con:
        return json.loads(con.execute('select body from state where id=1').fetchone()[0])

def source(root,cfg,fp):
    if cfg.get('memory'):
        store,batch,rules,context=mem()
        m=store.get(root/'memory.sqlite')
        need(m['snapshot']==fp and m['viewer']==cfg['side'] and not context.issues(m),'Memory changed or stale. Reconcile.')
        p=Path(m['batches'][-1]['root'])/'turn.vsav' if m['batches'] else root/'start.vsav'
    else:
        p=root/'start.vsav'
    need(sha(p)==fp,'Stale VSAV')
    return p

def brief(root,cfg):
    st=state(root)
    fp=st['snapshot'] if st else cfg['initial']
    info=meta(root,fp)
    return dict(version=VERSION,goals=cfg.get('goal_count',0),status='PAUSED' if (root/'paused').exists() else 'STARTED' if st else 'PACKED',
                game=cfg['game'],side=cfg['side'],mode=cfg['mode'],snapshot=fp,
                clock=st['clock'] if st else cfg['clock'],pending=page(st['pending'] if st else cfg['pending'],0,640),
                pieces=info['pieces'],main_map=info['by_map'].get('Main Map'),unknown=info['unknown'],
                intent=cfg['intent'][:280],notes=len(cfg['notes']),warnings=cfg['warning'],
                next='resume' if (root/'paused').exists() else 'next' if st else 'begin')

def page(data,start=0,n=3200):
    raw=data if isinstance(data,str) else enc(data)
    need(0<=start<=len(raw) and 1<=n<=6000,'Invalid page range')
    if start==0 and len(raw)<=n:return data
    return dict(total=len(raw),offset=start,part=raw[start:start+n],next_offset=start+n if start+n<len(raw) else None)

def catalog(st,cfg=None):
    cfg=cfg or {}
    ins=(st or {}).get('open') or {}
    level=ins.get('level') or ('choice' if ins.get('pending') or ins.get('mode')=='resume' else 'L0')
    result=['board','overview','note','intent','check','analysis.calculate','analysis.evaluate','estimate','air','strength']
    result.append('facts')
    if st:result+=['packet','plan','review','stats']
    if st and st.get('goals'):result.append('acceptance')
    if cfg.get('index'):result.append('rules')
    if cfg.get('profile'):result.append('field')
    if cfg.get('memory'):result.append('recall')
    if cfg.get('memory') and ins.get('kind')=='MODEL':result.append('context')
    if ins.get('kind') in ('EXECUTE','ADVANCE'):result.append('preview')
    if level!='choice' and ins.get('kind')!='WAIT':
        result+=['moves','reach','supply','supervise.oversee','supervise.budget','planning.check','planning.conflicts','planning.deps',
                 'planning.decide','planning.impact','planning.candidates','planning.sequence','planning.summary']
    return result

def query(root,cfg,a):
    st=state(root)
    fp=st['snapshot'] if st else cfg['initial']
    name=a.name
    q=read(a.input) if a.input else {}
    need(name in catalog(st,cfg),'Unavailable tool for current decision')
    if name=='acceptance':
        current=st.get('adjudications',{})
        if 'evidence' in q:
            need(current,'No adjudication yet')
            with closing(sqlite3.connect((root/'run/loop.sqlite').as_uri()+'?mode=ro',uri=True)) as db:
                row=db.execute('select body from acceptance_evidence where id=?',(q['evidence'],)).fetchone()
                need(row,'Unknown evidence')
                return json.loads(row[0])
        if 'id' in q:
            return dict(spec=st['goals'][q['id']],result=current.get(q['id']))
        return {gid:current.get(gid,{'status':'unchecked'}) for gid in st['goals']}
    if name=='preview':
        t=read(root/'preview.json')['ticket']
        need(t['instruction']==st['open']['id'],'Use preview again')
        return t['order']
    if name=='check':
        from acceptance.evaluate import evaluate
        units={}
        for uid in q.get('units',[]):
            rows=board(root,fp,dict(id=uid))['pieces']
            if rows and rows[0].get('visibility')=='visible':
                units[str(uid)]=rows[0]
        return dict(snapshot=fp,assessment=evaluate(q['condition'],dict(units=units,clock=(st or cfg)['clock'])))
    if name=='board':return board(root,fp,q)
    if name=='overview':
        m=meta(root,fp)
        return {k:m[k] for k in ('by_map','by_side_category','unknown','clock','module','pack')}
    if name=='intent':return cfg['intent']
    if name=='facts':
        facts=st['facts'] if st else read(root/'config.json').get('facts',{})
        return facts[q['key']] if 'key' in q else list(facts)
    if name=='review':
        result=cli(S/'ocs.py','review',root/'run')
        return result[q['key']] if 'key' in q else result
    if name=='stats':
        flags=['--memory',root/'memory.sqlite'] if cfg.get('memory') else []
        if 'only' in q:flags+=['--only',q['only']]
        return cli(H/'review/cli.py','stats',root/'run/loop.sqlite',*flags)
    if name=='note':
        if 'id' not in q:return cfg['notes']
        need(q['id'] in [n['id'] for n in cfg['notes']],'Unknown note')
        return read(root/'notes'/(q['id']+'.json'))
    if name in ('packet','plan','context'):
        need(st and st.get('open'),'No active decision')
        if name=='plan':
            plans=st.get('decisions',{})
            if 'key' in q:return plans[q['key']]
            return {k:dict(status=x['status'],version=x['version']) for k,x in st['plans'].items()}
        packet=read(root/'current.json')
        ins=st['open']
        need(packet['instruction']['id']==ins['id'],'Refresh with next')
        if name=='packet':
            key=q.get('key','instruction')
            need(key in ('instruction','item','escalations','order','plans','pending','board'),'Unknown packet section')
            return packet.get(key)
        need('context' in packet.get('order',{}).get('files',{}),'Context unavailable. Check packet order.')
        c=read(packet['order']['files']['context'])
        key=q.get('key')
        if key:
            need(key in c,'Unknown context key')
            val=c[key]
            return val[q['id']] if 'id' in q else val
        return summary.fit(c,4000)
    if name in ('recall','rules'):
        need(cfg.get('index'),'No rules index was supplied')
        text=q['query']
        if name=='rules':
            return cli(H/'memory/cli.py','search',text,'--source',q.get('source','ocs'),'--limit',3,'--length',320,'--semantic','off')
        need(cfg.get('memory'),'No linked records')
        return cli(H/'memory/cli.py','recall',root/'memory.sqlite',text,'--limit',4)
    if name.startswith('analysis.'):
        from tools.invoke import call
        ins=(st or {}).get('open') or {}
        level=ins.get('level','choice' if 'moves' not in catalog(st) else 'L0')
        return call(name,{'input':q},dict(role='model',level=level,permission='plan_only',
                    sop=(st or cfg)['clock']['sop'],module='gbii-cb-6.22.0'))
    if name=='estimate':
        return cli(H/'analysis_tools/task_estimate.py','-',data=q)
    if name.startswith('planning.'):
        return cli(H/'planning/cli.py',name.split('.')[1],'-',data=q)
    if name.startswith('supervise.'):
        return cli(H/'supervise/cli.py',name.split('.')[1],'-',data=q)
    path=source(root,cfg,fp)
    need(not meta(root,fp)['unknown'].get('masked'),'Check visibility before native queries')
    if name=='field':
        need(q.get('op') in ('next','hex','unit','route','supply') and cfg.get('profile'),
             'Need bound sector and supported field query')
        opts=['--module',cfg['module']] if cfg.get('module') else []
        return cli(H/'vassal/turn.py',*(opts+['field',path,'-','--profile',root/'profile.json']),data=q)
    args=[name,path]
    if name=='strength':args+=[q['hex'],cfg['side']]
    if name in ('supply','air'):args.append(cfg['side'])
    if name in ('moves','reach'):
        unit=str(q['unit'])
        match=board(root,fp,dict(id=unit))['pieces']
        need(match and match[0]['side']==cfg['side'],'Need a visible friendly unit ID')
        args.append(unit)
        if name=='moves' and 'target' in q:args+=['--target',q['target']]
    return cli(H/'perception/cli.py',*args)

def compact(root,cfg,out):
    if 'instruction' not in out:return out
    i=out['instruction']
    st=state(root)
    need(st and st['open']['id']==i['id'],'Instruction changed')
    fp=st['snapshot']
    if not (root/'index'/(fp+'.sqlite')).exists():
        snapshot_index(root,source(root,cfg,fp),cfg['side'])
        if i['kind']=='TOOL' and st.get('goals'):
            return run(root,cfg,'run')
    write(root/'current.json',out)
    kind=i['kind']
    response=dict(instruction={k:v for k,v in i.items() if k not in ('question','batch','frozen','cache_review')},
                  skill=out.get('skill','ocs-play'),side=cfg['side'],permission=cfg['mode'])
    if kind=='MODEL':
        level=i['level']
        role=core.roles()['levels'][level]
        response.update(skill=role['skill'],decides=role['decides'],intent=cfg['intent'][:320])
        if i.get('cache_review'):
            response['cache_review']={k:v for k,v in i['cache_review'].items() if k in ('token','allowed','changed')}
        order=out.get('order',{})
        if order.get('context_error'):response['context_error']=order['context_error']
        if order.get('files',{}).get('context'):
            ctx=read(order['files']['context'])
            response['context']=dict(result=ctx['result'],missing=ctx['missing'],focus=ctx['focus'],
                                     keys=list(ctx['memory']),topics=ctx['rules']['topics'])
        if out.get('item'):
            response['item']={k:v for k,v in out['item'].items() if k in ('id','objective','parent','assets','topics','sop','memory')}
        if out.get('pending'):response['pending']=out['pending']
        if out.get('escalations'):response['escalations']=out['escalations']
        response['plans']=list(out.get('plans',{}))
    if kind in ('MODEL','SURVEY','CLOSE','TOOL'):
        response['tools']=catalog(st,cfg)
    if kind in ('EXECUTE','ADVANCE'):
        response['next']='preview' if cfg['mode']=='execute' else 'HOLD_PLAN_ONLY'
        if 'batch' in i:response['task_count']=len(i['batch'].get('tasks',[]))
    if kind=='WAIT':
        response['next']='WAIT_HANDOFF' if i.get('to') in st['sides'] and i['to']!=cfg['side'] else 'WAIT_PLAYER'
    if out.get('warnings'):response['warnings']=out['warnings']
    if len(enc(response))>5200:
        return dict(status='READ_PACKET',kind=kind,id=i['id'],skill=response['skill'],snapshot=fp,next=response.get('next'),
                    keys=list(out),note='Read current.json sections via tool packet before deciding.')
    return response

def run(root,cfg,op,*args):
    return compact(root,cfg,cli(S/'ocs.py',op,root/'run',*args))

def start(root,cfg):
    need(not (root/'run').exists(),'Use next to resume')
    for name,expected in read(root/'manifest.json').items():
        p=(root/name).resolve()
        need(root in p.parents and sha(p)==expected,'Setup changed: '+name)
    args=[root/'config.json']
    if cfg.get('memory'):args+=['--memory',root/'memory.sqlite']
    if cfg.get('plan'):args+=['--plan',root/'plan.json']
    return run(root,cfg,'start',*args)

def receive(root,cfg,a):
    st=state(root)
    ins=st['open']
    need(ins['kind']=='WAIT' and ins['to'] in st['sides'] and ins['to']!=st['side'] and cfg.get('memory'),
         'Need active opponent WAIT and linked memory')
    store,batch,rules,context=mem()
    db=root/'memory.sqlite'
    m=store.get(db)
    cp,req,r=batch.inspect_batch(a.batch)
    order=req.get('intent',{}).get('order',{})
    need(cp['phase']==ins['clock']['sop'] and cp['first']==ins['clock']['first'] and
         cp['module']==cfg['module_sha'] and r['start']==ins['snapshot']==order.get('sha256') and
         order.get('authority')==[ins['to']] and not cp.get('field',{}).get('test'),'Unrelated handback')
    if ins['choice']=='segment':
        need((cp.get('pending') or {}).get('actor')==cfg['side'],'Expected a question for this side')
    else:
        act=req['actions'][0]
        p=ins['pending']
        need(act['action']=='resume' and act.get('pending')==p and 'tasks' not in order and
             order.get('answer') is not None and enc(act['decision'])==enc({'answer':order['answer']}) and
             (p.get('choices') is None or enc(order['answer']) in [enc(x) for x in p['choices']]),'Invalid answer')
    batch.sync(db,a.batch,m['seq'],module=Path(cfg['module']))
    return run(root,cfg,'run')

def execute(root,cfg,a):
    st=state(root)
    need(cfg['mode']=='execute' and st['open']['kind'] in ('EXECUTE','ADVANCE'),'No authorized execution')
    path=source(root,cfg,st['snapshot'])
    need(sha(Path(cfg['module']))==cfg['module_sha'],'VMOD changed')
    args=[a.op,root/'run',path,cfg['module'],cfg['engine']]
    if cfg.get('profile'):args+=['--profile',root/'profile.json']
    if a.op=='commit':
        need(a.token and a.source,'Missing approval')
        args+=['--token',a.token,'--source',a.source]
    out=cli(S/'execute.py',*args)
    if a.op=='preview':
        ticket=out['ticket']
        write(root/'preview.json',out)
        return dict(approval_token=out['approval_token'],side=ticket['side'],clock=ticket['clock'],
                    instruction=ticket['instruction'],order=page(ticket['order']),output=ticket['output'],
                    engine=ticket['versions']['engine_version'])
    out['next']=compact(root,cfg,out['next'])
    return out

def main(a):
    root=a.root.resolve()
    a.root=root
    if a.op=='pack':return pack(a)
    cfg=read(root/'bundle.json')
    need(cfg['schema'] in (VERSION,'ocs-play/2'),'Not an OCS 2.x pack')
    bind(root,cfg)
    if a.op=='brief':return brief(root,cfg)
    if a.op=='tool':
        if a.name=='list':return catalog(state(root),cfg)
        return page(query(root,cfg,a),a.offset,a.size)
    if a.op=='pause':
        need(state(root),'Not started. Keep the bundle packed until ready.')
        write(root/'paused',dict(reason=a.reason))
        return dict(status='PAUSE_REQUESTED',boundary='next command, never interrupt a committed order')
    with lock(root):
        if a.op=='resume' and (root/'paused').exists():
            (root/'paused').unlink()
            if not state(root):return brief(root,cfg)
        if (root/'paused').exists():return dict(status='PAUSED',pause=read(root/'paused'))
        if a.op=='begin':return start(root,cfg)
        need((root/'run/loop.sqlite').exists(),'Bundle not started. Run begin first.')
        if a.op=='receive':return receive(root,cfg,a)
        if a.op in ('preview','commit'):return execute(root,cfg,a)
        if a.op in ('board','l3'):
            return run(root,cfg,a.op,a.file,'--id',a.id)
        if a.op=='send':
            reply=read(a.file)
            ins=state(root)['open']
            need(ins and reply.get('id')==ins['id'],'Stale instruction')
            op={'MODEL':'submit','SURVEY':'survey','TOOL':'survey','CLOSE':'survey',
                'WAIT':'confirm','SETTLE':'confirm','STOP':'confirm'}.get(ins['kind'])
            need(op,'Use preview/commit or recovery for this instruction')
            argv=['-']
            if cfg.get('profile'):argv+=['--profile',root/'profile.json']
            if a.finish:argv+=['--finish']
            out=cli(S/'ocs.py',op,root/'run',*argv,data=reply)
            if out.get('segment'):
                write(root/'draft.json',out)
                seg=out['segment']
                return dict(status=seg['status'],reason=seg.get('reason'),id=ins['id'],draft='draft.json',published=False)
            return compact(root,cfg,out)
        out=run(root,cfg,'run')
    if a.op=='next' and a.wait and out.get('next')=='WAIT_HANDOFF':
        need(0<a.wait<=43200,'Wait up to 43200 seconds')
        deadline=time.monotonic()+a.wait
        current=out.get('instruction',out)['id']
        while time.monotonic()<deadline:
            if (root/'paused').exists():return dict(status='PAUSED')
            if not (root/'active.lock').exists():
                latest=read(root/'current.json')['instruction']
                if latest['id']!=current:
                    with lock(root):
                        return run(root,cfg,'run')
            time.sleep(min(1,max(0,deadline-time.monotonic())))
        return dict(status='WAIT_HANDOFF',id=current,timeout=True,unchanged=True)
    return out

def parser():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest='op')
    def cmd(key):
        a=sub.add_parser(key)
        a.add_argument('root',type=Path)
        return a
    a=cmd('pack')
    a.add_argument('vsav',type=Path)
    a.add_argument('config',type=Path)
    for key in ('module','engine','profile','plan','index','memory','setup'):
        a.add_argument('--'+key,type=Path)
    a.add_argument('--note',type=Path,action='append',default=[])
    for key in ('brief','begin','resume','preview'):cmd(key)
    cmd('pause').add_argument('--reason',default='player')
    cmd('next').add_argument('--wait',type=int,default=0)
    cmd('receive').add_argument('batch',type=Path)
    for key in ('board','l3'):
        a=cmd(key)
        a.add_argument('file',type=Path)
        a.add_argument('--id',required=True)
    a=cmd('send')
    a.add_argument('file',nargs='?',default='-')
    a.add_argument('--finish',action='store_true')
    a=cmd('commit')
    a.add_argument('--token',required=True)
    a.add_argument('--source',required=True)
    a=cmd('tool')
    a.add_argument('name')
    a.add_argument('input',nargs='?')
    a.add_argument('--offset',type=int,default=0)
    a.add_argument('--size',type=int,default=3200)
    return p

if __name__=='__main__':
    try:
        args=parser().parse_args()
        need(args.op,'Choose an operation. See --help.')
        sys.stdout.buffer.write((enc(main(args))+'\n').encode('utf8'))
    except Exception as exc:
        sys.stderr.buffer.write((enc(dict(status='ERROR',reason=str(exc)[:2000]))+'\n').encode('utf8'))
        sys.exit(2)
