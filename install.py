"""Install OCS skills in a chosen project only. Never replace modified skills."""
from pathlib import Path
import shutil, hashlib, argparse, json

base=Path(__file__).resolve().parent
source=base/'skills' if (base/'skills/ocs-play').exists() else base/'.agents/skills'
names=('ocs-play','ocs-strategy','ocs-tactics','ocs-response','ocs-review')
def hashes(root):
    return {p.relative_to(root).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob('*') if p.is_file() and '__pycache__' not in p.parts}
def install(project):
    dest=project.resolve()/'.agents/skills'
    if not project.is_dir():raise ValueError('Choose an existing project')
    if dest.is_symlink() or dest.parent.is_symlink() or dest.resolve()!=dest:raise ValueError('Use a real local skill directory')
    for name in names:
        src=source/name
        dst=dest/name
        if not (src/'SKILL.md').is_file():raise ValueError('Missing '+name)
        if dst.is_symlink() or (dst.exists() and hashes(dst)!=hashes(src)):
            raise ValueError('Existing different skill, nothing installed: '+str(dst))
    for name in names:
        if not (dest/name).exists():
            shutil.copytree(str(source/name),str(dest/name),ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    return dict(installed=names,location=str(dest))
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('project',type=Path)
    print(json.dumps(install(p.parse_args().project)))
