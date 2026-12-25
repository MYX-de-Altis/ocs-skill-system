"""OCS 主循环调度器与决策账的命令行入口。Python 3.6+。输出 UTF-8 JSON，失败写 stderr 并返回 2。"""
import argparse
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import scheduler
import wire
from ledger import need


def read(path):
    return json.loads(Path(path).read_text('utf-8-sig'))


def receipt(folder):
    """把 vassal/turn.py 已发布批次转成调度器回执。其他执行器按同一格式自行给出。"""
    folder = Path(folder)
    cp = read(folder / 'checkpoint.json')
    req = read(folder / 'request.json')['request']
    v = cp.get('verification', {})
    ok = v.get('status') == 'MATCH' and v.get('states', 0) > 0
    return dict(status='confirmed' if ok else 'unclear', verified=ok, start=req['sha256'], snapshot=cp['vsav'],
                pending=cp.get('pending'), events=[a['event'] for a in req['actions']],
                native_sop=cp.get('phase'), source=str(folder.resolve()))


def args():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='cmd')

    def command(name, *extra):
        c = sub.add_parser(name)
        c.add_argument('db', type=Path)
        for x in extra:
            c.add_argument(x, type=Path)
        return c
    command('init', 'config')
    command('next')
    command('report', 'result')
    command('status')
    command('journal').add_argument('--last', type=int, default=20)
    command('ledger').add_argument('--key')
    command('ask', 'question')
    command('record', 'attempt')
    command('inherit').add_argument('names', nargs=5, metavar=('GAME', 'SIDE', 'BRANCH', 'OLD', 'NEW'))
    c = command('link')
    c.add_argument('--config', type=Path, help='其余调度器配置，字段见 README')
    c.add_argument('--memory', type=Path, help='记忆库 SQLite')
    c.add_argument('--plan', type=Path, help='方向台导出的方案 JSON')
    c.add_argument('--turn', type=int)
    c.add_argument('--work', type=Path, help='备料目录，默认与对局文件同名的 .work')
    c.add_argument('--trial', action='store_true', help='试算：不查记忆库的正式性，只出方案')
    c.add_argument('--no-native', action='store_true', help='模组回合轨不可靠或不存在时，不比对原生阶段')
    command('step')
    command('l3', 'reply')
    command('board', 'plan')
    command('executed', 'batch')
    c = sub.add_parser('receipt')
    c.add_argument('batch', type=Path)
    a = p.parse_args()
    if not a.cmd:
        p.error('请选择命令')
    return a


def run(a):
    if a.cmd == 'receipt':
        return receipt(a.batch)
    if a.cmd in ('init', 'link'):
        need(not a.db.exists(), '文件已存在，换一个文件名')
    else:
        need(a.db.is_file(), '找不到对局文件')
    if a.cmd == 'link':
        return wire.link(a.db, read(a.config) if a.config else None, a.memory, a.plan, a.turn, a.work,
                         a.trial, not a.no_native)
    s = scheduler.Scheduler(a.db)
    if a.cmd == 'step':
        return wire.step(s)
    if a.cmd == 'l3':
        return wire.submit_l3(s, a.reply)
    if a.cmd == 'board':
        return wire.use_board(s, a.plan)
    if a.cmd == 'executed':
        return wire.executed(s, a.batch)
    if a.cmd == 'init':
        return s.init(read(a.config))
    if a.cmd == 'next':
        return s.next()
    if a.cmd == 'report':
        return s.report(read(a.result))
    if a.cmd == 'status':
        return s.status()
    if a.cmd == 'journal':
        return s.journal(a.last)
    if a.cmd == 'ledger':
        return s.ledger.history(key=a.key) if a.key else s.ledger.summary()
    if a.cmd == 'ask':
        return s.ledger.ask(**read(a.question))
    if a.cmd == 'record':
        return s.ledger.record(**read(a.attempt))
    if a.cmd == 'inherit':
        s.ledger.inherit(*a.names)
        return dict(inherited=a.names[4], root=a.names[3])


if __name__ == '__main__':
    try:
        out = run(args())
        sys.stdout.buffer.write((json.dumps(out, ensure_ascii=False, indent=2) + '\n').encode('utf8'))
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error, subprocess.SubprocessError) as e:
        sys.stderr.buffer.write((json.dumps({'error': str(e)}, ensure_ascii=False) + '\n').encode('utf8'))
        sys.exit(2)
