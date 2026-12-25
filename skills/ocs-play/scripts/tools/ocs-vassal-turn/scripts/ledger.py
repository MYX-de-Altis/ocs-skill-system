"""Single local writer. Append-only, keyed orders and d6 rolls. No dice on import."""
import argparse, datetime, json, os, secrets
from pathlib import Path
from contextlib import contextmanager

def require(x,msg):
    if not x:
        raise ValueError(msg)

def rows(path,field):
    result={}
    if path.exists():
        raw=path.read_bytes()
        require(not raw or raw.endswith(b'\n'),'check partial last line '+str(path))
        for line in raw.decode('utf-8-sig').splitlines():
            t=json.loads(line)
            k=t[field]
            require(k and k not in result,'duplicate or missing key '+str(k))
            if field=='action':
                validate(t['d6'])
                require(t['seq']==len(result)+1 and sum(t['d6'])==t['total'],'invalid dice '+k)
            else:
                require('detail'in t,'missing order detail')
            result[k]=t
    return result

def validate(dice):
    require(isinstance(dice,list) and dice and all(type(d)==int and 1<=d<=6 for d in dice),'bad d6')

def now():
    return datetime.datetime.now().astimezone().isoformat()

def append(p,t):
    with p.open('ab')as f:
        f.write((json.dumps(t,ensure_ascii=False,allow_nan=False)+'\n').encode('utf8'))
        f.flush()
        os.fsync(f.fileno())
    return t

class Journal:
    def __init__(self,path,turn):
        require(turn and turn.isalnum(),'turn id like T1')
        self.root=Path(path)
        self.orders=self.root/(turn+'_Orders.jsonl')
        self.dice=self.root/(turn+'_Dice.jsonl')
        self.lock=self.root/(turn+'.lock')
    @contextmanager
    def opened(self):
        with self.lock.open('x') as f:
            f.write(str(os.getpid()))
        try:
            yield rows(self.orders,'key'),rows(self.dice,'action')
        finally:
            self.lock.unlink()
    def check(self,prior=None):
        if prior is not None:
            for file in (self.orders,self.dice):
                require(file.read_bytes().startswith((Path(prior)/file.name).read_bytes()),'history changed '+file.name)
        o=rows(self.orders,'key')
        d=rows(self.dice,'action')
        for item in d.values():
            if 'order'in item:
                require(item['order']in o,'unbound roll')
        return {'orders':len(o),'rolls':len(d),'last':next(reversed(list(d)),None)}
    def order(self,k,detail):
        require(k and isinstance(detail,dict) and detail,'empty order')
        with self.opened() as (o,_):
            if k in o:
                require(o[k]['detail']==detail,'conflicting order '+k)
                return o[k]
            return append(self.orders,dict(key=k,local=now(),detail=detail))
    def roll(self,k,parent,count,values=None,local=False):
        require(k and 1<=count<=20,'dice count')
        with self.opened() as (o,d):
            require(parent in o,'declare first')
            if k in d:
                t=d[k]
                require(t.get('order',parent)==parent and len(t['d6'])==count and
                        (values is None or t['d6']==values),'conflicting roll '+k)
                return t
            require(local != (values is not None),'give recorded dice OR explicitly use local random')
            dice=[secrets.randbelow(6)+1 for _ in range(count)] if local else values
            validate(dice)
            require(len(dice)==count,'wrong recorded count')
            return append(self.dice,dict(seq=len(d)+1,local=now(),action=k,order=parent,
                                        d6=dice,total=sum(dice),source='system' if local else 'recorded'))

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('directory')
    p.add_argument('turn')
    sub=p.add_subparsers(dest='verb')
    q=sub.add_parser('check')
    q.add_argument('--prior')
    q=sub.add_parser('order')
    q.add_argument('key')
    q.add_argument('json_file')
    q=sub.add_parser('roll')
    q.add_argument('key')
    q.add_argument('parent')
    q.add_argument('count',type=int)
    g=q.add_mutually_exclusive_group()
    g.add_argument('--recorded',type=int,nargs='+')
    g.add_argument('--local',action='store_true')
    a=p.parse_args()
    j=Journal(a.directory,a.turn)
    if a.verb=='check':
        print(j.check(a.prior))
    elif a.verb=='order':
        print(j.order(a.key,json.loads(Path(a.json_file).read_text('utf-8-sig'))))
    elif a.verb=='roll':
        print(j.roll(a.key,a.parent,a.count,a.recorded,a.local))
    else:
        p.print_help()

