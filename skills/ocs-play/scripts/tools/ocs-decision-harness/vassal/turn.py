"""OCS turn tool. Use python -B turn.py --help."""
import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
import native
from native import segment, require, sha
from board import Board
from actions import Plan, ledger
from analysis_tools.combat import calculate
from analysis_tools.probability import evaluate


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def write(path,data):
    with path.open('x',encoding='utf-8') as f:
        json.dump(data,f,ensure_ascii=False,indent=2)
        f.flush()
        os.fsync(f.fileno())


def attempt(engines,operation):
    failures=[]
    for root in dict.fromkeys(engines):
        try:
            return operation(root),str(root),failures
        except native.EngineFailure as e:
            failures.append(dict(engine=str(root),kind=e.kind,reason=str(e)[-800:]))
        except native.VerificationError as e:
            raise native.VerificationError('Verification failed on %s: %s' % (root,e)) from e
    raise ValueError('No local engine succeeded. Offer manual installation or pause. '+json.dumps(failures))


def run(src, request, out, mod=native.MOD, engine=native.ENGINE, fallbacks=()):
    src=src.resolve()
    out=out.resolve()
    fingerprint=sha(src)
    require(request['sha256']==fingerprint,'wrong VSAV fingerprint')
    manifest=dict(request=request,module=sha(mod))
    previous={}
    parent=src.with_name('checkpoint.json')
    if src.name=='turn.vsav' and parent.exists():
        previous=read(parent)
        require(previous['vsav']==fingerprint and previous['module']==manifest['module'],'checkpoint mismatch')
    if out.exists():
        old=read(out/'request.json')
        if 'intent' in request:
            old['request'].pop('actions',None)
        require(old==manifest,'output already used for a different request')
        result=read(out/'checkpoint.json')
        require(result['vsav']==sha(out/'turn.vsav') and result['vlog']==sha(out/'turn.vlog'),'modified outputs')
        return result
    out.parent.mkdir(parents=True,exist_ok=True)
    journal=out.with_name(out.name+'.journal')
    if not journal.exists():
        journal.mkdir()
        write(journal/'request.json',manifest)
    require(read(journal/'request.json')==manifest,'different request in recovery journal')
    lock=journal/'active'
    with lock.open('x'):
        pass
    try:
        board=Board(segment.read(src)[1])
        plan=Plan(board,native.catalog(mod),ledger.Journal(journal,'Batch'),previous)
        field=None
        if 'intent' in request:
            from resolve import Resolver
            require('actions' not in request and request['intent']['origin']==fingerprint,'invalid order envelope')
            actions,field=Resolver(plan,request['intent'],previous).execute()
            manifest=dict(manifest,request=dict(request,actions=actions))
        else:
            plan.compile(request['actions'])
        # Compile and draw once. Engine retries replay only the immutable instructions.
        def publish(selected):
            with tempfile.TemporaryDirectory(dir=str(out.parent)) as wd:
                temp=Path(wd)/'result'
                temp.mkdir()
                events,end=native.call(selected,mod,src,plan.instructions,save=True)
                alias=plan.validate(events,end)
                require(sha(src)==fingerprint,'input changed while executing')
                native.publish_logs(temp,src,events,end,plan.messages)
                checked=native.verify(selected,mod,src,temp,plan.phases)
                require(sha(src)==fingerprint and sha(mod)==manifest['module'],'input changed during replay')
                return alias,checked,(temp/'turn.vsav').read_bytes(),(temp/'turn.vlog').read_bytes()
        payload,selected,failures=attempt([engine]+list(fallbacks),publish)
        alias,checked,vsav,vlog=payload
        with tempfile.TemporaryDirectory(dir=str(out.parent)) as wd:
            temp=Path(wd)/'result'
            temp.mkdir()
            (temp/'turn.vsav').write_bytes(vsav)
            (temp/'turn.vlog').write_bytes(vlog)
            result=dict(engine=selected,fallbacks=failures,aliases=alias,first=plan.first,phase=board.phase,pending=plan.pending,
                        events=plan.history,verification=checked,module=manifest['module'],
                        vsav=sha(temp/'turn.vsav'),vlog=sha(temp/'turn.vlog'))
            if field is not None:
                for name,ids in field.get('change_T',{}).items():
                    field['change_T'][name]=[alias.get(k,k) for k in ids]
                result['field']=field
            write(temp/'request.json',manifest)
            write(temp/'checkpoint.json',result)
            temp.rename(out)
            return result
    finally:
        lock.unlink()


