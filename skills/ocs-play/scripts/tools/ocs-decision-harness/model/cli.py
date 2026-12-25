"""模型会话层命令行。JSON 输出到标准输出，失败写标准错误并返回 2。Python 3.6+。

本命令行只读调度器的库，不替调度器报回结果；报回仍用 loop/cli.py 的 report 或运行层。
"""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.append(str(HERE.parent / 'loop'))

from model import core, dialog, protocol, resume, summary, toolset, usage  # noqa: E402


def emit(obj, error=False):
    stream = sys.stderr if error else sys.stdout
    stream.buffer.write((json.dumps(obj, ensure_ascii=False, indent=1) + '\n').encode('utf8'))


def scheduler(path):
    import scheduler as sched
    core.need(Path(path).is_file(), '没有这个调度器库 ' + str(path))
    sch = sched.Scheduler(path)
    core.need(sch.s, '尚未建立对局')
    return sch


def memory_head(state):
    """接了记忆库时取它当前的读点。取不到返回 None，读点比对会把记忆库列为未核对。"""
    path = state.get('links', {}).get('memory')
    if not path:
        return None
    try:
        import wire
        m = wire.mem()[0].get(path)
        return dict(seq=m['seq'], snapshot=m['snapshot'], rules_rev=m['records'][m['ruleset']]['rev'])
    except Exception:
        return None


def found_order(state, ins):
    """运行层已备好的资料（wire.order 写在 links.work/指令号/ 下）。只看有没有，不代为生成。"""
    work = state.get('links', {}).get('work')
    if not work:
        return None
    folder = Path(work) / ins['id']
    files = {k: str(folder / (k + '.json')) for k in ('context', 'request') if (folder / (k + '.json')).is_file()}
    return dict(folder=str(folder), files=files) if files else None


def session(a):
    pol = core.policy(a.policy)
    cat = toolset.load(a.catalog, pol) if getattr(a, 'catalog', None) else None
    return dialog.Session(usage.Usage(a.usage), core.roles(a.roles), pol, cat)


def run(a):
    if a.op == 'roles':
        r = core.roles(a.roles)
        return r['levels'][a.level] if a.level else {k: v['decides'] for k, v in r['levels'].items()}
    if a.op == 'tools':
        pol, r = core.policy(a.policy), core.roles(a.roles)
        offered, excluded = toolset.select(toolset.load(a.catalog, pol), r['levels'][a.level], a.level, a.sop,
                                           a.permission, pol, a.module, not a.opponent)
        return dict(tools=offered, excluded=excluded)
    if a.op == 'summary':
        req = core.read(a.request)
        ctx = req['materials']['files'].get('context')
        ctx = core.read(ctx) if ctx and Path(ctx).is_file() else None
        att = core.read(a.attempts) if a.attempts else None
        if a.check:
            errs = summary.check(core.read(a.check), req, core.policy(a.policy), att, ctx)
            return dict(ok=not errs, errors=errs)
        return summary.skeleton(req, att, ctx)
    s = session(a)
    if a.op == 'usage':
        out = dict(counts=s.u.counts(), by=a.by, rows=s.u.stats(a.by))
        if a.loop:
            out['ledger'] = s.u.reconcile(a.loop)
        if a.csv:
            out['files'] = s.u.export(a.csv)
        return out
    if a.op == 'grant':
        return dict(granted=s.u.grant(a.decision, a.what, a.amount, a.by, a.reason))
    if a.op == 'tool-result':
        c = s.tool_result(a.call, None if a.error else core.read(a.file), a.error, a.seconds)
        return dict(call=c['n'], status=c['status'])
    sch = scheduler(a.loop)
    state, ins = sch.s, sch.s['open']
    if a.op == 'resume':
        if a.verify:
            problems = resume.verify(core.read(a.verify), sch, s)
            return dict(ok=not problems, problems=problems)
        out = resume.pack(sch, s)
    elif a.op == 'next':
        core.need(ins and ins['kind'] == 'MODEL', '当前指令不是 MODEL。先用调度器取指令')
        for row in s.u.db.execute('select id from decision where closed is null and id!=?', (ins['id'],)).fetchall():
            s.abandon(row['id'], 'superseded')
        out = s.request(ins, state, core.read(a.order) if a.order else found_order(state, ins))
        if out['action'] == 'send':
            out['call'] = s.sent(out['request'])
    elif a.op == 'reply':
        raw = sys.stdin.buffer.read().decode('utf-8-sig') if a.file == '-' else \
            Path(a.file).read_bytes().decode('utf-8-sig')
        out = s.received(a.call, raw, state, a.tokens_in, a.tokens_out, a.seconds, memory_head(state))
    elif a.op == 'fail':
        out = s.failed(a.call, a.kind, a.seconds)
    elif a.op == 'reported':
        did = a.decision
        if a.rejected:
            out = s.reported(did, False, a.rejected)
        else:
            core.need(not ins or ins['id'] != did or state.get('confirm'), '调度器的当前指令仍是 {}，结果还没有报回'.format(did))
            out = s.reported(did)
    return out


