"""Host-driven OCS session. JSON on stdout, no model calls, no implicit live play."""
import argparse, hashlib, json, os, sqlite3, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORE = HERE / 'tools/ocs-decision-harness'
sys.path.insert(0, str(CORE/'loop'))
import scheduler, wire
from ledger import need, canon

def read(path):
    raw = sys.stdin.buffer.read() if str(path)=='-' else Path(path).read_bytes()
    return json.loads(raw.decode('utf-8-sig'))

def emit(obj, error=False):
    stream = sys.stderr if error else sys.stdout
    stream.buffer.write((json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=2)+'\n').encode('utf8'))

def sha(p):
    h=hashlib.sha256()
    with Path(p).open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):
            h.update(block)
    return h.hexdigest()

def signature(obj):
    return hashlib.sha256(canon(obj).encode('utf8')).hexdigest()

class SessionDB(sqlite3.Connection):
    # Scheduler.save and Ledger.record have their own nested context managers.
    # One outer transaction commits the decision and the journal together.
    def __exit__(self,*exc):
        return False

def session(folder):
    path=folder/'loop.sqlite'
    need(path.is_file(),'No session here')
    s=scheduler.Scheduler(path)
    s.db.close()
    s.ledger.db.close()
    db=sqlite3.connect(str(path),factory=SessionDB,timeout=3)
    db.row_factory=sqlite3.Row
    db.execute('begin immediate')
    s.db=s.ledger.db=db
    s.seq,body=db.execute('select seq,body from state where id=1').fetchone()
    s.s=json.loads(body)
    return s

def start(a):
    folder=a.folder
    cfg=read(a.config)
    need(not folder.exists(),'Use a fresh session directory')
    need(not set(cfg).intersection({'links','sop','l3_round','tools','trust'}),'Use explicit link options')
    need(cfg.get('permission','plan_only')=='plan_only' or a.memory and not a.trial,
         'Execution requires a linked real memory')
    need(not a.trial or a.memory or a.plan,'Trial requires a separate linked plan or memory')
    if a.memory:
        store=wire.mem()[0]
        m=store.get(a.memory)
        cam=next(r['data'] for r in m['records'].values() if r['kind']=='campaign' and r['until'] is None)
        if cfg.get('permission')=='execute':
            need(not m['simulation_only'] and cam['side_permissions'].get(m['viewer'])=='execute',
                 'No campaign execution authority')
    cfg.setdefault('permission','plan_only')
    cfg.setdefault('delegated',[])
    cfg.setdefault('budget',{'default':3})
    cfg.setdefault('branch',folder.name)
    folder.mkdir(parents=True)
    path=folder/'loop.sqlite'
    if a.memory or a.plan:
        cfg.pop('branch',None)
        wire.link(path,cfg,a.memory,a.plan,trial=a.trial)
    else:
        cfg['links']=dict(work=str(folder/'work'),trial=True)
        s=scheduler.Scheduler(path)
        s.init(cfg)
        s.db.close()
        s.ledger.db.close()

def evidence(s,ins):
    # Only pass requests to the affected authority, since its last ruling.
    dest=ins.get('focus') or ins.get('key')
    if not dest:return []
    found=[]
    for row in s.db.execute("select body from journal where kind='report' order by n desc"):
        r=json.loads(row[0])
        if any(e.startswith('plan:'+dest+'@') for e in r.get('events',[])):break
        e=r.get('escalate',{})
        if dest in e.get('threatens',[]):
            found.append(e)
    return found[::-1]

def review(s):
    counts={}
    for row in s.db.execute('select outcome,count(*) as n from attempt group by outcome'):
        counts[row[0]]=row[1]
    results=[]
    for row in s.db.execute("select body from journal where kind='report' order by n"):
        r=json.loads(row[0])
        if r.get('assessment'):
            results.append(r['assessment'])
    return dict(state=s.status(),attempts=counts,assessments=results,cache=scheduler.reuse.stats(s.db),
                open_questions=s.ledger.summary(),scope='Task status tracks dispatch. Check actual objective predicates separately.')

