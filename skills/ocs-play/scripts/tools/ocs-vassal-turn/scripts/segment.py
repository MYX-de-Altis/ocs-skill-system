"""Local VASSAL 3.7 GBII+CB adapter. This is a serializer, not a rules engine."""
import argparse, hashlib, html, json, os, re, subprocess, tempfile, time, zipfile
from pathlib import Path

ESC, BS = chr(27), chr(92)

def require(ok, why):
    if not ok:
        raise ValueError(why)

def read(path):
    with zipfile.ZipFile(path) as archive:
        require(archive.testzip() is None, 'broken zip')
        buf = archive.read('savedGame')
    require(buf.startswith(b'!VCSK'), 'unsupported VASSAL serialization')
    raw = bytes.fromhex(buf[5:].decode('ascii'))
    return raw[0], raw[1:].translate(bytes(i ^ raw[0] for i in range(256))).decode('utf8').split(ESC)

def index(rows):
    out = {}
    for row in rows:
        if row.startswith('+/'):
            uid = row.split('/', 2)[1]
            require(uid not in out, 'duplicate id '+uid)
            out[uid] = row[:-1] if row.endswith(BS) else row
    require(out, 'no supported pieces')
    return out

def stack(row):
    return row.split('/',2)[-1].startswith('stack/')

def state(row):
    return row.split('/stack/',1)[1] if stack(row) else re.split(r'(?<!\\)/', row)[-1]

def position(row):
    return row.split('\t')[-1].split(';')[:3] if not stack(row) else state(row).split(';')[:3]

def members(row):
    require(stack(row) and state(row).endswith(';@@1'), 'unsupported stack')
    return state(row).split(';')[3:-1]

def inventory(g):
    parents = {}
    for uid,row in g.items():
        if stack(row):
            for n,p in enumerate(members(row)):
                require(p not in parents, 'duplicate parent '+p)
                parents[p] = (uid,n)
    for uid,row in g.items():
        if stack(row) or 'piece;' not in row:
            continue
        face = row.rsplit('piece;',1)[1].replace(BS+'/', '\x00').split('/',1)[0].replace('\x00','/').split(';')
        parent,level = parents.get(uid,(None,None))
        yield dict(id=uid,location=position(row),stack=parent,bottom_index=level,
                   name=face[-1],base_art=face[-2],tail=[x.rstrip(BS) for x in row.split('\t')[-6:-1]])

def serialize(base, target, key, rows, note):
    blob = ESC.join(rows).encode('utf8')
    with zipfile.ZipFile(base) as src, zipfile.ZipFile(target,'x',zipfile.ZIP_DEFLATED) as dst:
        for item in src.namelist():
            b = src.read(item)
            if item=='savedGame':
                b = b'!VCSK'+(bytes([key])+blob.translate(bytes(i ^ key for i in range(256)))).hex().encode('ascii')
            if item=='savedata':
                fragment=('<description>'+html.escape(note)+'</description>').encode()
                b=re.sub(b'<description\\s*/>|<description>.*?</description>',lambda _:fragment,b,flags=re.S)
                b=re.sub(b'<dateSaved>[^<]+',b'<dateSaved>'+str(int(time.time()*1000)).encode(),b)
            dst.writestr(item,b)
    require(read(target)[1]==rows,'archive roundtrip failed')