def save(a, out):
    """--out：请求或报回单独写成文件，便于直接交给模型或 loop/cli.py report。"""
    if not a.out or not isinstance(out, dict):
        return out
    body = out.get('request') or out.get('report')
    core.write(a.out, body or out)
    if not body:
        return dict(file=str(a.out))
    return dict({k: v for k, v in out.items() if k not in ('request', 'report')}, file=str(a.out))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--roles')
    p.add_argument('--policy')
    p.add_argument('--out')
    sub = p.add_subparsers(dest='op')
    sub.required = True
    c = sub.add_parser('roles', help='各层职责')
    c.add_argument('level', nargs='?')
    c = sub.add_parser('tools', help='按层级、阶段和权限筛选工具')
    c.add_argument('catalog')
    c.add_argument('--level', required=True)
    c.add_argument('--sop', type=int, required=True)
    c.add_argument('--permission', default='plan_only')
    c.add_argument('--module')
    c.add_argument('--opponent', action='store_true', help='当前是对方环节')
    c = sub.add_parser('next', help='当前 MODEL 指令的下一步，需要发请求时登记一次模型请求')
    c.add_argument('loop')
    c.add_argument('usage')
    c.add_argument('--catalog')
    c.add_argument('--order')
    c = sub.add_parser('reply', help='交回模型原文，- 表示标准输入')
    c.add_argument('loop')
    c.add_argument('usage')
    c.add_argument('call', type=int)
    c.add_argument('file')
    c.add_argument('--tokens-in', type=int)
    c.add_argument('--tokens-out', type=int)
    c.add_argument('--seconds', type=float)
    c = sub.add_parser('fail', help='登记超时或中断')
    c.add_argument('loop')
    c.add_argument('usage')
    c.add_argument('call', type=int)
    c.add_argument('kind', choices=['timeout', 'interrupted'])
    c.add_argument('--seconds', type=float)
    c = sub.add_parser('tool-result', help='登记一次工具查询的结果')
    c.add_argument('usage')
    c.add_argument('call', type=int)
    c.add_argument('file', nargs='?')
    c.add_argument('--error')
    c.add_argument('--seconds', type=float)
    c = sub.add_parser('reported', help='调度器已收下报回，结束这次决策')
    c.add_argument('loop')
    c.add_argument('usage')
    c.add_argument('decision')
    c.add_argument('--rejected', help='调度器拒收时的原文')
    c = sub.add_parser('grant', help='玩家追加一次决策内的额度')
    c.add_argument('usage')
    c.add_argument('decision')
    c.add_argument('what')
    c.add_argument('amount', type=int)
    c.add_argument('--by', required=True)
    c.add_argument('--reason', required=True)
    c = sub.add_parser('resume', help='生成或核对会话恢复资料包')
    c.add_argument('loop')
    c.add_argument('usage')
    c.add_argument('--verify')
    c = sub.add_parser('usage', help='三类次数和用量统计')
    c.add_argument('usage')
    c.add_argument('--by', default='level')
    c.add_argument('--loop', help='同时与决策账对账')
    c.add_argument('--csv', help='导出索引表到该目录')
    c = sub.add_parser('summary', help='生成摘要底稿，或用 --check 核对摘要')
    c.add_argument('request')
    c.add_argument('--check')
    c.add_argument('--attempts')
    a = p.parse_args(argv)
    try:
        emit(save(a, run(a)))
    except (ValueError, KeyError, OSError) as e:
        emit(dict(error=str(e)), True)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
