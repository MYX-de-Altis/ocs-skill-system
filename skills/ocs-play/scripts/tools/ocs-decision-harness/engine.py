"""Finite-horizon decision process. Position, allocations and pending decisions are state."""
import json, hashlib, copy, math, re
from collections import Counter
from offline import need, nat, cost, estimate

def digest(x):
    return hashlib.sha256(json.dumps(x,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()).hexdigest()

def prob(p):
    need(type(p) in (int,float) and 0<=p<=1,'probability outside [0,1]')
    return p

ROLES=['air','troops','reserve','guns','trucks','hq']

class Session:
    def __init__(self,scenario,frozen):
        self.d=scenario
        self.f=frozen
        self.g=scenario['goals']
        self.roster=frozen['roster']
        self.cfg=scenario['config']
        cfg=self.cfg
        for k in ('depth','width','strategy_width','strategy_depth','max_states'):
            need(nat(cfg[k])>0,k)
        for k in ('continuation','mass','min_help','strategy_floor'):prob(cfg[k])
        need(cfg['mode'] in ('top_k','mass','both') and cfg['mass']>0,'bad gate mode')
        need(all(type(x) in (float,int) and math.isfinite(x) and x>=0 for x in cfg['risk'].values()),'bad risk')
        self.pools={}
        self.line={}
        self.budgets={}
        assigned=set()
        total=Counter()
        need(sum(x['parent'] is None for x in self.g.values())==1,'require one strategy root')
        for gid,n in self.g.items():
            nat(n['deadline'])
            path=[]
            here=gid
            while here is not None:
                need(here not in path and here in self.g,'cyclic or invalid goal tree')
                path.append(here)
                parent=self.g[here]['parent']
                if parent is not None:
                    need(parent in self.g and nat(self.g[here]['deadline'])<=self.g[parent]['deadline'],'child deadline')
                here=parent
            path.reverse()
            self.line[gid]=path
            owner=[i for i in path if 'assets' in self.g[i]]
            need(len(owner)<=1,'nested accounts double count '+gid)
            if owner:self.pools[gid]=owner[0]
            if 'actions' in n:
                need(owner and len(set(n['actions']))==len(n['actions']),'actions need one asset pool and unique ids')
                need(set(n['actions'])<=set(scenario['actions']),'undefined action')
            if 'assets' not in n:continue
            a=n['assets']
            need(set(a)==set(ROLES+['sources']),'asset keys')
            all_ids=sum((a[k] for k in ROLES),[])
            need(len(set(all_ids))==len(all_ids) and not assigned.intersection(all_ids),'shared entity without exclusive pooling')
            assigned.update(all_ids)
            need(all(k in self.roster for k in all_ids),'unknown unit')
            for k,v in a['sources'].items():total[k]+=nat(v)
            self.budgets[gid]=a
        for k,v in total.items():
            item=self.roster[k]
            need(k not in assigned and item['name']=='Axis Supply','bad supply source')
            val=int(item['tail'][-1])
            need(1<=val<=8 and v<=[1,2,3,4,8,12,16,20][val-1],'source overcommitted '+k)
        for gid,n in self.g.items():
            need(nat(n['guard'])<=self.assets(gid,scenario['initial'])['t'],'reserve greater than allocation')

    def balance(self,pool,k,s):
        return self.budgets[pool]['sources'][k]-s['spent'].get(pool,{}).get(k,0)

    def assets(self,gid,s):
        pools=([self.pools[gid]] if gid in self.pools else [p for p in self.budgets if gid in self.line[p]])
        out={k:sum((self.budgets[p][k] for p in pools),[]) for k in ROLES}
        sources=Counter()
        for p in pools:
            for k in self.budgets[p]['sources']:
                left=self.balance(p,k,s)
                need(left>=0,'negative pool')
                sources[k]+=left
        out['air']=[x for x in out['air'] if x not in s['used_air']]
        out['sources']=dict(sources)
        out['t']=sum(sources.values())
        out['pools']=pools
        out['counts']={k:len(out[k]) for k in ROLES}
        return out

    def strategy(self,s):
        tree={}
        for gid,n in self.g.items():
            reasons=[]
            if len(self.line[gid])-1>self.cfg['strategy_depth']:reasons.append('战略深度上限')
            if s['stopped']:reasons.append('暂停 · '+s['stopped'])
            for h in self.line[gid]:
                item=self.g[h]
                if s['tick']>item['deadline']: reasons.append('已过期 '+h)
                if not all(s.get(k)==v for k,v in item.get('when',{}).items()): reasons.append('前提未满足 '+h)
            if not n.get('actions'):reasons.append('仅规划，未接入战术')
            tree[gid]={**n,'assets':self.assets(gid,s),'remaining':n['deadline']-s['tick'],'blocked':reasons}
        return tree

    def position(self,k,s):
        return s['positions'].get(k,self.roster[k]['start'])

    def options(self,gid,s):
        n=self.g[gid]
        pool=self.pools[gid]
        assets=self.assets(gid,s)
        allowed=set(assets['troops']+assets['guns']+assets['hq']+assets['trucks'])
        valid=[]
        blocked={}
        for i in n['actions']:
            a=copy.deepcopy(self.d['actions'][i])
            a.update(id=i,account=pool)
            reasons=[]
            if not all(s.get(k)==v for k,v in a.get('when',{}).items()):reasons.append('状态前提')
            if a.get('pending'):reasons.append(a['pending'])
            if a.get('verified',True) is not True:reasons.append('待核规则')
            if s['tick']+nat(a['slots'])>n['deadline']:reasons.append('超过时间限制')
            if a['type']=='hip':
                need(a['roll']['type']=='hip','expected barrage table')
                planes=[x for x in a['pool']if x in assets['air'] and self.position(x,s)==a['from']]
                a['air']=planes[:1]
                if not planes:reasons.append('无同基地可用飞机')
                if a['observer'] not in allowed or self.position(a['observer'],s)!=a.get('spot_hex','B19.26'):reasons.append('缺观察')
                if s['dg']:reasons.append('本方案达到 DG 即收手')
            if a['type']=='ground':
                need(a['units'] and len(a['natural_entry'])==len(a['units']),'check natural entry per unit')
                need(a.get('cost',{}).get('attack_steps',0)>0,'ground attack supply missing')
                profile='reduced' if s['loss'] else 'dg' if s['dg'] else 'fresh'
                if s['loss']>1:reasons.append('缺适用战力表')
                a['roll']={'type':'crt','profile':profile}
                if max(a['natural_entry'])>3:reasons.append('自然进入费超限')
                if len({self.roster[k]['stack'] for k in a['units']})!=1:reasons.append('阶段起点不同堆')
                if any(a.get('mp',{}).get(k,0)<3 for k in a['units']):reasons.append('突袭费不足')
            if a['type']=='cover' and s['cover']:reasons.append('已留守')
            units=a.get('units',[])
            if not set(units)<=allowed or len(set(units))!=len(units):reasons.append('未分配、重复或仍在后备')
            if not set(a.get('air',[]))<=set(assets['air']):reasons.append('飞机已用或未分配')
            if any(self.position(k,s)!=a['from'] for k in units if 'from'in a):reasons.append('起点不符')
            c=cost(a)
            if not set(c['mp'])<=set(units) or any(not 0<=x<=s['mp_left'].get(k,-1) for k,x in c['mp'].items()):
                reasons.append('MP 不足或未登记')
            if c['t'] and assets['sources'].get(a.get('source'),0)<c['t']:reasons.append('来源余量不足')
            if any(self.assets(h,s)['t']-c['t']<self.g[h]['guard'] for h in self.line[gid]):reasons.append('侵占保留补给')
            if reasons:
                blocked[i]=dict(label=a['label'],why=reasons)
                continue
            a['inputs']=a.get('cost',{})
            stat=estimate(self.f,a)
            if a['type']=='ground':stat['table']=self.f['ground'][profile]
            valid.append({**a,**stat})
        return valid,blocked

    def update(self,s,gid,a,outcome):
        need(outcome in a['transitions'],'outcome outside support')
        t=copy.deepcopy(s)
        t['goal']=gid
        c=a['cost'] if 'parts' in a['cost'] else cost(a)
        if c['t']:
            account=t['spent'].setdefault(a['account'],{})
            account[a['source']]=account.get(a['source'],0)+c['t']
        t['tick']+=c['slots']
        t['enemy_T']+=c['opponent_t']
        t['used_air']=sorted(t['used_air']+c['air'])
        for k,v in c['mp'].items():t['mp_left'][k]-=v
        if a['type']=='hip':
            if outcome.endswith('_flak'):t['damaged']=sorted(t['damaged']+c['air'])
            event=outcome.split('_')[0]
            if event in ('loss','dg'):t['dg']=True
            if event=='loss':
                t['loss']+=1
                t['stopped']='空袭损步，待核苏方分损及剩余战力'
        elif a['type']=='ground':
            t['stopped']='地面战果待分配，未判让格或推进'
            t['crt_group']=outcome
        elif a['type']=='cover':
            t['cover']=True
            t['positions'][a['units'][0]]=a['target']
            t['mp_left'][a['units'][0]]=0
        elif a['type']=='stop':
            t['stopped']='转入后续规划'
        elif a['type']=='custom':
            delta=a['effects'][outcome]
            need(not set(delta).intersection(('spent','tick','goal','used_air','damaged','mp_left','enemy_T','positions')),'cannot override resource ledger')
            t.update(delta)
        else:raise ValueError('unsupported action')
        return t

    def request(self,s):
        tree=self.strategy(s)
        frontier=[k for k,n in tree.items()if not n['blocked']]
        node=dict(state=s,goals=tree,eligible=frontier,nodes=[],roster=self.roster,
                  config=self.cfg,setup_sha=self.f['setup_sha'],case_sha=digest([self.d,self.f]),
                  assumptions=self.d['assumptions'])
        # Stage 1: strategic focus is chosen before generating any tactic descendants.
        node['token']=digest(node)
        return node

    def shortlist(self,packet,scores):
        need(set(scores)==set(self.g),'one feasibility per goal required')
        for i,q in scores.items():
            prob(q['p'])
            need(q['why'].strip(),'missing strategic evidence '+i)
        return sorted([i for i in packet['eligible'] if scores[i]['p']>=self.cfg['strategy_floor']],
                      key=lambda i:(-scores[i]['p'],i))[:self.cfg['strategy_width']]

    def begin(self,packet,decision):
        need(decision['token']==packet['token'],'stale strategy review')
        shortlist=self.shortlist(packet,decision['scores'])
        choose=decision['choose']
        need(decision['reason'].strip(),'missing focus reason')
        need((choose is None and not shortlist)or choose in shortlist,'focus outside shortlist')
        frontier=[] if choose is None else [(choose,packet['state'])]
        return dict(start=packet,decision=decision,shortlist=shortlist,levels=[],frontier=frontier)

    def level(self,ctx):
        unique={}
        depth=len(ctx['levels'])+1
        for gid,s in ctx['frontier']:
            k=digest([gid,s])[:16]
            if k in unique:continue
            acts,blocked=self.options(gid,s)
            for a in acts:
                for e,b in a['transitions'].items():
                    ns=self.update(s,gid,a,e)
                    target=a.get('next_goal',{}).get(e,a.get('next_goal',{}).get('*',gid))
                    stop=ns['stopped'] or self.strategy(ns)[target]['blocked']
                    b.update(state=ns,goal=target,child=None if stop or depth>=self.cfg['depth'] else digest([target,ns])[:16])
            unique[k]=dict(id=k,goal=gid,state=s,assets=self.assets(gid,s),actions=acts,blocked=blocked)
        need(sum(len(x['nodes'])for x in ctx['levels'])+len(unique)<=self.cfg['max_states'],'state cap reached, lower depth/width and replan')
        req=dict(start=ctx['start']['token'],focus=ctx['decision'],depth=depth,nodes=list(unique.values()),
                 context={k:ctx['start'][k]for k in ('goals','config','roster','assumptions')})
        req['token']=digest(req)
        return req

    def gate(self,actions,answers,cfg=None):
        cfg=cfg or self.cfg
        need(set(answers)=={x['id']for x in actions},'score each legal action exactly once')
        for a in actions:
            r=answers[a['id']]
            need(r['reason'].strip(),'missing rationale')
            need(set(r['help'])==set(a['transitions']),'missing outcome judgment')
            prob(r['mass'])
            a['help']=sum(b['p']*prob(r['help'][e])for e,b in a['transitions'].items())
            a.update(model=r,kept=False)
        if not actions:return []
        need(abs(sum(a['model']['mass'] for a in actions)-1)<1e-7,'policy mass must sum to one')
        actions.sort(key=lambda a:(-a['model']['mass'],-a['help'],a['id']))
        total=0
        keep=[]
        for a in actions:
            if a['help']<cfg['min_help']:a['reason']='帮助度低于门槛'
            elif cfg['mode'] in ('top_k','both') and len(keep)>=cfg['width']:a['reason']='宽度上限'
            elif cfg['mode'] in ('mass','both') and total+1e-10>=cfg['mass']:a['reason']='累计权重已达标'
            else:
                a['kept']=True
                keep.append(a)
                total+=a['model']['mass']
        return keep

    def advance(self,ctx,req,reply):
        need(req['token']==reply['token'],'stale tactical review')
        need(set(reply['ratings'])=={n['id']for n in req['nodes']},'state review missing')
        nodes=copy.deepcopy(req['nodes'])
        frontier=[]
        for n in nodes:
            keep=self.gate(n['actions'],reply['ratings'][n['id']])
            n['retained_mass']=sum(a['model']['mass'] for a in keep)
            for a in keep:
                for b in a['transitions'].values():
                    if b['child']:frontier.append((b['goal'],b['state']))
        ctx['levels'].append(dict(depth=req['depth'],nodes=nodes))
        ctx['frontier']=frontier

    def solve(self,ctx):
        need(not ctx['frontier'],'unreviewed nodes')
        solved={}
        risk=self.cfg['risk']
        for layer in reversed(ctx['levels']):
            for n in layer['nodes']:
                for a in n['actions']:
                    t=a['cost']
                    lost=sum(v['p']for key,v in a['transitions'].items()if key.endswith('_flak'))
                    # Ground risk includes every CRT row with an attacker mandatory loss.
                    bank=a.get('table',{})
                    al=sum(count*int(re.search(r'AL(\d+)',raw)[1]) for raw,count in bank.get('outcome_ways',{}).items()
                           if re.search(r'AL(\d+)',raw))/bank.get('denominator',1)
                    penalty=t['t']*risk['t']+t['sorties']*risk['sortie']+lost*risk['air_hit']+al*risk['attacker_loss']+t['slots']*risk['slot']
                    a.update(air_hit=lost,attacker_loss=al,penalty=penalty)
                    if not a['kept']:continue
                    value=-penalty
                    total_t=t['t']
                    total_air=t['sorties']
                    for e,b in a['transitions'].items():
                        nxt=solved[b['child']]['best'] if b['child'] else None
                        p=a['model']['help'][e]
                        k=self.cfg['continuation'] if nxt else 0
                        value+=b['p']*((1-k)*p+k*(nxt['value'] if nxt else 0))
                        if nxt:
                            b['follow']=nxt['label']
                            total_t+=b['p']*nxt['expected_t']
                            total_air+=b['p']*nxt['expected_air']
                    a.update(value=value,expected_t=total_t,expected_air=total_air)
                n['best']=max((a for a in n['actions']if a['kept']),key=lambda a:(a['value'],-a['expected_t'],-a['expected_air']),default=None)
                solved[n['id']]=n
        ctx['best']=ctx['levels'][0]['nodes'][0]['best'] if ctx['levels']else None
        return ctx

