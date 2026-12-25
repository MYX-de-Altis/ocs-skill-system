"""验收层命令行。Python 3.6+。用法见 README.md。

验收目录 DIR 的约定：
  goals/<目标>.json   验收说明          state/<目标>.json  目标状态
  facts.json          最近一份事实快照   evidence.jsonl     证据，一行一条，按 id 去重
  requests.json       待确认的请示       confirm.json       已校验的确认
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import confirm as cf
import goal
import layers
import notify
from evaluate import digest, evaluate


def load(path):
    return json.loads(Path(path).read_text('utf-8-sig'))


def dump(path, obj):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + '\n', 'utf8')


def load_dir(root, sub):
    d = Path(root) / sub
    return {p.stem: load(p) for p in sorted(d.glob('*.json'))} if d.is_dir() else {}


def load_opt(path, default):
    return load(path) if Path(path).is_file() else default


def specs_of(root):
    specs = {s['id']: s for s in load_dir(root, 'goals').values()}
    for s in specs.values():
        bad = goal.validate_spec(s, specs.get(s.get('parent')))
        goal.need(not bad, '验收说明 {} 不合格：{}'.format(s['id'], '；'.join(bad[:5])))
    return specs


def states_of(root, specs):
    by_goal = {s['goal']: s for s in load_dir(root, 'state').values()}
    return {g: by_goal[g] for g in specs if g in by_goal}


def append_evidence(root, records):
    """按 id 去重追加。返回新写入的条数。"""
    path = Path(root) / 'evidence.jsonl'
    seen = set()
    if path.is_file():
        for line in path.read_text('utf8').splitlines():
            if line.strip():
                seen.add(json.loads(line)['id'])
    new = [r for r in records if r['id'] not in seen]
    if new:
        with path.open('a', encoding='utf8') as f:
            for r in new:
                f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + '\n')
    return len(new)


def run_step(root, facts=None, kind=None, instruction=None, dry=False, layer=None):
    """验收目录里的全部目标。返回摘要；dry 为真时不落盘。"""
    root = Path(root)
    specs = specs_of(root)
    facts = facts if facts is not None else load(root / 'facts.json')
    states = states_of(root, specs)
    results = goal.step_all(specs, states, facts, load_opt(root / 'confirm.json', {}), layer)
    reqs = [r for g in sorted(results) for r in results[g]['requests']]
    out = dict(goals={}, requests=[cf.ask(r) for r in reqs], dependency=notify.to_dependency(specs, results))
    for g in sorted(results):
        ev = results[g]['evidence']
        out['goals'][g] = dict(status=results[g]['state']['status'], verdict=ev['verdict'], evidence=ev['id'],
                               event=ev.get('event'), progress=ev['summary']['progress'], open=ev['summary']['open'])
        if 'outcome' in ev['summary']:
            out['goals'][g]['outcome'] = {k: ev['summary']['outcome'].get(k) for k in ('name', 'provisional')}
    if kind:
        out['scheduler'] = notify.to_scheduler(kind, specs, results, instruction)
    if not dry:
        for g in results:
            dump(root / 'state' / (g + '.json'), results[g]['state'])
        dump(root / 'facts.json', facts)
        dump(root / 'requests.json', reqs)
        out['evidence_written'] = append_evidence(root, [results[g]['evidence'] for g in sorted(results)])
    return out


def check(root, payload, allow_unbound=False):
    """调度器的核算工具。payload = {instruction, report, snapshot}，返回 {ok, defects, by}。

    只看验收目录里的验收说明和事实，不看 report 里模型对结果的说法：
    - 提案带下级验收说明（proposal.acceptance）时，校验格式、层级要求和上级指定的条件；
    - 报回 done 时，绑定的目标须已由事实验收为达成，且事实快照与调度器盘面一致。
    """
    ins, rep = payload.get('instruction') or {}, payload.get('report') or {}
    target = (ins.get('question') or {}).get('target') or ins.get('focus') or ins.get('item')
    specs = specs_of(root)
    defects = []
    prop = rep.get('proposal')
    acc = prop.get('acceptance') if isinstance(prop, dict) else None
    for spec in ([acc] if isinstance(acc, dict) else acc or []):
        name = spec.get('id', '?') if isinstance(spec, dict) else '?'
        up = spec.get('parent') if isinstance(spec, dict) else None
        bad = goal.validate_spec(spec, specs.get(up))
        if up and up not in specs:
            bad.append('找不到上级目标 {} 的验收说明'.format(up))
        defects += [dict(id='accept:spec:{}:{}'.format(name, digest(b)), text='{}：{}'.format(name, b)) for b in bad]
    if rep.get('done'):
        bound = sorted(g for g, s in specs.items()
                       if target in (g, s.get('bind', {}).get('item'), s.get('bind', {}).get('plan')))
        fpath = Path(root) / 'facts.json'
        if not bound:
            if not allow_unbound:
                defects.append(dict(id='accept:unbound:' + str(target), text='该事项没有验收条件，不能由模型宣告完成'))
        elif not fpath.is_file():
            defects.append(dict(id='accept:no-facts', text='没有事实快照，无法验收'))
        else:
            facts = load(fpath)
            if facts.get('snapshot') != payload.get('snapshot'):
                defects.append(dict(id='accept:stale-facts', text='事实快照 {} 与当前盘面 {} 不一致，须先刷新事实'.format(
                    facts.get('snapshot'), payload.get('snapshot'))))
            else:
                results = goal.step_all(specs, states_of(root, specs), facts, load_opt(Path(root) / 'confirm.json', {}))
                for g in bound:
                    st = results[g]['state']['status']
                    if st != 'achieved':
                        defects += notify.unmet(results[g]) or [dict(
                            id='accept:{}:{}'.format(g, st), text='目标 {} 尚未达成，状态 {}'.format(g, st))]
    return dict(ok=not defects, defects=defects, by='tool:acceptance')


def main(argv=None):
    ap = argparse.ArgumentParser(description='OCS 独立目标验收')
    sub = ap.add_subparsers(dest='cmd')
    p = sub.add_parser('validate', help='校验验收说明'); p.add_argument('spec'); p.add_argument('--parent')
    p = sub.add_parser('inherit', help='把上级指定的条件并进下级草案'); p.add_argument('parent'); p.add_argument('draft')
    p = sub.add_parser('eval', help='对一条条件求值'); p.add_argument('condition'); p.add_argument('facts')
    p = sub.add_parser('step', help='验收目录里的全部目标并落盘')
    p.add_argument('dir'); p.add_argument('--facts'); p.add_argument('--kind', choices=sorted(notify.ALLOW))
    p.add_argument('--instruction'); p.add_argument('--layers'); p.add_argument('--dry', action='store_true')
    p = sub.add_parser('command', help='有权方的命令：activate、cancel、reopen、revise')
    p.add_argument('dir'); p.add_argument('file')
    p = sub.add_parser('reply', help='登记确认人对请示的答复'); p.add_argument('dir'); p.add_argument('file')
    p = sub.add_parser('review', help='校验模型的复核意见'); p.add_argument('dir'); p.add_argument('file')
    p = sub.add_parser('check', help='调度器核算工具：标准输入 JSON，标准输出 {ok, defects}')
    p.add_argument('dir'); p.add_argument('--allow-unbound', action='store_true')
    p = sub.add_parser('technical', help='技术层：整理执行回执')
    p.add_argument('receipt'); p.add_argument('--start'); p.add_argument('--batch-sha')
    p = sub.add_parser('rules', help='规则层：按规则集核对一批动作')
    p.add_argument('ruleset'); p.add_argument('actions'); p.add_argument('before'); p.add_argument('after', nargs='?')
    p = sub.add_parser('effects', help='效果层：比对预期与实际变化')
    p.add_argument('expect'); p.add_argument('before'); p.add_argument('after')
    a = ap.parse_args(argv)
    code = 0
    try:
        if a.cmd == 'validate':
            bad = goal.validate_spec(load(a.spec), load(a.parent) if a.parent else None)
            out, code = dict(ok=not bad, defects=bad), 1 if bad else 0
        elif a.cmd == 'inherit':
            out = goal.inherit(load(a.parent), load(a.draft))
        elif a.cmd == 'eval':
            facts = load(a.facts)
            goal.check_facts(facts)
            out = evaluate(load(a.condition), facts)
        elif a.cmd == 'step':
            out = run_step(a.dir, load(a.facts) if a.facts else None, a.kind,
                           load(a.instruction) if a.instruction else None, a.dry,
                           load(a.layers) if a.layers else None)
        elif a.cmd == 'command':
            cmd = load(a.file)
            specs = specs_of(a.dir)
            goal.need(cmd.get('goal') in specs, '找不到目标 ' + str(cmd.get('goal')))
            spec = specs[cmd['goal']]
            state = states_of(a.dir, specs).get(spec['id']) or goal.new_state(spec, cmd.get('at'))
            res = goal.command(spec, state, cmd)
            if cmd['op'] == 'revise':
                dump(Path(a.dir) / 'goals' / (spec['id'] + '.json'), cmd['spec'])
            dump(Path(a.dir) / 'state' / (spec['id'] + '.json'), res['state'])
            out = dict(goal=spec['id'], status=res['state']['status'], events=res['events'])
        elif a.cmd in ('reply', 'review'):
            body = load(a.file)
            reqs = {r['token']: r for r in load_opt(Path(a.dir) / 'requests.json', [])}
            goal.need(body.get('token') in reqs, '口令不符：没有这条待确认的请示')
            req = reqs[body['token']]
            if a.cmd == 'review':
                bad = cf.check_review(req, body)
                out, code = dict(ok=not bad, defects=bad), 1 if bad else 0
            else:
                got = cf.accept_reply(req, body)
                if not got.get('deferred'):
                    path = Path(a.dir) / 'confirm.json'
                    allc = load_opt(path, {})
                    allc.setdefault(req['goal'], {})[req['criterion']] = got
                    dump(path, allc)
                out = dict(ok=True, accepted=got)
        elif a.cmd == 'check':
            out = check(a.dir, json.loads(sys.stdin.buffer.read().decode('utf-8-sig')), a.allow_unbound)
        elif a.cmd == 'technical':
            exp = {k: v for k, v in (('start', a.start), ('batch_sha', a.batch_sha)) if v}
            out = layers.technical(load(a.receipt), exp)
        elif a.cmd == 'rules':
            out = layers.rules(load(a.ruleset), load(a.actions), load(a.before), load(a.after) if a.after else None)
        elif a.cmd == 'effects':
            out = layers.effects(load(a.expect), load(a.before), load(a.after))
        else:
            ap.print_help()
            return 2
    except (ValueError, KeyError, OSError) as e:
        sys.stderr.buffer.write(('错误：' + str(e) + '\n').encode('utf8'))
        return 2
    sys.stdout.buffer.write((json.dumps(out, ensure_ascii=False, sort_keys=True, indent=None if a.cmd == 'check' else 2)
                             + '\n').encode('utf8'))
    return code


if __name__ == '__main__':
    sys.exit(main())