def resume_handback(s):
    """Consume one linked, already verified reply. Never infer a decision from text."""
    state=s.s
    i=state.get('open') or {}
    db=state['links'].get('memory')
    if not db or i.get('kind')!='WAIT' or i.get('to') not in state['sides'] or i['to']==state['side']:
        return
    old=i.get('pending')
    segment=i.get('choice')=='segment'
    if not segment and (not old or old.get('actor')!=i['to']):
        return
    store,context,_,batch=wire.mem()
    m=store.get(db)
    seq=state['facts'].get('memory.seq')
    if not seq or seq==m['seq']:
        return
    prior=store.get(db,seq)
    if prior['batches']==m['batches']:
        return
    need(m['viewer']==state['side'] and not context.issues(m),'Reconcile handback memory')
    need(prior['snapshot']==i['snapshot']==state['snapshot'] and prior['checkpoint'].get('pending')==old
         and m['batches'] and m['batches'][:-1]==prior['batches'],'Expected one linked response batch')
    last=m['batches'][-1]
    cp,req,receipt=batch.inspect_batch(Path(last['root']))
    need(receipt==last and cp==m['checkpoint'] and cp['vsav']==m['snapshot']
         and cp['module']==prior['checkpoint']['module'] and receipt['start']==i['snapshot']
         and cp['phase']==i['clock']['sop'] and cp['first']==i['clock']['first'],
         'Handback mismatch or phase changed. Reconcile separately.')
    order=req.get('intent',{}).get('order',{})
    need(order.get('authority')==[i['to']] and order.get('sha256')==i['snapshot'],'Wrong response authority or origin')
    if segment:
        need((cp.get('pending') or {}).get('actor')==state['side'],'Expected a decision for this side')
    else:
        action=req['actions'][0]
        need(action['action']=='resume' and action.get('pending')==old and 'tasks' not in order
             and order.get('answer') is not None and canon(action['decision'])==canon({'answer':order['answer']}),
             'Unmatched response')
        check_answer(dict(side=i['to'],pending=state['pending']),old,order['answer'])
    s.report(dict(id=i['id'],returned=True,snapshot=cp['vsav'],pending=cp.get('pending'),
                  facts={'memory.seq':m['seq']},events=[a['event'] for a in req['actions']]))

def current(s):
    out=wire.step(s)
    while out['instruction']['kind']=='TOOL' and s.s.get('goals'):
        import adjudicate
        ins=out['instruction']
        if not adjudicate.bound(s.s,ins['item']):break
        path=Path(s.path).resolve().parents[1]/'index'/(ins['snapshot']+'.sqlite')
        if not path.is_file():break  # play.py indexes a newly published snapshot first
        s.report(dict(adjudicate.adjudicate(s,ins),id=ins['id']))
        out=wire.step(s)
    i=out['instruction']
    k=i['kind']
    out['scope']=dict(game=s.s['game'],side=s.s['side'],permission=s.s['permission'],
                      branch=s.s['branch'],trial=s.s['links'].get('trial',False))
    if k in ('MODEL','WAIT'):
        out['escalations']=evidence(s,i)
        out['plans']=s.s.get('decisions',{})
        out['item']=s.s['items'].get(i.get('focus'))
    if k=='MODEL':
        if i['level']=='choice':
            out['skill']='ocs-response'
            out['pending']=s.s['pending']
        else:
            out['skill']='ocs-strategy' if i['level'] in ('L4','ORG','L3','L2') else 'ocs-tactics'
    elif k in ('EXECUTE','ADVANCE','RECOVER'):
        out['skill']='ocs-response' if k=='EXECUTE' and i.get('mode')=='resume' else 'ocs-tactics'
        out['approval_required']=True
    elif k in ('STOP','SETTLE'):
        out['skill']='ocs-review'
    elif k=='WAIT':
        out['approval_required']=True
        if i.get('to')=='player' and (i.get('pending') or {}).get('actor')==s.s['side']:
            out['skill']='ocs-response'
    return out

def check_answer(state,pending,answer):
    need(pending and pending==state['pending'] and pending.get('actor')==state['side'],
         'Not our current decision')
    need(answer is not None,'Missing answer')
    options=pending.get('choices')
    if options is not None:
        need(isinstance(options,list) and any(canon(answer)==canon(x) for x in options),
             'Answer outside current choices')

def allowed(r,names):
    extra=set(r)-set(names.split())-{'id'}
    need(not extra,'Unsupported fields: '+str(sorted(extra)))

def set_directions(s,plan):
    if s.s['links'].get('plan'):
        return
    ids=plan.get('directions',s.s['directions'])
    need(isinstance(ids,list) and ids and all(isinstance(x,str) and x for x in ids)
         and len(set(ids))==len(ids),'Use unique direction IDs')
    if ids!=s.s['directions']:
        s.s['directions']=ids
        for key in s.required():
            if key.startswith(('L3:','L2:')):
                s.invalidate(key,['directions_changed'])

