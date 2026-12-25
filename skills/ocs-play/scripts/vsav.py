"""Match a save to a local VMOD and engine, then optionally play a private test branch."""
import argparse
import json
import os
import re
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET


def meta(path, entry='moduledata'):
    with zipfile.ZipFile(str(path)) as z:
        if entry not in z.namelist():
            return {}
        if z.getinfo(entry).file_size > 1048576:
            raise ValueError('Oversize metadata')
        root = ET.fromstring(z.read(entry))
    return {k: (root.findtext(k) or '').strip() for k in ('name', 'version', 'VassalVersion')}


def engine_version(folder):
    with zipfile.ZipFile(str(folder/'lib/Vengine.jar')) as z:
        props = z.read('META-INF/maven/org.vassalengine/vassal-app/pom.properties')
    return dict(line.split('=', 1) for line in props.decode().splitlines() if '=' in line).get('version')


def number(label):
    # Numeric order: 3.7.20 is newer than 3.7.9.
    if not label or not re.fullmatch(r'\d+(?:\.\d+)*',label):
        return None
    return tuple(int(i) for i in label.split('.'))


def ranked(options, target):
    if not options:
        return []
    want=number(target)
    if not want:
        return sorted(options,key=lambda row:(row[0]!=target,str(row[1])))
    same=[r for r in options if number(r[0])==want]
    high=sorted((r for r in options if number(r[0]) and number(r[0])>want),key=lambda r:number(r[0]))
    low=sorted((r for r in options if number(r[0]) and number(r[0])<want),key=lambda r:number(r[0]),reverse=True)
    return same+high[:1]+low[:1]+high[1:]+low[1:]


def engines(home,want):
    root=Path(home).resolve()
    direct=(root/'lib/Vengine.jar').is_file()
    paths=[root] if direct else []
    paths+=sorted((root.parent if direct else root).glob('VASSAL-*'))
    options=[]
    for d in dict.fromkeys(paths):
        try:
            v=engine_version(d)
            if number(v) and (d/'jre/bin/java.exe').is_file():
                options.append((v,d.resolve()))
        except (OSError,zipfile.BadZipFile,KeyError,ValueError):
            continue
    return [dict(version=v,path=str(d)) for v,d in ranked(options,want)]


def match(vsav, module, engine=None, exception=None, download='local'):
    """Identify the game first. Version differences are advisory."""
    vsav,module=Path(vsav).resolve(),Path(module).resolve()
    saved,info=meta(vsav),meta(vsav,'savedata')
    name=saved.get('name')
    ver=saved.get('version') or info.get('version')
    report=dict(name=name,save_mod=ver,saved_by=info.get('VassalVersion'),status='WAIT')
    if not name:
        return dict(report,reason='Cannot identify the game in the VSAV')
    if module.is_dir():
        compatible=[]
        for path in sorted(module.glob('*.vmod')):
            try:
                m=meta(path)
            except (OSError,zipfile.BadZipFile,ET.ParseError,ValueError):
                continue
            if m.get('name')==name and m.get('version')=='6.22.0':
                compatible.append((m['version'],path))
        matches=ranked(compatible,ver)
        if not matches:
            return dict(report,reason='No compatible local VMOD for this game',manual_download=True)
        if len(matches)>1 and matches[0][0]==matches[1][0]:
            return dict(report,reason='Choose a VMOD file among duplicate installations',candidates=[str(x[1]) for x in matches])
        module=matches[0][1]
    mod=meta(module)
    want=mod.get('VassalVersion') or info.get('VassalVersion')
    report.update(module=str(module),mod=mod.get('version'),required_engine=want)
    if name!=mod.get('name') or name!='OCS - Case Blue & GB II' or mod.get('version')!='6.22.0':
        return dict(report,reason='Wrong game or unsupported VMOD adapter. Select a supported local module.')
    home=engine or os.environ.get('OCS_VASSAL_ROOT')
    choices=engines(home,want) if home else []
    # Do not re-probe a failed engine on every segment of the same verified line.
    cp=vsav.with_name('checkpoint.json')
    if choices and vsav.name=='turn.vsav' and cp.exists():
        previous=json.loads(cp.read_text('utf-8-sig'))
        # Legacy untyped failures may only indicate a replay mismatch.
        failed={r['engine'] for r in previous.get('fallbacks',[])
                if r.get('kind') in ('launch','timeout','exit')}
        if previous.get('verification',{}).get('status')=='MATCH' and previous.get('engine'):
            choices.sort(key=lambda c: (c['path'] in failed,
                                        c['version']!=want and c['path']!=previous['engine']))
            report['previous_engine']=previous['engine']
    report.update(engines=choices,manual_download=not any(c['version']==want for c in choices))
    if report['manual_download'] and download=='manual':
        return dict(report,reason='Player chose manual installation. Recheck after installation.')
    if not choices:
        return dict(report,reason='No usable local VASSAL engine. Check OCS_VASSAL_ROOT or offer manual installation.')
    first=choices[0]
    mismatches=[]
    if ver!=mod['version'] or info.get('version') and info['version']!=ver:
        mismatches.append('module')
    if first['version']!=want:
        mismatches.append('engine')
    return dict(report,status='READY',engine=first['path'],engine_version=first['version'],mismatches=mismatches)


