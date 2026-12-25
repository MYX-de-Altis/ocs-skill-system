"""Independent offline sessions: model-in-the-loop frames and bounded policy experiments."""
import argparse, random, math, io, sys
from pathlib import Path
from contextlib import redirect_stdout
from ocs import CORE, need, read, emit, signature
sys.path.insert(0,str(CORE))
import run
from engine import Session

def episode(game,goal,target,limit,policy,rng,explore):
    state=game.d['initial']
    trace=[]
    cost=0
    for _ in range(limit):
        if state.get(target) or game.strategy(state)[goal]['blocked']:break
        actions=game.options(goal,state)[0]
        if not actions:break
        key=signature(state)
        values=policy.get(key,{})
        n=sum(v[0] for v in values.values())
        def score(a):
            count,total=values.get(a['id'],[0,0])
            if not count:return float('inf') if explore else -float('inf')
            return total/count+(math.sqrt(2*math.log(1+n)/count) if explore else 0)
        a=max(actions,key=score)
        x=rng.random()
        need(abs(sum(v['p'] for v in a['transitions'].values())-1)<1e-7,'Bad transition weights')
        for event,branch in a['transitions'].items():
            x-=branch['p']
            if x<=0:break
        t=a['cost']
        risk=game.cfg['risk']
        cost+=t['t']*risk['t']+t['slots']*risk['slot']+t['sorties']*risk['sortie']
        if event.endswith('_flak'):cost+=risk['air_hit']
        trace.append([key,a['id'],event])
        state=game.update(state,goal,a,event)
    success=state.get(target) is True
    reward=int(success)-cost
    if explore:
        for k,aid,_ in trace:
            cell=policy.setdefault(k,{}).setdefault(aid,[0,0])
            cell[0]+=1
            cell[1]+=reward
    return dict(success=success,reward=reward,trace=trace,stop=state.get('stopped'))

def train(a):
    need(1<=a.rounds<=2000 and 20<=a.holdout<=1000 and 1<=a.limit<=8,'Out of training bounds')
    d,f=read(a.case/'scenario.json'),read(a.case/'freeze.json')
    game=Session(d,f)
    need(type(d['initial'].get(a.target))==bool and not d['initial'][a.target],'Need an initially false Boolean metric')
    need(not game.strategy(d['initial'])[a.goal]['blocked'],'Goal blocked')
    spec=dict(case=signature([d,f]),goal=a.goal,target=a.target,limit=a.limit,scoring='indicator - T/slot/sortie/flak costs v1')
    prior=read(a.prior) if a.prior else {}
    if prior:
        need(prior['spec']==spec and prior['accepted'],'Only adopt a compatible validated proposal')
        need(a.seed not in prior['seeds'],'Choose new evidence for the next experiment')
    base=prior.get('policy',{})
    learned={k:{n:list(v) for n,v in row.items()} for k,row in base.items()}
    def sim(table,tag,idx,exp=False):
        rng=random.Random(signature([a.seed,tag,idx]))
        return episode(game,a.goal,a.target,a.limit,table,rng,exp)
    for j in range(a.rounds):sim(learned,'train',j,True)
    tests=[(sim(base,'test',j),sim(learned,'test',j)) for j in range(a.holdout)]
    delta=[y['reward']-x['reward'] for x,y in tests]
    mean=sum(delta)/len(delta)
    se=math.sqrt(sum((v-mean)**2 for v in delta)/len(delta)/(len(delta)-1))
    def stats(k):
        return {x:sum(pair[k][x] for pair in tests)/len(tests) for x in ('success','reward')}
    report=dict(spec=spec,simulated=True,seeds=prior.get('seeds',[])+[a.seed],train=a.rounds,
                held_out=len(tests),baseline=stats(0),challenger=stats(1),mean_delta=mean,
                paired_se=se,accepted=mean>2*se and stats(1)['success']>=stats(0)['success'],
                example=tests[0],policy=learned,
                scope='Offline proxy only. Baseline falls back to first eligible action. No campaign changes.')
    a.folder.mkdir(parents=True,exist_ok=False)
    run.write(a.folder/'experiment.json',report)
    run.write(a.folder/'pairs.json',tests)
    report.pop('policy')
    return report

def frames(a):
    with redirect_stdout(io.StringIO()):
        if a.op=='new':run.init(a.case,a.folder)
        if a.op=='submit':run.commit(a.folder,read(a.reply))
        if a.op=='sample':
            _,old=run.load(a.folder)
            q=old['request']
            need(old['mode']=='observe' and q['token']==a.reply,'Only the current simulation observation may be sampled')
            action=q['best']
            x=random.Random(signature([a.seed,q['token']])).random()
            need(abs(sum(v['p'] for v in action['transitions'].values())-1)<1e-7,'Bad transition weights')
            for event,branch in action['transitions'].items():
                x-=branch['p']
                if x<=0:break
            run.commit(a.folder,dict(kind='observe',token=q['token'],action=action['id'],outcome=event,
                                     evidence='OFFLINE sample only, seed='+str(a.seed)))
        _,r=run.load(a.folder)
        run.outputs(a.folder,r)
        if a.op!='status':run.render(a.folder)
    return dict(simulated=True,mode=r['mode'],steps=r['steps'],token=r['request']['token'],
                frame=str(a.folder/'frames'/('%04d'%r['steps'])),dashboard=str(a.folder/'index.html'),
                observed=[c['observation']['event'] for c in r['history'] if 'observation' in c])

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('op',choices=['new','submit','status','sample','train'])
    p.add_argument('folder',type=Path)
    p.add_argument('reply',nargs='?')
    p.add_argument('--case',type=Path,default=CORE/'bridge')
    p.add_argument('--goal',default='prep')
    p.add_argument('--target',default='dg')
    p.add_argument('--limit',type=int,default=3)
    p.add_argument('--seed',type=int,default=42)
    p.add_argument('--rounds',type=int,default=160)
    p.add_argument('--holdout',type=int,default=100)
    p.add_argument('--prior',type=Path)
    a=p.parse_args()
    try:emit(train(a) if a.op=='train' else frames(a))
    except Exception as e:
        emit(dict(error=str(e)),True)
        sys.exit(2)
