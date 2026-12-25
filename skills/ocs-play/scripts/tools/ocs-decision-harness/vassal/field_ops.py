"""Read-only geometry, terrain, movement, supply and phase queries for a declared sector."""
import heapq
import math
import re
from native import require, BS
from board import hexpoint, printed, SUPPLY

SIDE=('Axis','Allied')
MOVE={7,10,14,22,25,29}
COMBAT={13,16,28,31}
FIRE={8,11,12,15,23,26,27,30}
WINDOW={0:'turn_open',1:'weather',2:'initiative',33:'turn_end'}
for start in (3,18):
    for i,name in enumerate('player_open refit reinforcement breakout movement air_naval supply reaction_move reaction_fire artillery combat exploitation_move exploitation_fire exploitation_combat cleanup'.split()):
        WINDOW[start+i]=name
ALLOWED={'movement':['move','hip_shoot','overrun'],'reaction_move':['move','hip_shoot','overrun'],
         'exploitation_move':['move','hip_shoot','overrun'],'supply':['supply_check'],
         'combat':['regular'],'exploitation_combat':['regular'],'air_naval':['bombing','airbase','port','trainbusting'],
         'artillery':['barrage'],'reaction_fire':['barrage','bombing','airbase','port','trainbusting'],
         'exploitation_fire':['barrage','bombing','airbase','port','trainbusting']}

def other(side):
    require(side in SIDE,'expected Axis or Allied')
    return SIDE[1-SIDE.index(side)]

def clock(phase,first,pending=None,authorized=()):
    require(phase in WINDOW,'unknown phase')
    owner=None
    if 3<=phase<=32 and first:
        owner=first if phase<18 else other(first)
    actor=other(owner) if owner and phase in (10,11,25,26) else owner
    who=pending.get('side',pending.get('actor')) if pending else actor
    status='WAIT' if pending or (who and who not in authorized) else 'READY' if who and WINDOW[phase] in ALLOWED else 'REVIEW'
    return dict(phase=phase,window=WINDOW[phase],owner=owner,actor=actor,decision_side=who,
                pending=pending,status=status,candidates=ALLOWED.get(WINDOW[phase],[]) if status=='READY' else [])

def xy(h):
    hexpoint(h)
    x=int(h[1:-3])
    return x,int(h[-2:])+{'A':34,'B':0,'C':-34}[h[0]]-x%2/2

def distance(a,b):
    x,y=xy(a)
    u,v=xy(b)
    return int(max(abs(x-u),abs(y-v)+abs(x-u)/2))

def attrition(ar,steps,dice):
    require(steps>0 and len(dice)==2,'invalid attrition check')
    bounds=((1,3,5,7),(2,4,6,8),(3,5,7,9),(5,7,9,11),(7,9,10,11),(8,10,11,12))
    n=sum(dice)+3*(steps>=5)
    return min(steps,(0,1,2,4,steps)[sum(n>b for b in bounds[max(0,min(5,ar))])])

def marker_value(row, label):
    definition,face=row.split('/',2)[2].replace(BS+'/','%').rsplit('piece;',1)
    for t,v in zip(definition.split('\t'),face.split('/',1)[1].split('\t')):
        if t.startswith('emb2;') and t.split(';')[4]==label:
            return int(v.rstrip(BS))
    raise ValueError('unreadable marker '+label)

