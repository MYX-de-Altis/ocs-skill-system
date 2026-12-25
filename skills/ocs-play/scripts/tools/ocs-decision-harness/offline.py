"""Local cost and exact probability calculator. No RNG. No saved-game writes."""
from fractions import Fraction as F
from itertools import product
from collections import Counter
from pathlib import Path
import json, argparse, re, math

def read(p):
    return json.loads(Path(p).read_text(encoding='utf-8-sig'))

def need(ok,msg):
    if not ok: raise ValueError(msg)

def nat(x):
    need(type(x) is int and x>=0,'non-negative integer required')
    return x

def cost(a):
    c=a.get('inputs',a.get('cost',{}))
    need(set(c)<=set('formations singles attack_steps barrage_t feed_re refit_t other_t defender_re'.split()),'unknown cost item')
    air=a.get('air',[])
    need(len(set(air))==len(air),'aircraft repeated')
    feed=[F(str(x))for x in c.get('feed_re',[])]
    need(all(x>0 for x in feed),'RE groups must be positive')
    parts={'fuel':4*nat(c.get('formations',0))+nat(c.get('singles',0)),
           'attack':nat(c.get('attack_steps',0)), 'barrage':nat(c.get('barrage_t',0)),
           'feed':sum(math.ceil(r/2) for r in feed),'refit':nat(c.get('refit_t',0)),
           'other':nat(c.get('other_t',0))}
    re_=F(str(c.get('defender_re',0)))
    need(re_>=0,'bad defending RE')
    return dict(parts=parts,t=sum(parts.values()),sorties=len(air),air=air,
                opponent_t=0 if re_==0 else 1 if re_<=1 else 2,mp=a.get('mp',{}),slots=nat(a.get('slots',1)))

def dice(n,target,mod=0):
    need(type(n)is int and 1<=n<=6,'only 1..6 d6')
    return F(sum(sum(d)+mod>=target for d in product(range(1,7),repeat=n)),6**n)

def outcomes(f,method):
    kind=method['type']
    dist=Counter()
    if kind=='hip':
        # One full-strength plane. Resolve flak first, then use its actual barrage column.
        hit=dice(2,11,method.get('flak',0))
        for damaged,prob in ((False,1-hit),(True,hit)):
            b=f['air'][str(method['reduced' if damaged else 'strength'])]
            need(sum(b['ways'].values())==36,'barrage table must total 36')
            for result,n in b['ways'].items():
                need(result in ('-','DG','1/2','1'),'unsupported barrage result')
                for half in (0,1):
                    effect='miss' if result=='-' else 'loss' if result=='1' or (result=='1/2' and half) else 'dg'
                    dist[effect+('_flak' if damaged else '')]+=prob*F(n,72)
    elif kind=='crt':
        bank=f['ground'][method['profile']]
        need(sum(bank['outcome_ways'].values())==bank['denominator'],'inconsistent CRT')
        for raw,n in bank['outcome_ways'].items():
            loss=re.search(r'\bDL(\d+)',raw)
            outcome='dl2' if loss and int(loss[1])>=2 else 'dl1' if loss else 'al' if 'AL' in raw else 'other'
            dist[outcome]+=F(n,bank['denominator'])
    elif kind=='threshold':
        p=dice(method['n'],method['target'],method.get('mod',0))
        dist.update(ok=p,fail=1-p)
    elif kind=='certain':
        dist['done']=F(1)
    else:
        raise ValueError('unknown probability model '+kind)
    need(sum(dist.values())==1 and min(dist.values())>=0,'transition mass not conserved')
    return {k:v for k,v in sorted(dist.items()) if v}

def estimate(f,a):
    dist=outcomes(f,a['roll'])
    target=a['expect']
    need(set(target)<=({k.split('_')[0] for k in dist}|{'dl2','dl1','al','other','ok','fail'}),'invalid event label')
    p=sum((v for k,v in dist.items()if k.split('_')[0]in target),F(0))
    return dict(cost=cost(a),event=a['criterion'],p=float(p),exact=str(p),
                transitions={k:dict(p=float(v),exact=str(v))for k,v in dist.items()})

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('freeze')
    ap.add_argument('actions',help='JSON action list or a request.json containing nodes')
    a=ap.parse_args()
    d=read(a.actions)
    snapshot=read(a.freeze)
    def calc(actions):
        return {x['id']:estimate(snapshot,x)for x in actions}
    if isinstance(d,dict):
        need(d.get('nodes'),'provide a tactics request or an action list')
        result={n['id']:calc(n['actions']) for n in d['nodes']}
    else:result=calc(d)
    print(json.dumps(result,ensure_ascii=False,indent=2))

