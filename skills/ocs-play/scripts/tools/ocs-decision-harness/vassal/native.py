"""Private VASSAL instance. The installed module and input snapshots are read only."""
import base64
import hashlib
import html
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCRIPTS = ROOT / 'ocs-vassal-turn' / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import segment
from segment import require, ESC, BS

MOD = ROOT.parents[1] / 'CaseBlue GBII v6.22.0.vmod'
ENGINE = ROOT.parents[2] / 'VASSAL-3.7.12'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def catalog(mod):
    with zipfile.ZipFile(str(mod)) as z:
        meta = ET.fromstring(z.read('moduledata'))
        require('Case Blue' in meta.findtext('name') and meta.findtext('version') == '6.22.0',
                'expected Case Blue & GB II 6.22.0')
        tree = ET.fromstring(z.read('buildFile.xml'))
    sop, slots = [], {}
    for e in tree.iter():
        if e.tag.endswith('.ListTurnLevel') and e.get('property') == 'SoP':
            sop = e.get('list').split(',')
        if e.tag.endswith('.PieceSlot') and e.get('gpid'):
            slots[e.get('entryName')] = e.get('gpid')
    require(len(sop) == 34, 'unexpected SoP')
    return sop, slots


class EngineFailure(ValueError):
    """Only an unavailable Java worker may trigger version fallback."""
    def __init__(self, message, kind='exit'):
        super().__init__(message)
        self.kind=kind


class VerificationError(ValueError):
    """The engine ran, but the generated turn cannot be published."""


def process(cmd, cwd):
    worker = Path(cmd[0]).name.lower() in ('java.exe','java')
    try:
        if os.name=='nt' and worker:
            import isolated
            try:
                p=isolated.run(cmd,cwd)
            except isolated.LaunchError as exc:
                raise EngineFailure(str(exc),'launch') from exc
        else:
            try:
                p = subprocess.run(list(map(str, cmd)), cwd=str(cwd), stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, timeout=240)
            except OSError as exc:
                if not worker or not Path(cwd).is_dir():
                    raise
                raise EngineFailure(str(exc),'launch') from exc
    except subprocess.TimeoutExpired as exc:
        if not worker:
            raise ValueError('Compiler timed out') from exc
        raise EngineFailure('Java worker timed out after %ss' % exc.timeout,'timeout') from exc
    if not p.returncode:
        return
    log = p.stdout.decode('utf8','replace')[-1800:]
    if not worker:
        raise ValueError('Compiler failed: '+log)
    if p.returncode==65 and 'OCS_TASK_ERROR' in log.splitlines():
        raise ValueError('Turn execution failed: '+log)
    raise EngineFailure('Java worker exit %s: %s' % (p.returncode,log))


def call(engine, mod, source, instructions=None, save=False):
    with tempfile.TemporaryDirectory() as name:
        tmp = Path(name)
        process(['javac', '-encoding', 'UTF-8', '-d', tmp, SCRIPTS / 'VerifyGame.java',
                 HERE / 'NativeTurn.java'], tmp)
        cmd = [engine / 'jre/bin/java.exe', '-Xmx4096m', '-Duser.home='+name, '-cp',
               name + os.pathsep + str(engine / 'lib/*'), 'NativeTurn', mod.resolve(), source.resolve()]
        if instructions is not None:
            lines = []
            for args in instructions:
                line = '\t'.join(map(str, args))
                require(line.count('\t') == len(args)-1 and not any(c in line for c in '\r\n\x1b'),
                        'invalid argument')
                lines.append(line)
            (tmp/'actions').write_bytes('\n'.join(lines).encode())
            cmd.append('actions')
            if save:
                cmd.append('save')
        process(cmd, tmp)
        events = []
        for line in (tmp/'response').read_text('ascii').splitlines():
            key, *values = line.split('\t')
            events.append([key]+[base64.b64decode(v).decode() for v in values])
        require(events and events[-1][0] == 'TRACKER', 'worker did not finish')
        if save:
            return events, (tmp/'end.txt').read_bytes().decode().split(ESC)
        if instructions is not None:
            return events
        lines = (tmp/'states').read_bytes().splitlines()
        states = dict(x.split(b' ', 1) for x in lines)
        require(len(states) == len(lines) > 0, 'duplicate engine ID')
        return events, states


def publish_logs(tmp, source, events, end, messages):
    key, rows = segment.read(source)
    require(not any(r.startswith('LOG\t') for r in end), 'unexpected replay in checkpoint')
    groups = []
    for tag, *data in events:
        if tag == 'STEP':
            require(int(data[0]) == len(groups), 'out-of-order action')
            groups.append([])
        if tag == 'COMMAND':
            # Module.encode uses ESC between sibling commands. Reparent under
            # one VLOG step per decision and preserve all real subcommands.
            groups[-1].extend(x.rstrip(BS) for x in data[0].split(ESC) if x.strip(BS))
    require(len(groups) == len(messages) > 0, 'missing VLOG steps')
    for msg, commands in zip(messages, groups):
        if commands:
            rows.extend('LOG\t'+x+BS for x in ['null']+commands)
        require(msg and not any(c in msg for c in '\r\n\t\x1b\\'), 'unsafe log message')
        rows.append('LOG\tCHAT*** '+html.escape(msg, quote=False))
    for ext, data in [('vsav',end), ('vlog',rows)]:
        segment.serialize(source, tmp/('turn.'+ext), key, data, 'OCS 4.3 | '+str(len(groups))+' events')


def verify(engine, mod, source, folder, phases):
    start = segment.read(source)[1]
    log = segment.read(folder/'turn.vlog')[1]
    if log[:len(start)] != start:raise VerificationError('wrong replay origin')
    saved, a = call(engine, mod, folder/'turn.vsav')
    played, b = call(engine, mod, folder/'turn.vlog')
    if saved[-1] != played[-1]:raise VerificationError('SoP differs from VSAV')
    trace = [int(e[2].split('|')[1].split(';')[0]) for e in played if e[0]=='REPLAY']
    if trace != phases:raise VerificationError('SoP or step count differs: '+str(trace))
    diff = [k.decode() for k in a.keys() | b.keys() if a.get(k)!=b.get(k)]
    if diff:raise VerificationError('state differences '+str(diff[:20]))
    return dict(status='MATCH', states=len(a), steps=len(trace), sop=trace)