class Field:
    def __init__(self,board,p,state):
        self.b,self.p,self.s=board,p,state
        self.tiles=p['hexes']
        self.edges={h:{} for h in self.tiles}
        for h in self.tiles:
            require(printed(hexpoint(h))==h,'use canonical GBII hex '+h)
        for a,b,kind in p['edges']:
            require(distance(a,b)==1 and b not in self.edges[a],'invalid edge '+a+' '+b)
            self.edges[a][b]=self.edges[b][a]=p['edges_tec'][kind]
        self.ids={}
        self.profiles={}
        for key,entry in p['counters'].items():
            k=entry['id']
            if k not in board.units and p['types'][entry['type']]['kind']=='dump' and key in state.get('depleted',[]):
                continue
            u=board.unit(k)
            require(k not in self.ids and u['name']==entry['name'],'counter identity mismatch '+key)
            self.ids[k]=key
            self.profiles[key]=dict(p['types'][entry['type']],**entry)
        self.phase=board.phase
        self.first=state.get('first',p.get('first'))
        self.s.setdefault('mp',{})
        self.s.setdefault('spent',[])
        self.s.setdefault('fuel',[])
        self.s.setdefault('fired',[])
        self.s.setdefault('targets',[])
        self.s.setdefault('attacked',[])
        self.s.setdefault('supply_checked',[])
        self.s.setdefault('starts',{k:self.loc(k) for k in self.profiles})

    def refresh(self):
        # Re-index after movement or marker changes, never cache a previous DG or ZOC.
        self.index={}
        for k,u in self.b.units.items():
            if u['hex'] in self.tiles:
                self.index.setdefault(u['hex'],[]).append(k)

    def unit(self,k):
        return self.b.unit(self.profiles[k]['id'])

    def loc(self,k):
        return self.unit(k)['hex']

    def markers(self,h,prefix):
        return [k for k in self.index.get(h,[]) if self.b.unit(k)['name'].startswith(prefix)]

    def group(self,h,side=None):
        require(h in self.tiles,'unmapped hex '+str(h))
        result=[]
        for uid in self.index.get(h,[]):
            k=self.ids.get(uid)
            if k:
                t=self.profiles[k]
                if t['kind'] in ('ground','hq','gun') and side in (None,t['side']):
                    result.append(k)
            else:
                name=self.b.unit(uid)['name']
                require(name in SUPPLY or name.startswith(('DG ','Hedgehog','Out of Supply','Exploit','Trainbusting -',
                        'Airbase','Port Damage','Railhead ','Hex Fill','Dashed Hex Outline')) or uid in self.p.get('noncombat',[]),
                        'unclassified counter at '+h+' '+name+' '+uid)
        return sorted(result)

    def fort(self,h):
        hogs=self.markers(h,'Hedgehog')
        require(len(hogs)<=1,'ambiguous fortification')
        return marker_value(self.b.g[hogs[0]],'Increase') if hogs else 0

    def stats(self,k):
        t=self.profiles[k]
        u=self.unit(k)
        f=u['state']
        h=u['hex']
        row=dict(id=u['id'],name=u['name'],hex=h,kind=t['kind'],side=t['side'],state=f)
        if t['kind']=='air':
            i=int(f['reduced'])
            return dict(row,fire=t['fire'][i],air_ar=t['air_ar'][i],radius=t['radius'],active=f['active'])
        if t['kind']=='dump':
            tokens=[u['id']]+self.s.get('change_T',{}).get(k,[])
            require(len(set(tokens))==len(tokens) and all(self.b.unit(i)['name']==u['name'] and
                    self.b.unit(i)['position']==u['position'] for i in tokens),'invalid supply change')
            total=sum(self.b.unit(i)['state']['T'] for i in tokens)
            return dict(row,T=total,token_ids=tokens,free_T=total-self.p.get('reserved_T',{}).get(k,0))
        mode=f.get('mode','combat')
        face=t[mode]
        lost=f.get('losses',0)
        require(0<=lost<t['steps'],'invalid remaining steps')
        dg=bool(h and self.markers(h,'DG '+t['side']))
        oos=bool(h and self.markers(h,'Out of Supply'))
        exhausted=k in self.s['spent']
        factor=(.5 if dg else 1)*(.5 if oos else 1)
        strength,ar,ma=face[:3]
        ma*=.5 if dg else 1
        if self.phase in (10,25,14,29):
            ma*=self.p.get('ma_fraction',{}).get(k,0)
        return dict(row,mode=mode,steps=t['steps']-lost,re=t['re']-lost,dg=dg,oos=oos,
                    ar=ar-int(dg),printed_ar=ar,ma=ma,mp_left=0 if exhausted else ma-self.s['mp'].get(k,0),
                    mobility=face[3],attack=strength*factor*(.5 if lost else 1),
                    defense=strength*factor*(.5 if lost*2>=t['steps'] else 1),
                    zoc=bool(h and t.get('capable',True) and mode=='combat' and not dg and not oos),
                    throw=face[4] if t['kind']=='hq' else None)

    def zoc(self,h,side,negate=True):
        if negate and any(k in self.s['spent'] or k in self.p.get('stationary',[]) or
                          self.phase not in MOVE for k in self.group(h,side)):
            return []
        return [k for k in self.profiles if self.loc(k) and self.profiles[k]['side']!=side
                and self.profiles[k]['kind'] in ('ground','hq','gun') and distance(h,self.loc(k))==1 and self.stats(k)['zoc']]

    def describe(self,h):
        keys=self.group(h)
        return dict(hex=h,terrain=self.tiles[h],tec=self.p['terrain'][self.tiles[h]],edges=self.edges[h],
                    loose_T={s:sum(self.b.unit(i)['state']['T'] for i in self.markers(h,s+' Supply')) for s in SIDE},
                    fort=self.fort(h),units={self.ids[i]:self.stats(self.ids[i]) for i in self.index.get(h,[]) if i in self.ids},
                    stack_re=sum(self.stats(k)['re'] for k in keys),
                    enemy_zoc={s:self.zoc(h,s,False) for s in SIDE},
                    markers=[self.b.unit(i)['name'] for i in self.index.get(h,[]) if i not in self.ids])

    def cost(self,a,b,mob,natural=False,supply=False,side=None):
        edge=self.edges[a][b]
        terrain=self.p['terrain'][self.tiles[b]]
        weather='normal' if supply else self.p['weather']
        base=terrain[weather][mob]
        extra=edge['extra'][mob]
        n=math.inf if None in (base,extra) else base+extra
        if not natural and 'road' in edge:
            n=min(n,edge['road'][weather][mob])
        if not supply and side and any(u['name'].startswith('Trainbusting - '+other(side)) and
                u['hex'] and distance(b,u['hex'])<=int(mob!='leg') for u in self.b.units.values()):
            n+=self.p['trainbusting'][mob]
        return n

    def routes(self,start,side,mob,budget,supply=False,stop=False):
        require(start in self.edges and budget>=0,'invalid route start or budget')
        best={start:(0,[])}
        todo=[(0,start,[])]
        while todo:
            n,h,path=heapq.heappop(todo)
            if best[h][0]!=n:
                continue
            if mob=='truck' and ((not path and stop) or ((path or supply) and self.zoc(h,side))):
                continue
            for v in self.edges[h]:
                if self.group(v,other(side)) or (supply and mob=='truck' and self.zoc(v,side)):
                    continue
                cost=n+self.cost(h,v,mob,supply=supply,side=side)
                if cost<=budget and (v not in best or cost<best[v][0]):
                    best[v]=(cost,path+[v])
                    heapq.heappush(todo,(cost,v,path+[v]))
        return best

    def route(self,k):
        t=self.stats(k)
        require(t['hex'] in self.tiles,'outside mapped sector')
        require(k not in self.p.get('stationary',[]),'stationary ZOC screen')
        return {h:dict(mp=n,path=path,remaining=t['mp_left']-n,
                       stack_re=sum(self.stats(j)['re'] for j in self.group(h) if j!=k)+t['re'])
                for h,(n,path) in self.routes(t['hex'],t['side'],t['mobility'],t['mp_left'],
                                              stop=k in self.s.get('truck_stop',[])).items()}

    def link(self,start,end,side,mob,maxmp):
        require(end in self.tiles,'unknown supply endpoint')
        ways=self.routes(start,side,mob,maxmp,True)
        options=[(n,path,h) for h,(n,path) in ways.items() if distance(h,end)<=1]
        if not options:
            return None
        n,path,h=min(options)
        return dict(path=[start]+path,mp=n,limit=maxmp,adjacent=h!=end)

    def supply(self,k,source,hq=None,trace=False):
        side=self.profiles[k]['side']
        target=self.loc(k)
        if trace:
            require(source in self.p.get('trace',{}).get(side,[]),'not a validated trace source')
            end=source
        else:
            d=self.stats(source)
            require(d['kind']=='dump' and d['side']==side and self.unit(source)['name']==side+' Supply','wrong dump')
            end=d['hex']
        require(not self.group(end,other(side)),'enemy on source')
        result=dict(source=source,hq=hq,recipient=k,trace=trace)
        if trace and self.zoc(end,side):
            return dict(result,reachable=False,reason='trace source in enemy ZOC')
        if hq:
            t=self.stats(hq)
            require(t['side']==side and t['kind']=='hq' and not t['dg'] and t['throw']>0,'invalid HQ')
            m=self.profiles[hq]['throw_type']
            result.update(draw=self.link(t['hex'],end,side,m,5),throw=self.link(t['hex'],target,side,m,t['throw']))
        else:
            result.update(draw=self.link(target,end,side,'truck',5))
        result['reachable']=bool(result['draw'] and (not hq or result['throw']))
        if not trace:
            result['available_T']=d['free_T']
        return result