def build(base, spec, prefix):
    key,rows=read(base)
    require(not any(x.startswith('LOG\t') for x in rows),'use a VSAV checkpoint')
    require(spec['sha256']==hashlib.sha256(Path(base).read_bytes()).hexdigest(),'wrong checkpoint')
    original=index(rows)
    g=original.copy()
    touched=set()
    steps=[]
    def new(s):
        require(re.fullmatch('[0-9]+',s) and s not in g and s not in original,'id collision '+s)
    def change(k,row):
        require(state(row)!=state(g[k]),'no change '+k)
        ops.append('/'.join(['D',k,state(row),state(g[k])]))
        g[k]=row
    def sr(s,where,ids):
        return '+/'+s+'/stack/'+';'.join(where+ids)+';@@1'
    def mark(s):
        touched.add(s)
        require(g[s]==sr(s,position(g[s]),members(g[s])),'unhandled stack encoding')
        for p in members(g[s]):
            require(position(g[p])==position(g[s]),'location mismatch '+p)
    def newpos(row,a,b):
        old=';'.join(a)+';'
        require(row.count(old)==1,'ambiguous position')
        return row.replace(old,';'.join(b)+';')
    for step in spec['steps']:
        ops=[]
        msg=step['text']
        require(msg.strip() and not any(x in msg for x in [ESC,BS,'\n','\t','\r']),'bad log message')
        for d in step.get('ops',[]):
            kind=d['op']
            k=d['id']
            require(k in g and 'piece;' in g[k] and not stack(g[k]),'unknown piece '+k)
            if kind=='field':
                fields=g[k].split('\t')
                ix=d['index']
                require(-len(state(g[k]).split('\t'))<ix<=-2,'field outside state')
                old=fields[ix].rstrip(BS)
                val=str(d['to'])
                require(old==str(d['from']) and re.fullmatch(r'-?[0-9]+|true|false',val),'field precondition '+k)
                fields[ix]=val+fields[ix][len(old):]
                change(k,'\t'.join(fields))
                continue
            s=d['stack']
            mark(s)
            ps=members(g[s])
            require(k in ps,'wrong stack '+k)
            where=position(g[s])
            if kind=='clone':
                # Only clone a generic marker with the same position and layers.
                p=d['new']
                new(p)
                unique=d['unique']
                require(re.fullmatch('[0-9]+',unique) and not any(';UniqueID;'+unique in q for q in g.values()),'bad UniqueID')
                r,n=re.subn(r';UniqueID;\d+', ';UniqueID;'+unique,g[k].replace('+/'+k+'/','+/'+p+'/',1))
                require(n==1,'missing UniqueID')
                ops.append(r)
                g[p]=r
                ps.insert(d['at'],p)
                change(s,sr(s,where,ps))
                continue
            if kind=='move':
                t=d['dest']
                require(t!=s,'same stack')
                if t in g:
                    mark(t)
                    dest=position(g[t])
                    target=members(g[t])
                else:
                    new(t)
                    dest=list(map(str,d['position']))
                    require(len(dest)==3 and re.fullmatch('[A-Za-z0-9 ._-]+',dest[0]) and all(x.isdigit()for x in dest[1:]),'bad coordinate')
                    require(not any(stack(v) and position(v)==dest for v in g.values()),'use existing stack')
                    target=[]
                ops.append('/'.join(['M',k]+dest+['null']+where+['null','solo']))
                g[k]=newpos(g[k],where,dest)
                if not target and t not in g:
                    g[t]=sr(t,dest,[k])
                    touched.add(t)
                    ops.append(g[t])
                else:
                    g[t]=sr(t,dest,[k]+target)
                    target.insert(d.get('at',len(target)),k)
                    if members(g[t])!=target:
                        change(t,sr(t,dest,target))
            elif kind=='remove':
                require(len(ps)>1,'cannot remove last marker with this adapter')
                ops.append('-/'+k)
                del g[k]
            else:
                raise ValueError('unknown operation '+kind)
            ps.remove(k)
            if ps:
                g[s]=sr(s,where,ps)
            else:
                del g[s]
                ops.append('-/'+s)
        steps.append((['null']+ops if ops else [])+['CHAT*** '+html.escape(msg,quote=False)])
    require(steps,'empty log')
    for s in list(touched):
        if s in g:
            mark(s)
    end=[]
    seen=set()
    def emit(k):
        if k not in g or k in seen:
            return
        if stack(g[k]):
            for p in members(g[k]):
                emit(p)
        end.append(g[k]+BS)
        seen.add(k)
    for row in rows:
        if row.startswith('+/'):
            if not row.endswith(BS):
                for k in g:
                    if k not in original:
                        emit(k)
            emit(row.split('/',2)[1])
            if not row.endswith(BS):
                require(end and end[-1].startswith('+/') and end[-1].endswith(BS),'missing piece terminator')
                end[-1]=end[-1][:-1]
        else:
            end.append(row)
    for k in g:
        emit(k)
    require(index(end)==g,'state serialization mismatch')
    log=rows+['LOG\t'+cmd+(BS if i+1<len(st) else '') for st in steps for i,cmd in enumerate(st)]
    targets=[Path(str(prefix)+ext) for ext in ('.vsav','.vlog')]
    require(not any(t.exists()for t in targets),'output exists, choose a new prefix')
    for dest,commands in zip(targets,[end,log]):
        serialize(base,dest,key,commands,spec['description'])
    print('Generated, not engine-verified:',len(steps),'steps,',len(g),'serialized records')

