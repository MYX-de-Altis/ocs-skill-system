"""不同 Harness 版本的表现对比（11.14）。Python 3.6+。

输入是两份结果文件：同一组回归用例在两个版本下的 regress 输出，或两局的 stats 输出。
只比较两边都有的数值指标。方向表之外的指标只报变化，不评好坏。
"""
from common import need

LOWER = ('model_calls', 'repeat', 'revoked', 'ledger_refused', 'takeovers', 'failed', 'failure_rate', 'freezes',
         'not_recovered', 'omitted_count', 'unresolved_at_close', 'brier', 'mean_abs_error', 'cost',
         'input_tokens', 'output_tokens', 'handed_to_player', 'unplanned_stop', 'declined_confirm', 'expired',
         'forecast_after_outcome')
HIGHER = ('completion', 'auto_share', 'recovery_rate', 'recovered', 'passed', 'rate', 'confirmed_auto')
SKIP = ('seq', 'instructions', 'steps')


def flat(x, prefix=''):
    out = {}
    if isinstance(x, dict):
        for k, v in x.items():
            out.update(flat(v, prefix + '.' + str(k) if prefix else str(k)))
    elif isinstance(x, list):
        if prefix.split('.')[-1] == 'cases':
            for c in x:
                if isinstance(c, dict) and c.get('id'):
                    out.update(flat({k: v for k, v in c.items() if k != 'id'}, prefix + '.' + c['id']))
        elif prefix.split('.')[-1] == 'forecast_after_outcome':
            out[prefix] = len(x)
    elif isinstance(x, bool):
        out[prefix] = int(x)
    elif isinstance(x, (int, float)):
        out[prefix] = x
    return out


def verdict(name, a, b):
    leaf = name.split('.')[-1]
    if a == b:
        return 'same'
    if leaf == 'ok':
        return 'better' if b > a else 'worse'
    if leaf in LOWER:
        return 'better' if b < a else 'worse'
    if leaf in HIGHER:
        return 'better' if b > a else 'worse'
    return 'changed'


def compare(a, b):
    need(isinstance(a, dict) and isinstance(b, dict), '两份结果都须为对象')
    need(a.get('purpose') == b.get('purpose'), '两份结果的类型不同，不能比较')
    fa, fb = flat(a), flat(b)
    rows = []
    for name in sorted(set(fa) & set(fb)):
        if name.split('.')[-1] in SKIP:
            continue
        v = verdict(name, fa[name], fb[name])
        if v != 'same':
            rows.append(dict(metric=name, a=fa[name], b=fb[name], delta=round(fb[name] - fa[name], 6), verdict=v))
    count = {k: sum(r['verdict'] == k for r in rows) for k in ('better', 'worse', 'changed')}
    out = dict(purpose='comparison', a=dict(label=a.get('label'), version=a.get('version')),
               b=dict(label=b.get('label'), version=b.get('version')), compared=len(set(fa) & set(fb)),
               only_in_a=sorted(set(fa) - set(fb)), only_in_b=sorted(set(fb) - set(fa)),
               changes=rows, summary=count)
    if a.get('purpose') == 'regression':
        ok_a = {c['id']: c['ok'] for c in a.get('cases', [])}
        ok_b = {c['id']: c['ok'] for c in b.get('cases', [])}
        tr_a = {c['id']: c.get('trace_sha') for c in a.get('cases', [])}
        tr_b = {c['id']: c.get('trace_sha') for c in b.get('cases', [])}
        both = sorted(set(ok_a) & set(ok_b))
        out['cases'] = dict(broken=[i for i in both if ok_a[i] and not ok_b[i]],
                            fixed=[i for i in both if not ok_a[i] and ok_b[i]],
                            trace_changed=[i for i in both if tr_a[i] != tr_b[i]],
                            missing_in_b=sorted(set(ok_a) - set(ok_b)), new_in_b=sorted(set(ok_b) - set(ok_a)))
        out['regressed'] = bool(out['cases']['broken'] or out['cases']['missing_in_b'])
    else:
        same = all(a.get(k) == b.get(k) for k in ('game', 'scenario', 'module'))
        if not same:
            out['warning'] = '两份统计不是同一游戏、剧本或模组，差异不能归因于 harness 版本'
    return out
