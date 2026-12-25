"""战术目标（L1 任务）的成功概率与成本估算。只读，不掷骰，不读写局面。

一项任务写成若干步骤。每步是一件已确定参加者和支付方式的事件，概率由 probability.evaluate 精确枚举，
本模块只负责把各步按调用方给定的成败去向连起来，算出整条链的成功概率、期望成本和最坏成本。

  python -B analysis_tools/task_estimate.py 输入.json|-

输入：
  {"task":"T1B", "start":"strike", "steps":[
    {"id":"strike", "query":{…probability 的输入…}, "success":{"metric":"p_dg"},
     "cost":{"air:D1":1}, "on_success":"assault_dg", "on_fail":"assault_plain"},
    {"id":"assault_dg", "query":{…}, "success":{"match":"DL\\d|Do\\d"}, "cost":{"B13.30":1}, "on_success":"done", "on_fail":"stop"}]}
success 必须明写，三种写法任选其一：
  {"results":[战果名…], "in":"effective_results"}   列出算作成功的战果，in 可指向嵌套分布，缺省用顶层 ways
  {"match":"正则"}                                   按战果名匹配
  {"metric":"p_dg"} 或 {"metric":"defender.p_mandatory"}   直接取 evaluate 给出的概率
on_success、on_fail 取步骤号、done（任务成功）或 stop（任务失败）。缺省时成功进下一步，最后一步成功为 done，失败为 stop。
前一步的结果会改变后一步的参数时，把后一步按情形拆成不同的步骤号。各步的骰相互独立。

边界：事件战果不等于任务成功。DG 不保证过桥，守军撤出不保证通路合法。成功判据是调用方的断言，输出里原样带回，
由目标验收另行核对。任何一步带 pending（拦截、领防、分损等未决事项）时整项返回 WAIT，不替未决方猜权重。
"""
import io
import json
import os
import re
import sys
from fractions import Fraction

if __package__ in (None, ''):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from analysis_tools.probability import evaluate  # noqa: E402

END = ('done', 'stop')
LIMIT = 24


def need(ok, why):
    if not ok:
        raise ValueError(why)


def pick(result, path):
    cur = result
    for part in path.split('.'):
        need(isinstance(cur, dict) and part in cur, '事件结果里没有 ' + path)
        cur = cur[part]
    return cur


def success_probability(result, rule, sid):
    need(isinstance(rule, dict) and len([k for k in ('results', 'match', 'metric') if k in rule]) == 1,
         '步骤 %s 的 success 须恰好给出 results、match、metric 之一' % sid)
    if 'metric' in rule:
        v = pick(result, rule['metric'])
        need(isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 1, '步骤 %s 的 metric 不是 0 到 1 的概率' % sid)
        return Fraction(v).limit_denominator(10 ** 12), [rule['metric']]
    dist = pick(result, rule['in']) if rule.get('in') else result
    need(isinstance(dist, dict) and isinstance(dist.get('ways'), dict) and dist.get('denominator'),
         '步骤 %s 指向的分布没有 ways 和 denominator' % sid)
    names = list(dist['ways'])
    if 'results' in rule:
        need(isinstance(rule['results'], list) and rule['results'], '步骤 %s 的 results 须为非空列表' % sid)
        unknown = [r for r in rule['results'] if r not in names]
        need(not unknown, '步骤 %s 的成功战果不在分布里：%s。可选：%s' % (sid, '、'.join(map(str, unknown)), '、'.join(names)))
        hit = list(rule['results'])
    else:
        pat = re.compile(rule['match'])
        hit = [n for n in names if pat.search(n)]
    return Fraction(sum(dist['ways'][n] for n in hit), dist['denominator']), hit