def verify(base,prefix,lib,module,java,javac):
    start=read(base)[1]
    paths=[Path(str(prefix)+s).resolve() for s in ('.vsav','.vlog')]
    log=read(paths[1])[1]
    require(log[:len(start)]==start and len(log)>len(start),'VLOG origin mismatch')
    src=Path(__file__).resolve().with_name('VerifyGame.java')
    with tempfile.TemporaryDirectory() as temp:
        subprocess.run([javac,'-d',temp,str(src)],check=True,timeout=60)
        allstates=[]
        for path in paths:
            cmd=[java,'-Xmx4096m','-cp',temp+os.pathsep+str(Path(lib).resolve()/'*'),'VerifyGame',str(Path(module).resolve()),str(path)]
            trial=subprocess.run(cmd,cwd=temp,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=240)
            output=trial.stdout.decode('utf8','replace')
            print(output[-1000:])
            require(trial.returncode==0 and 'VERIFIED' in output and 'Exception' not in output.split('Module initialized')[-1], 'engine failure')
            lines=(Path(temp)/(path.name+'.state')).read_bytes().splitlines()
            records=dict(x.split(b' ',1)for x in lines)
            require(len(records)==len(lines)>0,'duplicate state')
            allstates.append(records)
        diff=[k for k in set(allstates[0])|set(allstates[1]) if allstates[0].get(k)!=allstates[1].get(k)]
        require(not diff,'state differences '+str(diff[:20]))
        require('step 1 'in output,'log did not replay')
        print('MATCH',len(allstates[0]),'engine states,',len(re.findall(r'step \d+ nodes=',output)),'steps')

if __name__=='__main__':
    p=argparse.ArgumentParser()
    sub=p.add_subparsers(dest='mode')
    for mode in ('inventory','build','verify'):
        q=sub.add_parser(mode)
        q.add_argument('base')
        if mode=='inventory':
            q.add_argument('out')
        if mode=='build':
            q.add_argument('spec')
        if mode!='inventory':
            q.add_argument('prefix')
        if mode=='verify':
            q.add_argument('lib')
            q.add_argument('module')
            q.add_argument('--java',default='java')
            q.add_argument('--javac',default='javac')
    a=p.parse_args()
    if a.mode=='inventory':
        rows=read(a.base)[1]
        require(not any(x.startswith('LOG\t')for x in rows),'use VSAV')
        with open(a.out,'x',encoding='utf8') as f:
            for obj in inventory(index(rows)):
                f.write(json.dumps(obj,ensure_ascii=False)+'\n')
        print('sha256',hashlib.sha256(Path(a.base).read_bytes()).hexdigest())
    elif a.mode=='build':
        build(a.base,json.loads(Path(a.spec).read_text('utf-8-sig')),a.prefix)
    elif a.mode=='verify':
        verify(a.base,a.prefix,a.lib,a.module,a.java,a.javac)
    else:
        p.print_help()