def engine_flags(versions):
    args=['--module',versions['module'],'--engine',versions['engine']]
    for candidate in versions.get('engines',[])[1:]:
        args+=['--fallback-engine',candidate['path']]
    return args


def stage(source,profile,order,finish=False):
    import subprocess
    script=Path(__file__).resolve().parent/'tools/ocs-decision-harness/vassal/staging.py'
    req=dict(vsav=str(source),profile=str(profile),order=order,finish=finish)
    proc=subprocess.run([sys.executable,'-B',str(script)],input=json.dumps(req).encode('utf8'),
                        stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    if proc.returncode:
        raise ValueError(proc.stderr.decode('utf8','replace')[-1200:])
    return json.loads(proc.stdout.decode('utf8'))


def trial(a, versions):
    from execute import call, check_verified
    from ocs import read, need, sha
    need(a.order and a.output and a.profile, 'Specify --order, --profile and --output')
    source, output, profile = a.vsav.resolve(), a.output.resolve(), a.profile.resolve()
    need(source.parent != output, 'Use a separate experiment directory')
    spec = read(a.order)
    need(set(spec) <= {'id','sha256','authority','tasks','answer','decisions'}, 'Unsupported trial parameters')
    need(spec.get('sha256') == sha(source), 'Wrong starting VSAV')
    spec['test'] = True
    if any(t.get('op')=='move' for t in spec.get('tasks',[])) and not output.exists():
        segment=stage(source,profile,spec,getattr(a,'finish',False))
        if segment['status']!='CHECKPOINT' or segment['remaining']:
            if segment['order']:
                segment['order'].pop('test',None)
            return dict(segment,simulated=True,published=False)
    prev = source.with_name('checkpoint.json')
    if source.name == 'turn.vsav' and prev.exists():
        cp = read(prev)
        need(not cp.get('field') or cp['field'].get('test') is True,
             'Live field checkpoint. Keep pending state and use read-only analysis.')
    output.parent.mkdir(parents=True,exist_ok=True)
    record = output.with_name(output.name+'.trial.json')
    request = output.with_name(output.name+'.order.json')
    frozen = dict(versions=versions, order=spec, profile=sha(profile), module_sha=sha(versions['module']))
    if not record.exists():
        need(not output.exists() and not output.with_name(output.name+'.journal').exists(),
             'Unknown output or journal. Do not reuse it.')
        with record.open('x',encoding='utf8') as f:
            json.dump(frozen,f)
    need(read(record)==frozen,'Trial changed. Resume with the original parameters.')
    if not request.exists():
        with request.open('x',encoding='utf8') as f:
            json.dump(spec,f)
    need(read(request)==spec,'Trial request changed')
    args=engine_flags(versions)
    result=call(args+['resolve',source,request,output,'--profile',profile])
    cp=read(output/'checkpoint.json')
    req=read(output/'request.json')['request']
    need(req['intent']['order']==spec and req['intent']['profile_sha']==frozen['profile']
         and cp['field']['test'] and sha(source)==spec['sha256'],'Trial provenance mismatch')
    check_verified(cp,req,cp['phase'],frozen['module_sha'])
    need(sha(output/'turn.vsav')==cp['vsav'] and sha(output/'turn.vlog')==cp['vlog'],'Changed trial output')
    return dict(result, simulated=True, published=True, versions=versions, vsav=str(output/'turn.vsav'),
                vlog=str(output/'turn.vlog'))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=['check','trial'])
    p.add_argument('vsav',type=Path)
    p.add_argument('module',type=Path)
    p.add_argument('engine',type=Path,nargs='?')
    p.add_argument('--version-exception',help=argparse.SUPPRESS)
    p.add_argument('--download',choices=['manual','local'],default='local')
    p.add_argument('--finish',action='store_true',help='publish the final deterministic segment')
    for key in ('order','output','profile'):
        p.add_argument('--'+key,type=Path)
    a=p.parse_args()
    try:
        result=match(a.vsav,a.module,a.engine,a.version_exception,a.download)
        if a.mode=='trial' and result['status']=='READY':
            result=trial(a,result)
        if a.mode=='trial' and not result.get('simulated'):
            print(json.dumps(result,ensure_ascii=True),file=sys.stderr)
            sys.exit(2)
        print(json.dumps(result,ensure_ascii=True,indent=2))
    except Exception as exc:
        print(json.dumps(dict(error=str(exc))),file=sys.stderr)
        sys.exit(2)
