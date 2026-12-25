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

def ring(h):
    """Six neighbours in GBII A/B/C numbering. Off-sheet neighbours are dropped."""
    hexpoint(h)
    c=int(h[1:-3])
    y=int(h[-2:])+{'A':34,'B':0,'C':-34}[h[0]]-c%2/2
    out=[]
    for dc,dy in ((0,1),(0,-1),(1,.5),(1,-.5),(-1,.5),(-1,-.5)):
        cc=c+dc
        r=int(y+dy+cc%2/2)
        if 1<=cc<=99 and -33<=r<=68:
            out.append('%s%d.%02d'%('A' if r>34 else 'C' if r<=0 else 'B',cc,(r-1)%34+1))
    return out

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
    def __init__(self,board,p,state,strict=True):
        # strict=False 供只读感知使用：资料里登记但盘面上没有的算子记入 missing，
        # 格内未登记的算子记入 unknown，不中止。结算路径保持 strict=True。
        self.b,self.p,self.s=board,p,state
        self.strict=strict
        self.missing=[]
        self.unknown={}
        self.static=False   # True：按静止盘面判 4.5b，格内有本方战斗单位即抵消敌 ZOC，不看谁还要移动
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
            if not strict and (k not in board.units or board.units[k]['name']!=entry['name'] or k in self.ids):
                self.missing.append(key)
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
                known=(name in SUPPLY or name.startswith(('DG ','Hedgehog','Out of Supply','Exploit','Trainbusting -',
                        'Airbase','Port Damage','Railhead ','Hex Fill','Dashed Hex Outline')) or uid in self.p.get('noncombat',[]))
                if not known and not self.strict:
                    if uid not in self.unknown.setdefault(h,[]):
                        self.unknown[h].append(uid)
                    continue
                require(known,'unclassified counter at '+h+' '+name+' '+uid)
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
        if negate and any(self.static or k in self.s['spent'] or k in self.p.get('stationary',[]) or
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

    def cost(self,a,b,mob,natural=False,supply=False,side=None,allmp=None):
        # 表值可为数字、None（禁入）、'all'（耗尽全部 MA，只能从相邻格满额起步，allmp 为该额度）、
        # 或按阵营区分的 {阵营: 值}。未给阵营时取较高的一档。
        def val(v):
            if isinstance(v,dict):
                v=v[side] if side in v else max(v.values(),key=lambda x:math.inf if x in (None,'all') else x)
            if v=='all':
                return allmp
            return v
        edge=self.edges[a][b]
        terrain=self.p['terrain'][self.tiles[b]]
        weather='normal' if supply else self.p['weather']
        base=val(terrain[weather][mob])
        extra=edge['extra'][weather] if weather in edge['extra'] else edge['extra']   # 格边附加值可按天气分列
        extra=val(extra[mob])
        n=math.inf if None in (base,extra) else base+extra
        if not natural and 'road' in edge:
            road=val(edge['road'][weather][mob])
            if road is not None:
                n=min(n,road)
        if not supply and side and any(u['name'].startswith('Trainbusting - '+other(side)) and
                u['hex'] and distance(b,u['hex'])<=int(mob!='leg') for u in self.b.units.values()):
            n+=self.p['trainbusting'][mob]
        return n

    def spread(self,starts,side,mob,budget,supply=False,stop=False,full=False):
        """Dijkstra from one or more start hexes. Returns {hex:(mp,path,start)}.
        full=True 表示每个起点都握有完整额度，可进入标为 all 的地形。"""
        require(starts and all(h in self.edges for h in starts) and budget>=0,'invalid route start or budget')
        best={h:(0,[],h) for h in starts}
        todo=[(0,h,[],h) for h in starts]
        heapq.heapify(todo)
        while todo:
            n,h,path,src=heapq.heappop(todo)
            if best[h][0]!=n:
                continue
            if mob=='truck' and ((not path and stop) or ((path or supply) and self.zoc(h,side))):
                continue
            for v in self.edges[h]:
                if self.group(v,other(side)) or (supply and mob=='truck' and self.zoc(v,side)):
                    continue
                cost=n+self.cost(h,v,mob,supply=supply,side=side,allmp=budget if full and not path else None)
                if cost<=budget and (v not in best or cost<best[v][0]):
                    best[v]=(cost,path+[v],src)
                    heapq.heappush(todo,(cost,v,path+[v],src))
        return best

    def routes(self,start,side,mob,budget,supply=False,stop=False):
        return {h:x[:2] for h,x in self.spread([start],side,mob,budget,supply,stop).items()}

    def route(self,k):
        t=self.stats(k)
        require(t['hex'] in self.tiles,'outside mapped sector')
        require(k not in self.p.get('stationary',[]),'stationary ZOC screen')
        return {h:dict(mp=n,path=path,remaining=t['mp_left']-n,
                       stack_re=sum(self.stats(j)['re'] for j in self.group(h) if j!=k)+t['re'])
                for h,(n,path,_) in self.spread([t['hex']],t['side'],t['mobility'],t['mp_left'],
                                                stop=k in self.s.get('truck_stop',[]),
                                                full=t['mp_left']>=t['ma']>0).items()}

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

    # ---- 只读态势计算（04 战场感知层）。以下方法不改盘面，也不写 state 以外的东西 ----

    def control(self,h,limit=10):
        """占据、堆叠和双方 ZOC。zoc_by[s] 是 s 方对本格施加 ZOC 的单位（未扣除被抵消的情形）。"""
        units={s:self.group(h,s) for s in SIDE}
        re={s:sum(self.stats(k)['re'] for k in units[s]) for s in SIDE}
        zoc_by={s:self.zoc(h,other(s),False) for s in SIDE}
        held=[s for s in SIDE if units[s]]
        if len(held)==2:
            status='mixed'
        elif held:
            status='held'
        elif zoc_by[SIDE[0]] and zoc_by[SIDE[1]]:
            status='contested'
        elif zoc_by[SIDE[0]] or zoc_by[SIDE[1]]:
            status='zoc'
        else:
            status='open'
        return dict(hex=h,status=status,holder=held[0] if len(held)==1 else None,
                    influence=[s for s in SIDE if units[s] or zoc_by[s]],units=units,stack_re=re,limit=limit,
                    overstack=[s for s in SIDE if re[s]>limit],zoc_by=zoc_by,fort=self.fort(h),
                    unknown=list(self.unknown.get(h,[])))

    def reach(self,k,legs=(1,),mode=None,limit=10):
        """多段可达：legs 逐段给出可用 MA 的比例。首段按当前剩余 MP，之后各段按该面印刷 MA。
        段与段之间只能停在不超堆叠的格。敌我位置、天气和 DG 均按当前盘面静态处理。"""
        t=self.stats(k)
        require(t['kind'] in ('ground','hq','gun') and t['hex'] in self.tiles,'not a ground unit inside the mapped sector')
        require(k not in self.p.get('stationary',[]),'stationary ZOC screen')
        require(legs and all(0<x<=1 for x in legs),'legs are MA fractions in (0,1]')
        face=self.profiles[k][mode or t['mode']]
        mob,side,start=face[3],t['side'],t['hex']
        first=t['mp_left'] if mode in (None,t['mode']) else face[2]*(.5 if t['dg'] else 1)
        def room(h):
            return sum(self.stats(j)['re'] for j in self.group(h,side) if j!=k)+t['re']<=limit
        found={start:dict(leg=0,mp=0,path=[])}
        for i,x in enumerate(legs):
            budget=(first if i==0 else face[2])*x
            stops=sorted(h for h in found if h==start or room(h))
            for h,(n,path,src) in sorted(self.spread(stops,side,mob,budget,stop=i==0 and k in self.s.get('truck_stop',[]),
                                                     full=i>0 or first==face[2]).items()):
                if h not in found:
                    found[h]=dict(leg=i+1,mp=n,path=found[src]['path']+path)
        return {h:dict(v,stack_ok=room(h),enemy_zoc=bool(self.zoc(h,side,False))) for h,v in found.items()}

    def supply_net(self,side):
        """按现有 supply() 逐枚核对直取、HQ 转投和追补给线，汇成一方的补给网。"""
        dumps=sorted(k for k,t in self.profiles.items() if t['kind']=='dump' and t['side']==side
                     and self.loc(k) in self.tiles and self.unit(k)['name']==side+' Supply')
        hqs=sorted(k for k,t in self.profiles.items() if t['kind']=='hq' and t['side']==side and self.loc(k) in self.tiles
                   and not self.stats(k)['dg'] and self.stats(k)['throw']>0)
        sources=list(self.p.get('trace',{}).get(side,[]))
        def ok(k,source,hq=None,trace=False):
            try:
                return self.supply(k,source,hq,trace)['reachable']
            except ValueError:
                return False
        units={}
        for k,t in sorted(self.profiles.items()):
            if t['side']!=side or t['kind'] not in ('ground','hq','gun') or self.loc(k) not in self.tiles:
                continue
            row=dict(hex=self.loc(k),direct=[d for d in dumps if ok(k,d)],
                     via_hq={q:[d for d in dumps if ok(k,d,q)] for q in hqs if q!=k},
                     trace_direct=[x for x in sources if ok(k,x,None,True)],
                     trace_via_hq={q:[x for x in sources if ok(k,x,q,True)] for q in hqs if q!=k})
            row['via_hq']={q:v for q,v in row['via_hq'].items() if v}
            row['trace_via_hq']={q:v for q,v in row['trace_via_hq'].items() if v}
            row['on_map']=bool(row['direct'] or row['via_hq'])
            row['trace']=bool(row['trace_direct'] or row['trace_via_hq']) if sources else None
            units[k]=row
        cover={}
        for h in sorted(self.tiles):
            if self.group(h,other(side)):
                continue
            got=[d for d in dumps if self.link(h,self.loc(d),side,'truck',5)]
            if got:
                cover[h]=got
        return dict(side=side,dumps={d:dict(hex=self.loc(d),T=self.stats(d)['T'],free_T=self.stats(d)['free_T']) for d in dumps},
                    hqs={q:dict(hex=self.loc(q),throw=self.stats(q)['throw'],throw_type=self.profiles[q]['throw_type']) for q in hqs},
                    trace_sources=sources,certified=bool(self.p.get('trace_complete',{}).get(side)),units=units,
                    draw_cover=cover,no_on_map=sorted(k for k,v in units.items() if not v['on_map']),
                    no_trace=sorted(k for k,v in units.items() if v['trace'] is False))

    def air_cover(self,side,targets=None,patrol=10):
        """航程覆盖：仅按基地到目标的格距和印刷航程计，不判任务资格、天气和整备。"""
        targets=sorted(self.tiles) if targets is None else list(targets)
        planes,cover,zone={}, {h:[] for h in targets}, {h:[] for h in targets}
        for k,t in sorted(self.profiles.items()):
            if t['kind']!='air' or t['side']!=side:
                continue
            x=self.stats(k)
            planes[k]=dict(hex=x['hex'],active=x['active'],radius=x['radius'],fire=x['fire'],air_ar=x['air_ar'],
                           fighter=bool(t.get('fighter')))
            if not x['hex'] or not x['active']:
                continue
            for h in targets:
                d=distance(x['hex'],h)
                if d<=x['radius']:
                    cover[h].append(dict(unit=k,distance=d))
                if t.get('fighter') and d<=patrol:
                    zone[h].append(k)
        return dict(side=side,planes=planes,cover=cover,patrol=zone,patrol_radius=patrol)

    def local(self,h,side):
        """side 方对 h 格的局部战力：相邻格可参战单位的攻击值上下限（守方可选格或格边地形），
        守军防御值、领队 AR 差和粗赔率。口径与 resolve 的 do_defend 相同，不含奇袭、补给和选项。"""
        foe=other(side)
        d=self.group(h,foe)
        tec=self.p['terrain'][self.tiles[h]]
        fort=self.fort(h)
        at=max([self.profiles[k].get('at',0) for k in d]+[2 if fort else 0])
        rows,lo,hi=[],0,0
        for o in sorted(self.edges[h]):
            edge=self.edges[o][h]
            for k in self.group(o,side):
                x=self.stats(k)
                cls=self.profiles[k].get('class',0)
                if not self.profiles[k].get('capable',True) or x['attack']<=0:
                    continue
                if not math.isfinite(self.cost(o,h,x['mobility'],side=side)):
                    continue
                opts=[tec['attack'][cls]]+([edge['attack'][cls]] if 'attack' in edge else [])
                opts=[1.5 if f==2 and at>=(2 if cls==1 else 1) else f for f in opts]
                rows.append(dict(unit=k,hex=o,attack=x['attack'],ar=x['ar'],factor=opts,
                                 value=[x['attack']*min(opts),x['attack']*max(opts)]))
                lo+=x['attack']*min(opts)
                hi+=x['attack']*max(opts)
        defense=sum(self.stats(k)['defense']*tec['defend'][self.profiles[k].get('class',0)] for k in d)
        ars=[self.stats(k)['ar'] for k in d]
        return dict(hex=h,attacker=side,defender=foe,terrain=self.tiles[h],line=tec['line'],fort=fort,
                    attackers=rows,attack=[lo,hi],defenders=d,defense=defense,defense_withheld=defense/2,
                    defender_steps=sum(self.stats(k)['steps'] for k in d),
                    ratio=[lo/defense,hi/defense] if defense else None,
                    ar_attack=max([r['ar'] for r in rows]) if rows else None,ar_defense=max(ars) if ars else None,
                    unmapped_neighbours=sorted(set(ring(h))-set(self.tiles)),
                    unknown=sorted(set(self.unknown.get(h,[])+[u for o in self.edges[h] for u in self.unknown.get(o,[])])))
