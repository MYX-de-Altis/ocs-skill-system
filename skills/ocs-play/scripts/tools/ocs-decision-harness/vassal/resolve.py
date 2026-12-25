"""Parameter-level resolution. Each stage commits to the shadow board before reading the next."""
from copy import deepcopy
from collections import Counter
import math
import re
from field_ops import Field, clock, other, distance, attrition, MOVE, COMBAT, ALLOWED, WINDOW
from native import require
from actions import crt
from analysis_tools.probability import modifiers, flak, FACILITY

class Wait(Exception):
    pass

def query(board,profile,previous,d):
    q=d['op']
    if q=='next':
        return clock(board.phase,previous.get('first') or profile.get('first'),previous.get('pending'),d.get('authority',[]))
    state=deepcopy(previous.get('field',{}))
    f=Field(board,profile,state)
    f.refresh()
    if q=='hex':
        return f.describe(d['hex'])
    if q=='unit':
        return f.stats(d['unit'])
    if q=='route':
        ways=f.route(d['unit'])
        if 'target' in d:
            return dict(reachable=d['target'] in ways,route=ways.get(d['target']))
        return ways
    if q=='supply':
        return f.supply(d['unit'],d['source'],d.get('hq'),d.get('trace',False))
    raise ValueError('unknown field query')