def propose(s,i,r):
    allowed(r,'proposal evidence children tasks escalate wait cache_review')
    r=scheduler.reuse.prepare(s,i,r)
    level=i['level']
    if s.s['links'].get('memory'):
        m=wire.mem()[0].get(s.s['links']['memory'])
        need(m['seq']==s.s['facts'].get('memory.seq') and m['snapshot']==i['snapshot'],
             'Stale model request. Reconcile memory and the open instruction before continuing.')
    need(sum(x in r for x in ('proposal','escalate','wait'))==1,'Choose proposal, escalate or wait')
    if 'escalate' in r:
        allowed(r,'escalate')
        e=r['escalate']
        targets=e['threatens']
        need(isinstance(targets,list) and targets,'Need exact threatened plan IDs')
        need(all(t in s.required()+['player'] for t in targets),'Use current plan keys or player')
        rank=scheduler.RANK
        need(all(t=='player' or level=='choice' or rank.index(t.split(':')[0])<rank.index(level) for t in targets),
             'Escalate only to a higher authority')
        return s.report(r)
    if 'wait' in r:
        allowed(r,'wait')
        need(any(r['wait']['wake'].get(k) for k in ('facts','events','after')),'Specify wake condition')
        return s.report(r)
    need(r.get('evidence') and r.get('proposal') is not None,'Cite evidence and supply a proposal')
    need(not (level=='L3' and s.s['links'].get('plan')),'Use l3 with a board reply')
    plan=r['proposal']
    if level=='choice':
        check_answer(s.s,s.s['pending'],plan)
    else:
        need(isinstance(plan,dict) and all(plan.get(k) for k in ('objective','success','deadline')),
             'Need objective, success and deadline')
    # This check covers structure only. VASSAL legality and approvals are separate.
    q=dict(id=i['id'],proposal=plan,candidate=plan,check={'ok':True,'scope':'structure'},
           basis=r['evidence'])
    if 'cache_review' in r:q['cache_review']=r['cache_review']
    kids=r.get('children',[])
    if 'children' in r:
        need(level in ('L2','L1') and isinstance(kids,list) and kids,'Children require L2 or L1')
        child='L1' if level=='L2' else 'L0'
        ids=set(s.s['items'])|set(s.required())|{'pending'}
        for item in kids:
            allowed(item,'objective watch sop priority topics assets tags memory')
            need(isinstance(item['id'],str) and item['id'] and item['id'] not in ids and item.get('objective'),'Duplicate or empty child')
            ids.add(item['id'])
            w=item.setdefault('sop',[i['clock']['sop']]*2)
            need(len(w)==2 and i['clock']['sop']<=w[0]<=w[1]<len(s.s['sop']),'Invalid window')
            item.update(level=child,kind='task',parent=i['focus'])
            if s.s.get('goals'):
                import adjudicate
                spec=adjudicate.bound(s.s,item['id'])
                if spec:
                    need(spec['level']==child,'Acceptance level does not match child')
                    item.update(needs='tool',tool='acceptance')
        q['items']=kids
    if level=='L1':
        need(kids,'Decompose into L0 or escalate/wait')
        q['done']=True # dispatch complete, no claim of objective success
    if level=='L0':
        tasks=r.get('tasks')
        need(isinstance(tasks,list) and tasks and all(isinstance(t,dict) and t.get('op') for t in tasks),'L0 requires tasks')
        q['batch']={'tasks':tasks}
        q['candidate']=q['batch']
        need(not any(k.startswith('_') for t in tasks for k in t),'No private executor fields')
    else:need('tasks' not in r,'Only L0 may submit tasks')
    if level=='ORG':set_directions(s,plan)
    s.s.setdefault('decisions',{})[i['focus']]=dict(proposal=plan,evidence=r['evidence'],id=i['id'])
    s.report(q,host=True)