def compare_snapshot(before, path, mod):
    """Report externally returned board changes without trusting inferred decisions."""
    path=Path(path)
    digest=sha(path)
    previous=path.with_name('checkpoint.json')
    checked=False
    if path.name=='turn.vsav' and previous.exists():
        cp=read(previous)
        require(cp['module']==sha(mod) and cp['vsav']==digest,'returned checkpoint mismatch')
        checked=True
    after=Board(segment.read(path)[1])
    require(before.gb and after.gb and digest==sha(path),'layout or snapshot changed')
    changes=[]
    raw_only=0
    for uid in sorted(before.units.keys() | after.units.keys()):
        a,b=before.units.get(uid),after.units.get(uid)
        if a!=b:
            changes.append(dict(id=uid,before=a,after=b))
        elif before.g.get(uid)!=after.g.get(uid):
            raw_only+=1
    return dict(status='REVIEW',checkpoint_verified=checked,sha256=digest,
                phase_before=before.phase,phase_after=after.phase,changed=changes,raw_only=raw_only)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--module',type=Path,default=native.MOD)
    p.add_argument('--engine',type=Path)
    p.add_argument('--fallback-engine',dest='fallbacks',type=Path,action='append',default=[])
    sub=p.add_subparsers(dest='command')
    for name in ('field','resolve'):
        cmd=sub.add_parser(name,help='OCS sector query' if name=='field' else 'resolve a parameter order and verify native replay')
        cmd.add_argument('source',type=Path)
        cmd.add_argument('input',help='JSON file or - for stdin')
        cmd.add_argument('--profile',type=Path,default=native.HERE/'sector.json')
        if name=='resolve':
            cmd.add_argument('output',type=Path)
    for name in ('calc','probability'):
        cmd=sub.add_parser(name,help='read-only JSON query, no VSAV or real dice')
        cmd.add_argument('input',help='JSON file or - for stdin')
    for name in ('inspect','menu','apply','verify'):
        cmd=sub.add_parser(name)
        cmd.add_argument('source',type=Path)
        if name=='inspect':
            cmd.add_argument('--id')
            cmd.add_argument('--hex')
            cmd.add_argument('--name')
            cmd.add_argument('--map')
            cmd.add_argument('--limit',type=int,default=40)
        if name=='menu':
            cmd.add_argument('id')
        if name=='apply':
            cmd.add_argument('request',type=Path)
        if name in ('apply','verify'):
            cmd.add_argument('output',type=Path)
    a=p.parse_args()
    if not a.command:
        p.print_help()
        return
    if a.command in ('resolve','apply','menu','verify') and not a.fallbacks:
        sys.path.append(str(Path(__file__).resolve().parents[3]))
        from vsav import match
        versions=match(a.source,a.module,a.engine)
        if versions['status']!='READY':
            print(json.dumps(versions),file=sys.stderr)
            return 2
        a.module=Path(versions['module'])
        a.engine=Path(versions['engine'])
        a.fallbacks=[Path(x['path']) for x in versions['engines'][1:]]
    if a.command in ('field','resolve'):
        try:
            from resolve import query
            data=json.loads(sys.stdin.buffer.read().decode('utf-8-sig')) if a.input=='-' else read(Path(a.input))
            profile=read(a.profile)
            fp=sha(a.source)
            parent=a.source.with_name('checkpoint.json')
            prev=read(parent) if a.source.name=='turn.vsav' and parent.exists() else {}
            require(not prev or (prev['vsav']==fp and prev['module']==sha(a.module)),'wrong checkpoint')
            if a.command=='field':
                b=Board(segment.read(a.source)[1])
                if prev.get('field'):
                    require(prev['field']['profile']==sha(a.profile),'changed profile')
                report=dict(sha256=fp,results=[
                    compare_snapshot(b,d['returned'],a.module) if d['op']=='compare' else query(b,profile,prev,d)
                    for d in (data if isinstance(data,list) else [data])])
                require(sha(a.source)==fp,'source changed during query')
            else:
                require(data.get('sha256')==fp,'expected field sha256')
                intent=dict(origin=fp,profile=profile,profile_sha=sha(a.profile),order=data)
                cp=run(a.source,dict(sha256=fp,intent=intent),a.output,a.module,a.engine,a.fallbacks)
                report=dict(engine=cp.get('engine'),fallbacks=cp.get('fallbacks',[]),status='WAIT' if cp['pending'] else 'MATCH',verification=cp['verification'],
                            pending=cp['pending'],summary=cp['field']['summary'],output=str(a.output))
        except (KeyError,ValueError,IndexError,TypeError,OSError,OverflowError) as exc:
            print(json.dumps(dict(status='ERROR',reason=str(exc))),file=sys.stderr)
            return 2
    elif a.command in ('calc','probability'):
        try:
            data=json.loads(sys.stdin.buffer.read().decode('utf-8-sig')) if a.input=='-' else read(Path(a.input))
            fn=calculate if a.command=='calc' else evaluate
            if isinstance(data,list):
                require(data,'empty batch')
                report=[fn(item) for item in data]
            else:
                report=fn(data)
        except (ValueError, KeyError, TypeError, OSError, OverflowError) as exc:
            print(json.dumps(dict(status='ERROR',reason=str(exc))),file=sys.stderr)
            return 2
    elif a.command=='apply':
        report=run(a.source,read(a.request),a.output,a.module,a.engine,a.fallbacks)
    elif a.command=='verify':
        checkpoint=read(a.output/'checkpoint.json')
        require(sha(a.module)==checkpoint['module'] and sha(a.output/'turn.vsav')==checkpoint['vsav']
                and sha(a.output/'turn.vlog')==checkpoint['vlog'],'output or module mismatch')
        report,selected,failures=attempt([a.engine]+a.fallbacks,lambda e:native.verify(e,a.module,a.source,a.output,checkpoint['verification']['sop']))
        report.update(engine=selected,fallbacks=failures)
    else:
        b=Board(segment.read(a.source)[1])
        names,_=native.catalog(a.module)
        if a.command=='menu':
            b.unit(a.id)
            events,_,_=attempt([a.engine]+a.fallbacks,lambda e:native.call(e,a.module,a.source,[('menu',a.id,'')]))
            report=[e[2:] for e in events if e[0]=='MENU']
        else:
            vals=[u for u in b.units.values() if (not a.id or u['id']==a.id)
                  and (not a.name or a.name.lower() in u['name'].lower())
                  and (not a.map or u['position'][0]==a.map)
                  and (not a.hex or u['hex']==a.hex)]
            report=dict(sha256=sha(a.source),phase=b.phase,label=names[b.phase],
                        matches=len(vals),counters=vals[:a.limit])
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__':
    if hasattr(sys.stdout,'reconfigure'):
        sys.stdout.reconfigure(encoding='utf8')
    sys.exit(main())
