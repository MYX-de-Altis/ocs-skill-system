"""Compile public decisions into ordered engine commands, retaining preconditions."""
from collections import Counter
import json
import re
import sys
from native import require, HERE
from board import SUPPLY, MARKERS, MAIN, T_VALUES, face_values, printed
import ledger

sys.path.insert(0, str(HERE.parent))
from analysis_tools import ocs_crt_calculator as crt
from analysis_tools.combat import column


def lookup(spec, dice):
    ledger.validate(dice)
    require(len(dice)==2,'expected 2d6')
    shift=spec.get('shift',0)
    require(type(shift)==int,'expected integer shift')
    if spec['table']=='barrage':
        require(spec['strength']>0,'invalid fire strength')
        col=crt.shifted_barrage_column_index(spec['strength'],shift)
        return dict(column=crt.BARRAGE_COLUMNS[col], result=crt.BARRAGE_TABLE[sum(dice)][col])
    require(spec['table']=='crt','supported tables: crt, barrage')
    a,d,t=spec['attack'],spec['defense'],spec['terrain']
    require(a>=0 and d>=0 and t in crt.TERRAIN_ROWS,'invalid battle parameters')
    col=crt.shift_column(column(a,d,t),shift)
    row=crt.clamp_roll(sum(dice)+spec['drm'])
    return dict(column=crt.TERRAIN_ROWS[t][crt.CRT_COLUMNS.index(col)],row=row,result=crt.CRT[col][row])


CLEAN = {
    'Axis': ['Remove Axis DG','Reset Axis Fueled','Remove Exploit','Remove Allied Trainbusting'],
    'Allied': ['Remove Allied DG','Reset Allied Fueled','Remove Exploit','Remove Axis Trainbusting']
}