def apply(s,op,r):
    i=s.s['open']
    need(i and r.get('id')==i['id'],'Read current instruction first. Wrong or stale id')
    k=i['kind']
    if op=='submit':
        need(k=='MODEL','Not a model request')
        propose(s,i,r)
    elif op=='confirm':
        need(k in ('WAIT','STOP','SETTLE'),'Not a human decision')
        allowed(r,'source decision publish proceed continue stop final')
        need(str(r.get('source','')).strip(),'Cite the actual approval')
        if k=='WAIT':
            choice=i['choice']
            need(i['to'] in ('player',s.s['side']) or choice=='ruling',
                 'A separate verified handback is required for the other side.')
            need(choice!='segment','Use a verified handback in the native loop')
            if choice=='plan':
                need(not s.s['links'].get('plan'),'Supply an updated board via board')
                need(isinstance(r.get('publish'),dict) and r['publish'],'Provide the approved plan')
                if i['key']=='ORG':set_directions(s,r['publish'])
                s.s.setdefault('decisions',{})[i['key']]=dict(proposal=r['publish'],source=r['source'])
            elif choice=='unresolved':need(r.get('proceed') is True,'Need explicit waiver')
            elif choice=='ruling':need(r.get('decision') is not None,'Need actual actor decision')
            else:check_answer(s.s,i.get('pending'),r.get('decision'))
        if k=='STOP':need(i.get('reason')!='终局','Game ended')
        s.report(r)
    elif op=='survey':
        need(k in ('SURVEY','CLOSE','TOOL'),'No survey/check requested')
        allowed(r,'basis facts invalidate events resolve assessment')
        need(r.get('basis'),'Supply actual tool observations')
        if s.s.get('goals'):
            import adjudicate
            need(k!='TOOL' or not adjudicate.bound(s.s,i['item']),'Bound tool requires verified index')
            r=adjudicate.close(s,i,r)
        need(not any(k.startswith(('memory.','board.','basis:','plan:','ruling:')) for k in r.get('facts',{})),
             'System facts can only be synchronized by their owning tool')
        need(not any(k.startswith(('plan:','answer:')) for k in r.get('events',[])),
             'Reserved event prefix')
        if k=='CLOSE':
            need(set(i['unresolved'])==set(r.get('resolve',{})),'Resolve exactly the open items')
            need(not any(x.get('status')=='waiting' or x.get('chain') and x.get('status')=='blocked'
                         for x in s.s['items'].values()),'Unresolved chain')
        else:need('resolve' not in r,'May resolve only on CLOSE')
        need(all(x in s.required() for x in r.get('invalidate',[])),'Unknown plan')
        r['status']='ok'
        s.report(r)
    else:raise ValueError('Unsupported operation')

def main(a):
    if a.op=='start':start(a)
    s=session(a.folder)
    try:
        if a.op=='run':
            resume_handback(s)
        if a.op in ('submit','survey','confirm'):
            r=read(a.input)
            i=s.s['open'] or {}
            if (a.op=='submit' and i.get('level')=='L0' and i.get('id')==r.get('id')
                    and s.s['permission']=='execute' and s.s['links'].get('memory')
                    and any(t.get('op')=='move' for t in r.get('tasks',[]))):
                from vsav import stage
                m=wire.mem()[0].get(s.s['links']['memory'])
                source=Path(m['batches'][-1]['root'])/'turn.vsav' if m['batches'] else Path(m['origin']['vsav'])
                order=dict(id='Draft',sha256=i['snapshot'],authority=[s.s['side']],tasks=r['tasks'])
                seg=stage(source,a.profile,order,a.finish)
                if seg['status']!='CHECKPOINT' or seg['remaining']:
                    return dict(instruction=i,segment=seg,published=False)
            apply(s,a.op,r)
        if a.op in ('board','l3'):
            i=s.s['open']
            need(i and a.id==i['id'],'Stale instruction')
            if a.op=='l3':
                res=wire.submit_l3(s,a.input)
            else:
                need(i['kind']=='WAIT' and i.get('choice')=='plan','Board update requires a plan decision')
                res=wire.use_board(s,a.input)
        if a.op=='review':out=review(s)
        elif a.op=='status':out=s.status()
        else:
            out=current(s)
            if a.op in ('board','l3'):out['board_report']={k:v for k,v in res.items() if k!='next'}
        s.db.commit()
        return out
    except Exception:
        s.db.rollback()
        raise
    finally:s.db.close()

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('op',choices=['start','run','submit','survey','confirm','status','review','board','l3'])
    p.add_argument('folder',type=Path)
    p.add_argument('input',nargs='?')
    p.add_argument('--id')
    p.add_argument('--memory',type=Path)
    p.add_argument('--plan',type=Path)
    p.add_argument('--trial',action='store_true')
    p.add_argument('--finish',action='store_true')
    p.add_argument('--profile',type=Path,default=CORE/'vassal/sector.json')
    try:
        a=p.parse_args()
        a.config=a.input
        emit(main(a))
    except Exception as e:
        emit(dict(error=str(e)),True)
        sys.exit(2)