class Resolver(Field):
    def __init__(self,plan,intent,previous):
        self.plan=plan
        self.d=intent['order']
        self.auth=self.d['authority']
        require(isinstance(self.auth,list) and all(x in ('Axis','Allied') for x in self.auth),'invalid authority')
        self.prefix=self.d['id']
        require(re.fullmatch(r'[A-Za-z0-9_-]+',self.prefix),'bad order id')
        self.actions=[]
        self.report=[]
        self.fixture=self.d.get('test',False)
        require(type(self.fixture)==bool and (self.fixture or not {'rolls','setup_phase'}.intersection(self.d)),
                'only isolated tests may calibrate SoP or prescribe dice')
        self.rolls=self.d.get('rolls',{})
        self.policy=self.d.get('decisions',{})
        self.seq=0
        state=deepcopy(previous.get('field',{}))
        if state:
            require(state['profile']==intent['profile_sha'] and state['test']==self.fixture,'sector or test/live mismatch')
            require(state['phase']==plan.b.phase,'new phase requires new field context')
        super().__init__(plan.b,intent['profile'],state)
        self.refresh()
        self.todo=self.s.pop('queue',[])
        self.s.update(test=self.fixture,profile=intent['profile_sha'])
        if 'setup_phase' in self.d:
            require(not previous and self.phase==0 and intent['origin']==self.p['setup_sha'],'fixture only on original setup')
            self.note('TEST ONLY. Independent fixture. Prior turn phases not played.')
            self.emit('phase',expected=0,next=self.d['setup_phase'],first=self.first,sync_reason='isolated test fixture')
            self.phase=self.b.phase
        self.first=plan.first or self.first
        self.s.update(first=self.first,phase=self.phase)
        self.plan.first=self.first
        self.actor=clock(self.phase,self.first)['actor']
        if plan.pending:
            pending=plan.pending
            require(self.todo and not self.d.get('tasks') and pending['side'] in self.auth,'wrong side or new tasks before resume')
            require('answer' in self.d,'missing answer')
            self.emit('resume',pending=pending,decision={'answer':self.d['answer']})
            self.todo[0].setdefault('_answers',{})[pending['key']]=self.d['answer']
        else:
            require(self.d.get('tasks') and not self.todo,'need tasks')
            for t in self.d['tasks']:
                require(t['op'] in ALLOWED.get(WINDOW[self.phase],[]) and all(not x.startswith('_') for x in t),
                        'unsupported task or wrong phase '+t['op'])
                self.todo.append(dict(t,_stage='start'))
        self.note(('TEST ' if self.fixture else '')+'order '+self.prefix+' '+WINDOW[self.phase])

    def emit(self,action,**params):
        key=self.prefix+'.'+str(len(self.actions)+1)
        a=dict(action=action,event=key,**params)
        self.plan.compile([a])
        self.actions.append(a)
        if action in ('marker','move','spend','receive','transfer'):
            self.refresh()
        return self.plan.history[key]

    def note(self,text,**detail):
        self.report.append(dict(text=text,**detail))
        self.emit('note',text=text,**detail)

    def roll(self,label,n):
        self.seq+=1
        kw=dict(source='local')
        if self.rolls:
            require(str(self.seq) in self.rolls,'missing test roll '+str(self.seq))
            kw=dict(dice=self.rolls[str(self.seq)])
        return self.emit('roll',count=n,purpose=label,**kw)['dice']

    def ask(self,t,side,key,choices=None):
        answers=t.setdefault('_answers',{})
        if key in answers:
            value=answers[key]
        elif side in self.auth and key in self.policy.get(side,{}):
            value=self.policy[side][key]
            answers[key]=value
        else:
            self.wait(side,key,choices)
        if choices is not None:
            if value not in choices:
                del answers[key]
                self.wait(side,key,choices)
        return value

    def wait(self,side,key,choices=None):
        self.emit('checkpoint',pending=dict(side=side,key=key,actor=side,choice=key,combat=self.prefix,
                                          choices=choices,stage=self.todo[0]['_stage'],
                                          target=self.todo[0].get('target')))
        raise Wait()

    def execute(self):
        try:
            while self.todo:
                t=self.todo[0]
                step=t['_stage']
                nxt=getattr(self,'do_'+step)(t)
                if nxt:
                    t['_stage']=nxt
                else:
                    self.todo.pop(0)
        except Wait:
            self.s['queue']=self.todo
        self.s['summary']=self.report
        self.s['next']=clock(self.phase,self.first,self.plan.pending,self.auth)
        return self.actions,self.s

    def do_start(self,t):
        if not t.get('_declared'):
            if self.actor not in self.auth:
                self.ask(t,self.actor,'authorize',[True])
            t['_declared']=True
        op=t['op']
        h=t.get('target')
        if t.get('when'):
            require(t['when'] in ('dg','occupied'),'unknown condition')
            if not self.group(h,other(self.actor)) or (t['when']=='dg' and not self.markers(h,'DG '+other(self.actor))):
                self.note('condition not met',task=op,hex=h)
                return
        self.note('declare '+op,hex=h,participants=t.get('units',[]),side=self.actor)
        return {'move':'move','supply_check':'supply','regular':'attack','overrun':'attack',
                'barrage':'gun'}.get(op,'sortie')

    def change(self,k,field,value):
        old=self.unit(k)['state'][field]
        if old!=value:
            self.emit('set_state',id=self.unit(k)['id'],state=field,value=value,**{'from':old})

    def walk(self,keys,path):
        require(keys and path,'empty move')
        self.emit('move',ids=[self.unit(k)['id'] for k in keys],path=path)

    def mark(self,h,name,remove=False):
        matches=self.markers(h,name)
        if remove:
            for k in matches:
                self.emit('marker',operation='remove',id=k)
        elif not matches:
            self.emit('marker',operation='place',type=name,target=h)

    def kill(self,k):
        self.walk([k],[self.p['dead'][self.profiles[k]['side']]])

    def loss(self,keys,n,order,leader=None):
        require(set(order)>=set(keys),'missing loss priorities')
        available=list(keys)
        used=Counter()
        lost=[]
        while available and len(lost)<n:
            if leader and not lost:
                require(leader in available,'leader not a participant')
                k=leader
            else:
                k=min(available,key=lambda j:(used[j] if leader else 0,order.index(j)))
            used[k]+=1
            lost.append(k)
            if self.stats(k)['steps']==1:
                self.kill(k)
                available.remove(k)
            else:
                self.change(k,'losses',self.unit(k)['state']['losses']+1)
        if lost:
            self.note('steps lost',units=lost,remaining=available)
        return available

    def pay(self,units,method,n,reason):
        source=method['source']
        hq=method.get('hq')
        checks=[self.supply(k,source,hq) for k in units]
        require(n>0 and all(x['reachable'] and x['available_T']>=n for x in checks),'unavailable supply for '+reason)
        # Spend change first. A 6T balance, for example, occupies 4T and 2T pieces.
        tokens=self.stats(source)['token_ids']
        new=[]
        for uid in reversed(tokens):
            if not n:
                break
            take=min(n,self.b.unit(uid)['state']['T'])
            serial=self.plan.serial
            self.emit('spend',source=uid,amount_T=take,side=self.profiles[source]['side'],
                      purpose=reason,paths=checks)
            n-=take
            new.extend('@new'+str(i) for i in range(serial+1,self.plan.serial+1))
        require(n==0,'incomplete payment')
        self.s.setdefault('change_T',{})[source]=[i for i in tokens[1:]+new if i in self.b.units]
        if self.profiles[source]['id'] not in self.b.units:
            self.s.setdefault('depleted',[]).append(source)
            del self.profiles[source]

    def mobile(self,keys,t):
        require(keys and len(set(keys))==len(keys) and len({self.loc(k) for k in keys})==1,'need a single moving stack')
        require(len({self.s['starts'][k] for k in keys})==1,'cannot combine stacks in movement')
        last=self.s.get('moving',[])
        if last:
            self.s['spent'].extend(k for k in last if k not in keys)
            require(not (set(keys)&set(last)) or set(keys)<=set(last),'cannot add to a moving stack')
        self.s['moving']=keys[:]
        need=[]
        for k in keys:
            x=self.stats(k)
            require(x['side']==self.actor and x['mp_left']>0 and k not in self.p.get('stationary',[]),'not mobile '+k)
            if x['mobility']!='leg' and not x['state'].get('fueled') and k not in self.s['fuel']:
                need.append(k)
        if need:
            method=t['fuel']
            formation=method.get('formation')
            if formation:
                members=self.p['formations'][formation]
                require(set(need)<=set(members),'not in formation')
                self.pay(members,method,4,'formation fuel')
                for j in members:
                    self.change(j,'fueled',True)
            else:
                self.pay(need,method,len(need),'single unit fuel')
            self.s['fuel'].extend(need)

    def use_mp(self,k,n):
        require(n<=self.stats(k)['mp_left'],'insufficient MP '+k)
        self.s['mp'][k]=self.s['mp'].get(k,0)+n

    def do_move(self,t):
        keys=t['units']
        self.mobile(keys,t)
        require(not any(self.stats(k)['dg'] for k in keys),'DG stack movement needs marker allocation')
        path=t.get('path') or self.route(keys[0])[t['target']]['path']
        require(path and path[-1]==t['target'],'path endpoint')
        for h in path:
            require(not self.markers(h,other(self.actor)+' Supply') and not self.markers(h,'Airbase'),
                    'destination with dump or base needs occupation check')
            for k in keys:
                x=self.stats(k)
                require(k not in self.s.get('truck_stop',[]) and not self.group(h,other(self.actor)),'blocked move')
                self.use_mp(k,self.cost(x['hex'],h,x['mobility'],side=self.actor))
                if x['mobility']=='truck' and self.zoc(h,self.actor):
                    self.s.setdefault('truck_stop',[]).append(k)
            self.walk(keys,[h])
        require(self.describe(path[-1])['stack_re']<=10,'overstack at stopping hex')
        self.note('movement',paid_mp=self.s['mp'].copy())

    def do_supply(self,t):
        side=self.actor
        h=t['target']
        keys=self.group(h,side)
        require(keys and h not in self.s['supply_checked'],'invalid or repeated supply check')
        require(self.p.get('trace_complete',{}).get(side),'trace network not certified for side')
        trace=any(all(self.supply(k,src,hq,True)['reachable'] for k in keys)
                  for src in self.p['trace'][side] for hq in [None]+[k for k,v in self.profiles.items()
                  if v['side']==side and v['kind']=='hq' and self.loc(k) in self.tiles and self.stats(k)['throw'] and not self.stats(k)['dg']])
        self.s['supply_checked'].append(h)
        if trace or t.get('eat'):
            if not trace:
                self.pay(keys,t['eat'],math.ceil(sum(self.stats(k)['re'] for k in keys)/2),'eat off map')
            self.mark(h,'Out of Supply',True)
            self.note('supplied',hex=h,trace=trace)
        else:
            self.mark(h,'Out of Supply')
            n=attrition(max(self.stats(k)['printed_ar'] for k in keys),sum(self.stats(k)['steps'] for k in keys),
                        self.roll('attrition',2))
            t.update(_n=n,_group=keys,_side=side)
            return 'fire_losses'

    def do_attack(self,t):
        a=t['units']
        side=self.actor
        h=t['target']
        d=self.group(h,other(side))
        over=t['op']=='overrun'
        require(d and a and len(set(a))==len(a),'need attackers and defenders')
        for k in a:
            x=self.stats(k)
            require(x['side']==side and self.profiles[k].get('capable',True) and x['attack']>0,'ineligible attacker')
            if self.phase in (16,31):
                require(k in self.p.get('released',[]) or self.markers(x['hex'],'Exploit'),'not released')
            cost=self.cost(x['hex'],h,x['mobility'],natural=over,side=side)
            require(math.isfinite(cost) and (not over or (cost<=3 and not x['dg'] and x['mp_left']>=3)),
                    'illegal attack terrain, mode or MP')
        if over:
            require(self.describe(self.loc(a[0]))['stack_re']<=10,'overstack at overrun start')
            self.mobile(a,t)
            for k in a:
                self.use_mp(k,3)
        else:
            require(not set(a)&set(self.s['attacked']) and h not in self.s['targets'],'repeat regular combat')
            self.s['attacked'].extend(a)
            self.s['targets'].append(h)
        self.pay(a,t['supply'],sum(self.stats(k)['steps'] for k in a),t['op'])
        self.note('attack committed',units=a,mp=self.s['mp'].copy())
        t.update(_d=d,_origins={k:self.loc(k) for k in a+d})
        return 'defend'

    def do_defend(self,t):
        side=other(self.actor)
        a,d,h=t['units'],t['_d'],t['target']
        method=self.ask(t,side,'defense_supply')
        leader=self.ask(t,side,'defense_lead',d) if len(d)>1 else d[0]
        lead=t.get('lead',a[0] if len(a)==1 else None)
        require(lead in a,'select attacking lead')
        origins=sorted(set(self.loc(k) for k in a))
        edges={o:self.edges[o][h] for o in origins}
        choices={o:self.ask(t,side,'terrain_'+o,['hex','edge']) if 'attack' in edges[o] else 'hex' for o in origins}
        tec=self.p['terrain'][self.tiles[h]]
        fort=self.fort(h)
        at=max([self.profiles[k].get('at',0) for k in d]+[2 if fort else 0])
        def factor(k):
            o=self.loc(k)
            cls=self.profiles[k].get('class',0)
            f=(edges[o] if choices[o]=='edge' else tec)['attack'][cls]
            return 1.5 if f==2 and at>=(2 if cls==1 else 1) else f
        att=sum(self.stats(k)['attack']*factor(k) for k in a)
        defense=sum(self.stats(k)['defense']*tec['defend'][self.profiles[k].get('class',0)] for k in d)
        if method=='withhold':
            defense/=2
        else:
            self.pay(d,method,1 if sum(self.stats(k)['re'] for k in d)<=1 else 2,'defense')
        t.update(_a_lead=lead,_d_lead=leader)
        line=tec['line']
        diff=self.stats(lead)['ar']-self.stats(leader)['ar']
        self.note('combat inputs',attack=att,defense=defense,terrain=choices,line=line,fort=fort,
                  attack_lead=lead,defense_lead=leader,ar_delta=diff)
        over=t['op']=='overrun'
        surprise=sum(self.roll('surprise',2))+diff-int(fort>0)
        direction=1 if surprise>=(9 if over else 10) else -1 if surprise<=(6 if over else 5) else 0
        shift=direction*self.roll('surprise shift',1)[0] if direction else 0
        self.note('surprise',modified=surprise,shift=shift)
        self.roll('combat',2)
        r=self.emit('lookup',roll=self.actions[-1]['event'],table='crt',attack=att,defense=defense,
                    terrain=line,drm=diff-fort,shift=shift)
        t['_raw']=r['result']
        self.note('CRT',result=r['result'],odds=r['column'],row=r['row'])
        return 'attacker'

    def do_attacker(self,t):
        return self.resolve_side(t,True)

    def do_defender(self,t):
        return self.resolve_side(t,False)

    def resolve_side(self,t,attacking):
        side=self.actor if attacking else other(self.actor)
        name='attack' if attacking else 'defense'
        keys=t['units'] if attacking else t['_d']
        leader=t['_a_lead' if attacking else '_d_lead']
        raw=t['_raw']
        m=re.search(('A' if attacking else 'D')+r'(?:L(\d+))?(?:o(\d+))?',raw)
        loss,opt=map(int,m.groups('0')) if m else (0,0)
        steps=sum(self.stats(k)['steps'] for k in keys)
        if not attacking and t['_waive'] and opt and steps>loss:
            if self.ask(t,side,'waive',[True,False]):
                opt=0
        path=[]
        if opt and steps>loss:
            choice=self.ask(t,side,name+'_option')
            if choice!='loss':
                path=choice['path'][:opt]
                require(path and len(set(t['_origins'][k] for k in keys))==1,'need a common retreat origin')
        n=loss+opt-len(path)
        order=self.ask(t,side,name+'_loss_order') if len(keys)>1 and (n>=2 or path) else keys
        self.note('combat allocation',side=side,mandatory=loss,options=opt,losses=min(n,steps),retreat=path)
        if not attacking and 'DG' in raw:
            self.mark(t['target'],'DG '+side)
        alive=self.loss(keys,n,order,leader)
        if path and alive:
            alive=self.retreat(t,alive,path,side,order)
        if not alive:
            for o in set(t['_origins'][k] for k in keys):
                if not self.group(o,side):
                    for marker in ('DG '+side,'Out of Supply','Exploit'):
                        self.mark(o,marker,True)
        if attacking:
            if path:
                self.s['spent'].extend(alive)
            t.update(_attackers=alive,_retreated=bool(path),_waive=bool(path) or steps<loss+opt)
            return 'defender'
        t['_cleared']=not self.group(t['target'],side)
        return 'advance'

    def retreat(self,t,alive,path,side,order):
        start=self.loc(alive[0])
        require(distance(start,path[-1])==len(path),'retreat must cover full distance')
        for i,h in enumerate(path):
            old=self.loc(alive[0])
            require(h not in {v for k,v in t['_origins'].items() if self.profiles[k]['side']!=side}
                    and not self.group(h,other(side)),'retreat through enemy')
            require(all(math.isfinite(self.cost(old,h,self.stats(k)['mobility'])) for k in alive),'impassable retreat')
            dg=bool(self.markers(old,'DG '+side))
            oos=bool(self.markers(old,'Out of Supply'))
            z=self.zoc(h,side,False)
            self.walk(alive,[h])
            for mark in ('DG '+side,'Out of Supply'):
                if not self.group(old,side):
                    self.mark(old,mark,True)
            if dg or i>=1 or z:
                self.mark(h,'DG '+side)
            if oos:
                self.mark(h,'Out of Supply')
            if z and dg:
                alive=self.loss(alive,1,order)
                if not alive:
                    if not self.group(h,side):
                        self.mark(h,'DG '+side,True)
                    break
        require(self.describe(path[-1])['stack_re']<=10,'overstack after retreat')
        return alive

    def do_advance(self,t):
        keys=t['_attackers']
        h=t['target']
        advance=[]
        if keys and not t['_retreated'] and t['_cleared']:
            advance=keys if t['op']=='overrun' else self.ask(t,self.actor,'advance')
            require(isinstance(advance,list) and set(advance)<=set(keys),'bad advance')
            if advance:
                require(not self.markers(h,other(self.actor)+' Supply') and not self.markers(h,'Airbase'),
                        'capture needs separate adjudication')
                self.walk(advance,[h])
                if self.fort(h):
                    self.s.setdefault('control',{})[h]=self.actor
                self.s['truck_stop']=[k for k in self.s.get('truck_stop',[]) if k not in advance]
                require(self.describe(h)['stack_re']<=10,'overstack on advance')
        e=re.search(r'e(\d)',t['_raw'])
        origins={t['_origins'][k] for k in t['units']}
        if e and not t['_retreated'] and t['op']=='regular' and self.phase in (13,28) and len(origins)<=2 and all(
                distance(x,y)<=1 for x in origins for y in origins):
            for k in keys:
                if not self.stats(k)['dg'] and self.stats(k)['ar']>=int(e[1]):
                    self.mark(self.loc(k),'Exploit')
        self.note('combat complete',hex=h,raw=t['_raw'],cleared=t['_cleared'],advance=advance,
                  exploit_ignored=bool(e and t['op']=='overrun'))

    def do_sortie(self,t):
        h,planes=t['target'],t['units']
        space=self.p['airspace'][h]
        require(self.p['flight'] and 1<=len(planes)<=4 and len(set(planes))==len(planes),'illegal mission')
        homes={}
        for k in planes:
            x=self.stats(k)
            homes[k]=x['hex']
            require(x['side']==self.actor and x['active'] and self.p['bases'][x['hex']]['side']==self.actor
                    and distance(h,x['hex'])<=x['radius'] and k not in self.s['fired'],'aircraft ineligible '+k)
        require(sum(self.stats(k)['fire'] for k in planes)>=1,'no firepower')
        if t['op']=='hip_shoot':
            require(len(planes)==1 and self.profiles[planes[0]]['nation'] in self.p['hip'],'invalid Hip Shoot')
            self.spot(t)
        else:
            self.reserve(h)
        if t['op'] in ('hip_shoot','bombing'):
            require(self.group(h,other(self.actor)),'empty air target')
            self.spot(t)
        elif t['op']=='port':
            require('port_hits' in space,'port status unknown')
        elif t['op']=='airbase':
            require('base_marker' in space,'base marker unknown')
        self.s['fired'].extend(planes)
        t.update(_planes=planes[:],_homes=homes)
        self.walk(planes,[h])
        return 'intercept'

    def do_intercept(self,t):
        h=t['target']
        side=other(self.actor)
        fighters=[k for k in self.p['airspace'][h]['patrol'] if self.stats(k)['active'] and
                  self.profiles[k]['side']==side and self.profiles[k].get('fighter') and distance(self.loc(k),h)<=10]
        t['_patrol']=bool(fighters)
        if fighters:
            k=self.ask(t,side,'intercept',['pass']+fighters)
            if k!='pass':
                t['_homes'][k]=self.loc(k)
                t['_fighter']=k
                self.walk([k],[h])
                return 'airfight'
        return 'flak'

    def home(self,t,k):
        h=t['_homes'][k]
        if self.loc(k)!=h:
            self.walk([k],[h])
        self.change(k,'active',False)

    def air_hit(self,k):
        if self.unit(k)['state']['reduced']:
            self.kill(k)
            return True
        self.change(k,'reduced',True)
        return False

    def do_airfight(self,t):
        f=t['_fighter']
        planes=t['_planes']
        n=t.get('_round',0)+1
        k=self.ask(t,self.actor,'pair_'+str(n),planes[:]) if len(planes)>1 else planes[0]
        t['_round']=n
        row=sum(self.roll('air combat',2))+self.stats(f)['air_ar']-self.stats(k)['air_ar']
        loss=self.roll('air loss',1)[0]>=5
        self.note('air combat',interceptor=f,opponent=k,modified=row,loss=loss)
        for j in ([f] if row<7 else [k] if row>7 else [f,k]):
            if not loss or not self.air_hit(j):
                self.home(t,j)
            if j==k:
                planes.remove(k)
        if row>7 and planes:
            return 'airfight'
        if row>7 and self.loc(f)!=t['_homes'][f]:
            self.walk([f],[t['_homes'][f]])  # A successful interceptor stays active, 14.5.
        return 'flak'

    def do_flak(self,t):
        planes=t['_planes']
        if not planes:
            self.note('mission aborted')
            return
        h=t['target']
        zone=self.p['airspace'][h]
        drm=flak(dict(event=t['op'],patrol=t['_patrol'],fighter=any(self.profiles[k].get('fighter') for k in planes),
                      hq=any(self.profiles[k]['kind']=='hq' for k in self.group(h,other(self.actor))),
                      aa=zone['aa'],enemy_air_level=zone['level']),planes)
        hit=sum(self.roll('flak',2))+drm>=11
        self.note('flak',drm=drm,hit=hit)
        if hit:
            i=crt.MISSION_LOSS_TABLE[len(planes)][self.roll('mission loss',1)[0]-1] if len(planes)>1 else 0
            if isinstance(i,str):
                values=[self.stats(k)['fire'] for k in planes]
                v=(min if i=='W' else max)(values)
                t['_choices']=[k for k in planes if self.stats(k)['fire']==v]
            else:
                t['_choices']=[planes[i]]
            return 'airloss'
        return 'shoot'

    def do_airloss(self,t):
        options=t['_choices']
        k=options[0] if len(options)==1 else self.ask(t,self.actor,'flak_loss',options)
        if self.air_hit(k):
            t['_planes'].remove(k)
        return 'shoot'

    def spot(self,t):
        k=t.get('spotter')
        if k is None and t['op']!='hip_shoot':
            return False
        require(k and self.profiles[k]['side']==self.actor and self.profiles[k]['kind'] in ('ground','gun','hq')
                and distance(self.loc(k),t['target'])==1,'invalid observation')
        return True

    def reserve(self,h):
        require(h not in self.s.setdefault('barraged',[]),'already barraged')
        self.s['barraged'].append(h)

    def do_gun(self,t):
        h=t['target']
        keys=t['units']
        require(keys and len(set(keys))==len(keys) and self.group(h,other(self.actor)),'invalid gun task')
        self.reserve(h)
        fire=0
        for k in keys:
            x=self.stats(k)
            g=self.profiles[k]
            require(g['kind']=='gun' and x['side']==self.actor and x['mode']=='combat'
                    and 1<=distance(x['hex'],h)<=g['range'] and k not in self.s['fired'],'gun ineligible')
            fire+=g['fire']*(.5 if x['dg'] else 1)
        self.s['fired'].extend(keys)
        self.pay(keys,t['supply'],(1,1,2,2,2,3,3,4,6,8,10)[crt.barrage_column_index(fire)],'artillery')
        t['_fire']=fire
        return 'shoot'

    def do_shoot(self,t):
        h=t['target']
        air='_planes' in t
        planes=t.get('_planes',[])
        strength=sum(self.stats(k)['fire'] for k in planes) if air else t['_fire']
        if strength<1:
            self.note('no fire after flak')
            return 'return'
        side=other(self.actor)
        if t['op'] in ('trainbusting','airbase','port'):
            col=sum(strength>=s for s in (2,3,5,11,21,41,81))
            die=self.roll('facility',1)[0]
            hits,tb,threshold=map(int,FACILITY[die-1][col])
            space=self.p['airspace'][h]
            if t['op']=='trainbusting' and tb:
                self.mark(h,'Trainbusting - '+self.actor)
            if t['op']=='port':
                ids=self.markers(h,'Port Damage')
                require(len(ids)<=1,'ambiguous port damage')
                old=self.b.unit(ids[0])['state']['hits'] if ids else 0
                require(old==space['port_hits'],'stale port state')
                if hits and old<4:
                    uid=ids[0] if ids else self.emit('marker',operation='place',type='Port Damage w/Hits',target=h)['alias']
                    if min(4,old+hits)!=self.b.unit(uid)['state']['hits']:
                        self.emit('set_state',id=uid,state='hits',value=min(4,old+hits))
            if t['op']=='airbase':
                uid=space['base_marker']
                require(self.b.unit(uid)['hex']==h and self.b.unit(uid)['state']['level']==space['level'],'wrong base')
                if hits and space['level']>1:
                    self.emit('set_state',id=uid,state='level',value=max(1,space['level']-hits))
                for k in self.profiles:
                    if self.loc(k)==h and self.profiles[k]['kind']=='air' and self.profiles[k]['side']==side:
                        if threshold and self.roll('base loss '+k,1)[0]>=threshold:
                            self.air_hit(k)
            self.note('facility table',strength=strength,cell=FACILITY[die-1][col])
            return 'return'
        targets=self.group(h,side)
        spot=self.spot(t)
        groups=Counter()
        for k in targets:
            groups[self.profiles[k].get('division',k)]+=self.stats(k)['re']
        details=dict(target_re=sum(min(3,n) for n in groups.values()),hedgehog=self.fort(h),
                     terrain=self.p['terrain'][self.tiles[h]]['line'],spotter=spot)
        if air:
            details['short_range']=all(distance(t['_homes'][k],h)<=10 and not self.profiles[k].get('strategic') for k in planes)
        shift,fortified=modifiers(details,air,False)
        self.roll('barrage',2)
        value=self.emit('lookup',roll=self.actions[-1]['event'],table='barrage',strength=strength,shift=shift)['result']
        if value=='[1/2]' and (air or fortified or not spot):
            value='DG'
        if value in ('1/2','[1/2]'):
            value='1' if self.roll('half loss',1)[0]>=4 else 'DG'
        self.note('fire result',strength=strength,shift=shift,modifiers=details,result=value)
        if value!='-':
            self.mark(h,'DG '+side)
        if value.isdigit():
            t.update(_n=int(value),_group=targets,_side=side)
            return 'fire_losses'
        return 'return'

    def do_fire_losses(self,t):
        n,keys,side=t['_n'],t['_group'],t['_side']
        if n:
            order=self.ask(t,side,'loss_order') if len(keys)>1 else keys
            if not self.loss(keys,n,order):
                self.mark(t['target'],'DG '+side,True)
                self.mark(t['target'],'Out of Supply',True)
        return 'return'

    def do_return(self,t):
        for k in t.get('_planes',[]):
            self.home(t,k)
