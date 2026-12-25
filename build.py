"""Build an independent, deterministic, code-only OCS Skill System 2.0 release."""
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
    manifest={k[len(prefix):]:digest(v) for k,v in files.items() if k.startswith(prefix) and k!=prefix+'manifest.json'}
    payload=(json.dumps(manifest,indent=2,sort_keys=True)+'\n').encode()
    (source/'ocs-play/scripts/tools/manifest.json').write_bytes(payload)
    files[prefix+'manifest.json']=payload
    for n in ('README.md','install.py','init.json','test_system.py','test_v2.py'):
        files[n]=(base/n).read_bytes()
    files['README.md']=files['README.md'].replace(b'](skills/',b'](.agents/skills/')
    files['SHA256SUMS.txt']=''.join(digest(v)+'  '+k+'\n' for k,v in sorted(files.items())).encode()
    dest=base/'ocs-skills-2.0.zip'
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
        subprocess.check_call([sys.executable,'-B','-m','unittest','test_system','test_v2'],
             cwd=tmp,env=dict(os.environ,OCS_EMBED_DISABLE='1',PYTHONIOENCODING='utf8',PYTHONDONTWRITEBYTECODE='1'))
        os.replace(str(z),str(dest))
    print(dest.name,len(files),dest.stat().st_size,digest(dest.read_bytes()))

if __name__=='__main__':build()
