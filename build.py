"""Build an independent, deterministic, code-only OCS Skill System 2.1 release."""
from pathlib import Path
import hashlib, json, zipfile, os, tempfile, subprocess, sys
from install import source,names
base=Path(__file__).resolve().parent
def digest(data):
    return hashlib.sha256(data).hexdigest()

def build():
    allowed={'.py','.js','.cjs','.json','.csv','.md','.html','.java'}
    files={}
    for name in names:
        for p in (source/name).rglob('*'):
            if not p.is_file() or '__pycache__' in p.parts:continue
            if p.suffix not in allowed or p.is_symlink() or source not in p.resolve().parents:
                raise ValueError('Unexpected release input '+str(p))
            rel=p.relative_to(source).as_posix()
            if any(x in rel.split('/') for x in ('private','run','local','index','notes','batches','local-test')):
                raise ValueError('Private input '+rel)
            files['.agents/skills/'+rel]=p.read_bytes()
    prefix='.agents/skills/ocs-play/scripts/tools/'
    def tool_manifest(entries):
        hashes={k[len(prefix):]:digest(v) for k,v in entries.items()
                if k.startswith(prefix) and k!=prefix+'manifest.json'}
        return (json.dumps(hashes,indent=2,sort_keys=True)+'\n').encode()

    # Keep the source checkout verifiable independently of the runtime ZIP.
    (source/'ocs-play/scripts/tools/manifest.json').write_bytes(tool_manifest(files))
    fixtures=tuple(prefix+'ocs-decision-harness/'+p for p in
                   ('acceptance/examples/bridge/', 'acceptance/examples/layers/',
                    'memory-design/example/'))
    test_files={k:v for k,v in files.items() if k.startswith(fixtures) or Path(k).match('test_*.py')}
    files={k:v for k,v in files.items() if k not in test_files}
    files[prefix+'manifest.json']=tool_manifest(files)
    for n in ('install.py','init.json','LICENSE'):
        files[n]=(base/n).read_bytes()
    dest=base/'ocs-skills-2.1.zip'
    with tempfile.TemporaryDirectory(dir=str(base)) as tmp:
        z=Path(tmp)/'release.zip'
        with zipfile.ZipFile(str(z),'w') as archive:
            for k,v in sorted(files.items()):
                item=zipfile.ZipInfo(k)
                item.compress_type=zipfile.ZIP_DEFLATED
                archive.writestr(item,v)
        with zipfile.ZipFile(str(z)) as archive:
            if archive.testzip() is not None:raise ValueError('Bad archive')
            archive.extractall(tmp)
        # Run the source tests against the extracted release without shipping them.
        for name in ('test_system.py','test_v2.py'):
            (Path(tmp)/name).write_bytes((base/name).read_bytes())
        env=dict(os.environ,OCS_EMBED_DISABLE='1',PYTHONIOENCODING='utf8',PYTHONDONTWRITEBYTECODE='1')
        subprocess.check_call([sys.executable,'-B','-m','unittest','test_system','test_v2'],cwd=tmp,env=env)
        # Restore only fixtures and tests. All production modules must come from the ZIP.
        for name,payload in test_files.items():
            target=Path(tmp)/name
            target.parent.mkdir(exist_ok=True,parents=True)
            with target.open('xb') as out:out.write(payload)
        harness=Path(tmp)/prefix/'ocs-decision-harness'
        subprocess.check_call([sys.executable,'-B','-c',
            'import unittest, test_acceptance; '
            'suite=unittest.defaultTestLoader.loadTestsFromModule(test_acceptance); '
            'result=unittest.TextTestRunner().run(suite); '
            'raise SystemExit(0 if result.testsRun>=47 and result.wasSuccessful() and not result.skipped else 1)'],
            cwd=str(harness/'acceptance'),env=env)
        subprocess.check_call([sys.executable,'-B',str(harness/'tools/cli.py'),'validate'],
                              cwd=tmp,env=env,stdout=subprocess.DEVNULL)
        os.replace(str(z),str(dest))
    print(dest.name,len(files),dest.stat().st_size,digest(dest.read_bytes()))

if __name__=='__main__':build()
