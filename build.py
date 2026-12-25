"""Freeze a local allowlist into a portable Agent Skills distribution. No saves or indices."""
from pathlib import Path
import hashlib, json, zipfile

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
H = ROOT / 'ocs-decision-harness'
DEST = BASE / 'skills/ocs-play/scripts/tools'
FILES = {
    '': 'engine.py audit.py report.py run.py offline.py dashboard.html MODEL.md',
    'bridge': 'freeze.json scenario.json',
    'loop': 'scheduler.py ledger.py reuse.py cli.py wire.py README.md',
    'memory': 'store.py context.py batch.py rules.py cli.py README.md',
    'embedding': '__init__.py ocs_vectors.py README.md',
    'memory-design': 'profiles.csv sop.csv acceptance.csv record.schema.json',
    'directions': 'l3.cjs plan.js L3.md',
    'analysis_tools': '__init__.py combat.py probability.py ocs_crt_calculator.py examples.json README.md',
    'vassal': 'actions.py board.py field_ops.py native.py NativeTurn.java resolve.py turn.py sector.json P0.md README.md',
}
def freeze():
    paths = [H / d / f for d, names in FILES.items() for f in names.split()]
    paths += [ROOT/'ocs-vassal-turn/scripts'/f for f in ('segment.py','ledger.py','VerifyGame.java')]
    manifest = {}
    for src in paths:
        name = src.relative_to(ROOT).as_posix()
        dst = DEST / name
        dst.parent.mkdir(parents=True,exist_ok=True)
        raw = src.read_bytes()
        if name.endswith('/rules.py'):
            raw = raw.replace(b'SHARE = HERE.parents[3]',b"SHARE = Path(os.environ.get('OCS_RULES_ROOT', HERE.parents[3]))")
            raw = raw.replace(b"INDEX = HERE/'local'/'rules.json.gz'",b"INDEX = Path(os.environ.get('OCS_RULE_INDEX', HERE/'local'/'rules.json.gz'))")
        if name.endswith('/run.py'):
            raw = raw.replace(b"dest='op',required=True",b"dest='op'")
        dst.write_bytes(raw)
        manifest[name] = hashlib.sha256(raw).hexdigest()
    (DEST/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf8')
    return manifest

if __name__=='__main__':
    # A parallel checkout may be on an incompatible scheduler protocol.
    # Subsequent builds always use the frozen, tested tool set.
    lock=DEST/'manifest.json'
    files=json.loads(lock.read_text('utf8')) if lock.exists() else freeze()
    for p,expected in files.items():
        if hashlib.sha256((DEST/p).read_bytes()).hexdigest()!=expected:
            raise ValueError('Tool changed: '+p)
    with zipfile.ZipFile(str(BASE/'ocs-skills.zip'),'w',zipfile.ZIP_DEFLATED) as z:
        for f in sorted((BASE/'skills').rglob('*')):
            if not f.is_file() or f.suffix not in ('.py','.md','.json','.csv','.java','.html','.js','.cjs'):
                continue
            if DEST in f.parents and f != DEST/'manifest.json' and f.relative_to(DEST).as_posix() not in files:
                continue
            z.write(str(f),'.agents/'+f.relative_to(BASE).as_posix())
        for name in ('README.md','test_system.py','install.py'):
            if (BASE/name).exists():
                z.write(str(BASE/name),name)
    print('tools',len(files),'zip',BASE/'ocs-skills.zip')