def estimate(task):
    need(isinstance(task, dict) and isinstance(task.get('steps'), list) and task['steps'], '需要 steps 列表')
    steps, order = {}, []
    for s in task['steps']:
        need(isinstance(s, dict) and isinstance(s.get('id'), str) and s['id'] and s['id'] not in steps and s['id'] not in END,
             '步骤 id 为空、重复或占用了 done、stop')
        need(isinstance(s.get('query'), dict), '步骤 %s 缺少 query' % s['id'])
        need(isinstance(s.get('cost', {}), dict) and all(isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0
                                                         for v in s.get('cost', {}).values()), '步骤 %s 的 cost 须为非负数' % s['id'])
        steps[s['id']] = s
        order.append(s['id'])
    for n, i in enumerate(order):
        s = steps[i]
        s = steps[i] = dict(s, on_success=s.get('on_success', order[n + 1] if n + 1 < len(order) else 'done'),
                            on_fail=s.get('on_fail', 'stop'))
        for k in ('on_success', 'on_fail'):
            need(s[k] in END or s[k] in steps, '步骤 %s 的 %s 指向未知步骤 %s' % (i, k, s[k]))
    start = task.get('start', order[0])
    need(start in steps, 'start 指向未知步骤')

    # 逐步取事件分布。任何一步未决即整项等待
    probs, sources, waits = {}, {}, []
    for i in order:
        r = evaluate(steps[i]['query'])
        if r.get('status') == 'WAIT':
            waits.append(dict(step=i, pending=r.get('pending')))
            continue
        p, hit = success_probability(r, steps[i].get('success'), i)
        probs[i] = p
        sources[i] = dict(event=r.get('event'), boundary=r.get('boundary'), success=steps[i]['success'], counted=hit,
                          p_step='%d/%d' % (p.numerator, p.denominator), p_step_value=float(p))
    if waits:
        return dict(status='WAIT', task=task.get('task'), pending=waits,
                    note='有步骤带未决事项。先由有权方决定，再估算；本工具不为未决选择猜权重。')

    paths = []

    def walk(i, p, cost, trail):
        need(len(trail) < LIMIT and i not in [t[0] for t in trail], '步骤的去向成环，或超过 %d 层' % LIMIT)
        s = steps[i]
        spent = dict(cost)
        for k, v in s.get('cost', {}).items():
            spent[k] = spent.get(k, 0) + Fraction(v).limit_denominator(10 ** 6)
        for ok, q in ((True, probs[i]), (False, 1 - probs[i])):
            if q == 0:
                continue
            nxt = s['on_success'] if ok else s['on_fail']
            t = trail + [(i, 'success' if ok else 'fail')]
            if nxt in END:
                paths.append(dict(steps=t, p=p * q, cost=spent, end=nxt))
            else:
                walk(nxt, p * q, spent, t)

    walk(start, Fraction(1), {}, [])
    total = sum(x['p'] for x in paths)
    need(total == 1, '内部错误：分支概率合计不为 1')
    win = sum(x['p'] for x in paths if x['end'] == 'done')
    accounts = sorted({k for x in paths for k in x['cost']})
    frac = lambda f: dict(value=float(f), fraction='%d/%d' % (f.numerator, f.denominator), source='tool:task_estimate')
    expected = {k: sum(x['p'] * x['cost'].get(k, 0) for x in paths) for k in accounts}
    used = sorted({i for x in paths for i, _ in x['steps']})
    return dict(status='ANALYSIS', task=task.get('task'), p_success=frac(win),
                expected_cost={k: frac(v) for k, v in expected.items()},
                max_cost={k: float(max(x['cost'].get(k, 0) for x in paths)) for k in accounts},
                cost_if_success={k: frac(sum(x['p'] * x['cost'].get(k, 0) for x in paths if x['end'] == 'done') / win)
                                 for k in accounts} if win else {},
                paths=[dict(steps=['%s:%s' % t for t in x['steps']], end=x['end'], p=float(x['p']),
                            fraction='%d/%d' % (x['p'].numerator, x['p'].denominator),
                            cost={k: float(v) for k, v in x['cost'].items()}) for x in sorted(paths, key=lambda x: -x['p'])],
                steps=sources, unreached=[i for i in order if i not in used],
                boundary='成功判据由调用方给定。事件战果不等于任务达成，分损、退却、推进和通路合法性另行核对。')


def main(argv):
    out = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', newline='\n')
    try:
        need(len(argv) == 1, '用法：task_estimate.py 输入.json|-')
        raw = sys.stdin.buffer.read().decode('utf-8-sig') if argv[0] == '-' else io.open(argv[0], encoding='utf-8-sig').read()
        data = json.loads(raw)
        result = [estimate(x) for x in data] if isinstance(data, list) else estimate(data)
    except (ValueError, KeyError, IOError) as e:
        sys.stderr.write('ERROR ' + str(e) + '\n')
        return 2
    out.write(json.dumps(result, ensure_ascii=False, indent=1) + '\n')
    out.flush()
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