class Plan:
    def __init__(self, board, catalog, journal, previous):
        self.b=board
        self.sop,self.slots=catalog
        self.journal=journal
        self.pending=previous.get('pending')
        self.first=previous.get('first')
        self.history=previous.get('events',{}).copy()
        self.instructions=[]
        self.messages=[]
        self.phases=[]
        self.changed=set()
        self.moved=set()
        self.removed=set()
        self.serial=0

    def emit(self,*args):
        self.instructions.append(args)

    def change(self,k,key,value):
        u=self.b.unit(k)
        layer=self.b.layers[k].get(key)
        require(layer is not None,'unsupported layer '+key+' on '+k)
        ix,old,options,offset=layer
        require(type(value)==type(options[0]) and value in options,'invalid value for '+key)
        new=options.index(value)+offset
        require(old!=new,'no change to '+key+' on '+k)
        if key=='losses' and u['state']['show_loss']!=bool(value):
            self.change(k,'show_loss',bool(value))
        fmt=lambda n:str(bool(n)).lower() if key=='show_loss' else str(n)
        self.emit('set',k,ix,fmt(old),fmt(new))
        layer[1]=new
        u['state']=face_values(self.b.layers[k])
        self.changed.add((k,key))

    def remove(self,k):
        self.b.unit(k)
        self.emit('remove',k)
        self.removed.add(k)
        del self.b.units[k]

    def walk(self, ids, path):
        require(isinstance(path,list) and path and isinstance(ids,list) and ids and len(set(ids))==len(ids),
                'expected unique ids and a nonempty path')
        for target in path:
            pt,snap=self.b.target(target)
            for k in ids:
                u=self.b.unit(k)
                require(pt!=u['position'],'same destination '+k)
                self.emit('move',k,*pt,str(snap).lower())
                self.moved.add(k)
                u['position']=pt
                u['hex']=printed(pt) if self.b.gb else None

    def create(self,name,where,alias=None):
        require(name in self.slots,'marker unavailable '+name)
        pt,snap=where
        self.serial+=1
        k=alias or '@new'+str(self.serial)
        require(re.fullmatch(r'@[a-zA-Z0-9_-]+',k) and k not in self.b.units and k not in self.removed,'bad alias')
        self.emit('place',k,self.slots[name],*pt,str(snap).lower())
        self.moved.add(k)
        self.b.layers[k]={'T':[-2,4,T_VALUES,1]} if name in SUPPLY else {}
        if name=='Port Damage w/Hits':
            self.b.layers[k]={'hits':[-2,1,(1,2,3,4),1]}
        self.b.units[k]=dict(name=name,id=k,position=pt,hex=printed(pt) if self.b.gb else None,
                             state=face_values(self.b.layers[k]))
        return k

    def loose(self,where,name):
        pt,_=where
        return [k for k,u in self.b.units.items() if u['name']==name and u['position']==pt]

    def set_dump(self,where,name,ids,total):
        require(0<=total<=4000 and name in SUPPLY,'invalid dump')
        for amount in reversed(T_VALUES):
            while total>=amount:
                k=ids.pop(0) if ids else self.create(name,where)
                if self.b.unit(k)['state']['T']!=amount:
                    self.change(k,'T',amount)
                total-=amount
        for k in ids:
            self.remove(k)

    def adjust(self,ref,amount,side):
        require(side in ('Axis','Allied'),'supply side must be Axis or Allied')
        name=side+' Supply'
        if isinstance(ref,str) and ref in self.b.units:
            u=self.b.unit(ref)
            require('T' in u['state'],'unsupported supply source '+ref)
            old=u['state']['T']
            if u['name'] not in SUPPLY:
                require(('XTransport' if side=='Axis' else 'ATransport') in self.b.g[ref],'wrong truck side')
                self.change(ref,'T',old+amount)
                return [old,old+amount]
            require(u['name']==name,'wrong supply side')
            ids=[ref]
            where=(u['position'],False)
        else:
            where=self.b.target(ref)
            ids=self.loose(where,name)
            old=sum(self.b.unit(k)['state']['T'] for k in ids)
        self.set_dump(where,name,ids,old+amount)
        return [old,old+amount]

    def apply(self,d):
        op=d['action']
        k=d.get('id')
        if op=='move':
            self.walk(d['ids'],d['path'])
        elif op=='set_state':
            require(d['state'] not in ['T','show_loss','transport_points','load_per_point'],'use inventory or losses operation')
            if 'from' in d:
                require(self.b.unit(k)['state'][d['state']]==d['from'],'old state mismatch')
            self.change(k,d['state'],d['value'])
        elif op=='marker':
            if d['operation']=='place':
                require(MARKERS.match(d['type']),'not a generic marker')
                return dict(alias=self.create(d['type'],self.b.target(d['target']),d.get('alias')))
            if d['operation']=='remove':
                require(MARKERS.match(self.b.unit(k)['name']),'only generic markers may be removed')
                self.remove(k)
            else:
                require(d['operation']=='move','unknown marker operation')
                self.walk([k],[d['target']])
        elif op in ('spend','transfer','receive','refit'):
            n=1 if op=='refit' else d['amount_T']
            require(type(n)==int and n>0,'amount_T must be a positive integer')
            side=d['side']
            result={}
            if op!='receive':
                result['debit']=self.adjust(d['source'],-n,side)
            if op in ('transfer','receive'):
                if op=='transfer':
                    require(d['source']!=d['destination'],'identical endpoints')
                result['credit']=self.adjust(d['destination'],n,side)
            if op=='refit':
                base=self.b.target(d['base'])[0]
                require(0<len(d['ids'])<=2*d['level'],'refit capacity exceeded')
                for p in d['ids']:
                    require(self.b.unit(p)['position']==base,'aircraft away from base')
                    self.change(p,'active',True)
            return result
        elif op=='phase':
            old=self.b.phase
            new=d['next']
            require(d['expected']==old and type(new)==int and 0<=new<34 and old!=new,'unexpected phase')
            require(new==(old+1)%34 or d.get('sync_reason'),'skipping SoP requires sync_reason')
            if old==33 and new==0:
                require(self.b.unit(d['turn_marker'])['name']=='Turn','expected date marker')
                self.walk([d['turn_marker']],[d['date_position']])
                if 'month_marker' in d:
                    require(self.b.unit(d['month_marker'])['name']=='Month','expected month marker')
                    self.walk([d['month_marker']],[d['month_position']])
                self.first=None
            if 'first' in d:
                require(d['first'] in CLEAN and (self.first in (None,d['first']) or d.get('sync_reason')),'bad first side')
                self.first=d['first']
            self.emit('phase',old,new)
            self.b.phase=new
            actor=None
            if self.first and 3<=new<=32:
                actor=self.first if (new<18) != (new in (10,11,25,26)) else next(s for s in CLEAN if s!=self.first)
            return dict(sop=self.sop[new],actor=actor)
        elif op=='menu':
            self.b.unit(k)
            require(d['command'] and d['command'] not in ('Delete','Clone','Change Label','Mask','Peek','Increase','Decrease','Fill Level'),
                    'unsafe or interactive menu action')
            self.emit('menu',k,d['command'])
        elif op=='cleanup':
            require(self.b.phase in (17,32) and self.first,'cleanup requires known player and cleanup phase')
            side=self.first if self.b.phase==17 else next(s for s in CLEAN if s!=self.first)
            require(side==d['side'],'wrong cleanup side')
            for label in CLEAN[side]:
                self.emit('global',label)
        elif op=='roll':
            count=d['count']
            require(type(count)==int and (d.get('source')=='local')!=('dice' in d),'choose recorded dice or local')
            event=d['event']
            self.journal.order(event,d)
            roll=self.journal.roll(event,event,count,d.get('dice'),d.get('source')=='local')
            return dict(dice=roll['d6'],total=roll['total'],source=roll['source'])
        elif op=='lookup':
            return lookup(d,self.history[d['roll']]['dice'])
        elif op=='checkpoint':
            self.pending=d['pending']
            require(isinstance(self.pending,dict) and self.pending,'need a pending decision')
        elif op=='resume':
            require(self.pending and d['pending']==self.pending and d['decision'],'unmatched decision')
            self.pending=None
        elif op=='note':
            require(d['text'].strip(),'empty note')
        else:
            raise ValueError('unknown action '+op)
        return {}

    def compile(self, actions):
        require(isinstance(actions,list) and actions,'empty actions')
        for i,d in enumerate(actions):
            key=d['event']
            require(re.fullmatch(r'[\w.-]+',key) and key not in self.history,'duplicate or invalid event '+key)
            require(not self.pending or d['action']=='resume','resolve pending decision first')
            if d['action'] in ('menu','cleanup'):
                require(i==len(actions)-1,'native menu or cleanup must finish the batch')
            self.emit('step',len(self.messages))
            result=self.apply(d)
            self.history[key]=dict(action=d['action'],**result)
            self.phases.append(self.b.phase)
            text=json.dumps(dict(d, outcome=result),ensure_ascii=False,separators=(',',':'))
            require('\\' not in text, 'avoid quotes, backslashes and newlines in VLOG fields')
            self.messages.append(text)
        return self

    def validate(self,events,end):
        from board import Board
        after=Board(end)
        alias={e[1]:e[2] for e in events if e[0]=='ALIAS'}
        require(after.phase==self.b.phase,'wrong final phase')
        for k in self.removed:
            require(alias.get(k,k) not in after.units,'removal not applied '+k)
        for k in self.moved-self.removed:
            expected=self.b.unit(k)
            u=after.unit(alias.get(k,k))
            if k.startswith('@'):
                require(u['name']==expected['name'],'wrong marker '+k)
            if expected['hex']:
                require(u['hex']==expected['hex'],'wrong landing hex '+k)
                others=[o for o in after.units.values() if o['hex']==u['hex']]
                require(len({o['position'] for o in others})==1,'split landing in '+u['hex'])
            else:
                require(u['position']==expected['position'],'wrong landing position '+k)
        for k,key in self.changed:
            if k not in self.removed:
                require(after.unit(alias.get(k,k))['state'][key]==self.b.unit(k)['state'][key],'wrong state '+k)
        # Verify resource quantities independently from the encoded move list.
        def inventory(board):
            return Counter((u['position'][0],u['hex'] or u['position'],u['name'],u['state']['T'])
                           for u in board.units.values() if 'T' in u['state'])
        require(inventory(after)==inventory(self.b),'inventory mismatch after native commands')
        return alias
