"""GBII 6.22: resolve visible counter identities and map coordinates."""
import re
from native import segment, require, BS

MAIN = 'Main Map'
T_VALUES = (1,2,3,4,8,12,16,20)
LOAD = (0,4,3,2,1)
FACES = {
    'Move Mode': ('mode', ('combat','move')),
    'Mark Inactive': ('active', (True,False)),
    'Step Loss': ('reduced', (False,True)),
    'Mark Fueled': ('fueled', (False,True)),
    'Fueled': ('fueled', (False,True)),
    'Limited Flight': ('limited', (False,True)),
}
MARKERS = re.compile(r'^(?:DG |Exploit$|Small Exploit$|Step Loss|Fueled - |Low/Exhausted|Out of Supply$|'
                     r'Trainbusting - |Hedgehog|Airbase$|Strategic Movement|Interdiction |Port Damage|Railhead)')
SUPPLY = ('Axis Supply','Allied Supply')


def hexpoint(name):
    match = re.fullmatch(r'([ABC])(\d{1,2})\.(\d{1,2})',name)
    require(match,'expected GBII A/B/C hex, got '+name)
    board, col, row = match.groups()
    c, r = int(col), int(row)
    require(1 <= c <= 99 and 1 <= r <= 34, 'outside GBII sheet')
    r += {'A':34,'B':0,'C':-34}[board]
    return (MAIN, round(104+(c+21)*91.82562584), round(73+(69.5+0.5*(c%2)-r)*105.1))


def printed(pos):
    if pos[0]!=MAIN:
        return None
    c=round((pos[1]-104)/91.82562584)-21
    r=round(69.5+0.5*(c%2)-(pos[2]-73)/105.1)
    if 1 <= c <= 99 and -33 <= r <= 68:
        board='A' if r>34 else 'C' if r<=0 else 'B'
        name='%s%d.%02d'%(board,c,(r-1)%34+1)
        _,x,y=hexpoint(name)
        if abs(x-pos[1])<24 and abs(y-pos[2])<24:
            return name


def fields(row, name):
    definition, face = row.split('/',2)[2].replace(BS+'/','%').rsplit('piece;',1)
    parts = definition.split('\t')
    vals = face.split('/',1)[1].split('\t')
    require(len(parts)==len(vals),'unsupported layers')
    layers = {}
    for i,trait in enumerate(parts[:-1]):
        raw=vals[i].rstrip(BS)
        t=trait.split(';')
        if t[0]=='obs':
            require(raw=='null;', 'masked game unsupported')
        if t[0]=='emb2':
            label=t[4]
            if label in FACES:
                key, choices = FACES[label]
            elif label=='Change Size' and name=='Airbase':
                key, choices = 'level', tuple(range(1,1+len(t[16].split(','))))
            elif label=='Increase Hits' and name.startswith('Port Damage'):
                key, choices = 'hits', (1,2,3,4)
            elif label=='Increase' and name in SUPPLY:
                key, choices = 'T', T_VALUES
            elif label=='Fill Level' and 'Organic' in trait:
                key, choices = 'T', LOAD
            elif label=='Fill Level' and 'Full T2a.png' in trait:
                key, choices = 'load_per_point', LOAD
            elif label=='Increase Size':
                key, choices = 'transport_points', tuple(range(1,1+len(t[16].split(','))))
            else:
                continue
            if not raw.isdigit() or not 1<=int(raw)<=len(choices):
                continue
            layers[key]=[i-len(vals),int(raw),choices,1]
        if t[0]=='PROP' and t[1].startswith('StepLoss'):
            layers['losses']=[i-len(vals),int(raw),tuple(range(int(t[2].split(',')[2])+1)),0]
        if t[0]=='PROP' and t[1].startswith('ShowStepLoss'):
            layers['show_loss']=[i-len(vals),int(raw=='true'),(False,True),0]
    # Multipoint wagons/trucks have one shared load setting. Avoid silently
    # treating a point or an extender as a whole transport counter.
    size=layers.get('transport_points')
    if size and 'load_per_point' in layers:
        if size[1] <= 8:
            layers['T']=layers.pop('load_per_point')
            layers['T'][2]=tuple(n*size[1] for n in LOAD)
        else:
            del layers['load_per_point']
    return layers


def face_values(layers):
    return {k:v[2][v[1]-v[3]] for k,v in layers.items()}


class Board:
    def __init__(self, rows):
        require(not any(t.startswith('LOG\t') for t in rows),'use a VSAV, not a VLOG')
        tr=[x for x in rows if x.startswith('TURNTurnTracker0\t0|')]
        require(len(tr)==1 and tr[0].count('true')==34,'unsupported phase configuration')
        self.phase=int(tr[0].split('|')[1].split(';')[0])
        self.gb=any(t.startswith('Main MapBoardPicker\tGB West\t0\t0') for t in rows)
        self.units={}
        self.layers={}
        self.g=segment.index(rows)
        for u in segment.inventory(self.g):
            k=u['id']
            u.pop('tail')
            loc,x,y=u.pop('location')
            u['position']=(loc.replace(BS+'/','/'),int(x),int(y))
            u['hex']=printed(u['position']) if self.gb else None
            self.layers[k]=fields(self.g[k],u['name'])
            u['state']=face_values(self.layers[k])
            self.units[k]=u

    def unit(self,k):
        require(k in self.units, 'unknown counter '+str(k))
        return self.units[k]

    def target(self, value):
        if isinstance(value, list):
            require(len(value)==3 and isinstance(value[0],str)
                    and all(type(x)==int for x in value[1:]),'expected [map,x,y]')
            return tuple(value),False
        if value in self.units:
            return self.units[value]['position'],False
        if value in self.g and segment.stack(self.g[value]):
            m,x,y=segment.position(self.g[value])
            return (m.replace(BS+'/','/'),int(x),int(y)),False
        require(self.gb,'no GB West coordinate profile for this layout')
        pt=hexpoint(value)
        candidates={u['position'] for u in self.units.values() if u['hex']==printed(pt)}
        require(len(candidates)<=1,'ambiguous hex, select a counter ID')
        return (next(iter(candidates)),False) if candidates else (pt,True)
