"""任务依赖关系求值器。输入计划和当前时点，输出每项任务此刻能不能办、为什么。

关系：
  after     先后。from 结束（无论成败）后 to 才能开始
  all       全部满足。of 全部达成后 to 才能开始
  any       任一满足。of 中一项达成即可
  mutex     互斥。一项已开始或达成，其余排除
  alt       替代。from 失败或被排除后 to 才启用，from 达成则 to 不再需要
  parallel  并行。声明互不等待，求值器核对它们之间确实没有先后弧和共用独占资产
  hold_until（任务字段） 保持到指定节点。达成后到该节点结束前为 holding，被破坏时由调用方改报 failed
  degrade_to（任务字段） 降级。本任务失败后改做的较低目标，达成时回合目标记为 degraded
求值只看计划里的状态和窗口，不判断规则合法性，也不推断战果。
"""
from .plan import validate, order, need, edge_ids, requirement_arcs

SATISFIED = ('done', 'holding')
DEAD = ('failed', 'abandoned', 'excluded', 'expired', 'impossible')
OVER = SATISFIED + DEAD + ('unnecessary',)


def evaluate(plan, clock=None):
    """clock 为 {"turn":回合,"sop":节点}。不给时点则不判窗口。"""
    validate(plan)
    need(clock is None or (isinstance(clock, dict) and isinstance(clock.get('sop'), int)), 'clock 须含 sop')
    tasks = {t['id']: t for t in plan['tasks']}
    edges = plan['edges']
    alts = {}                                    # 任务 → 它失败后的替代或降级
    for e in edges:
        if e['type'] == 'alt':
            alts.setdefault(e['from'], []).append((e['to'], 'alt'))
    for t in plan['tasks']:
        if t.get('degrade_to'):
            alts.setdefault(t['id'], []).append((t['degrade_to'], 'degrade'))
    state, why = {}, {}
    late = clock is not None and clock.get('turn', plan['turn']) > plan['turn']
    sop = None if clock is None else clock['sop']

    def satisfied(i):
        return state.get(i) in SATISFIED or any(satisfied(j) for j, _ in alts.get(i, []))

    def dead(i):
        return state.get(i) in DEAD and all(dead(j) for j, _ in alts.get(i, []))

    def started(i):
        return tasks[i].get('status', 'pending') in ('active', 'done')

    # 跑两遍：第二遍时替代和降级目标的状态已知，前置是否“已无替代”才判得准
    for i in order(plan) * 2:
        t, reasons = tasks[i], []
        status = t.get('status', 'pending')
        if status == 'done':
            h = t.get('hold_until')
            holding = h is not None and not late and (sop is None or sop <= h)
            state[i] = 'holding' if holding else 'done'
            if holding:
                reasons.append('须保持到节点 %d 结束，届时复核' % h)
        elif status in ('failed', 'abandoned', 'active'):
            state[i] = status
        else:
            verdict = None
            for e in edges:
                if e['type'] == 'mutex' and i in e['of']:
                    taken = [x for x in e['of'] if x != i and started(x)]
                    if taken:
                        verdict = 'excluded'
                        reasons.append('与已开始的 %s 互斥' % '、'.join(taken))
            for e in edges:
                if verdict:
                    break
                if e['type'] == 'alt' and e['to'] == i:
                    a = e['from']
                    if state[a] in SATISFIED:
                        verdict = 'unnecessary'
                        reasons.append('%s 已达成，替代方案不再需要' % a)
                    elif state[a] not in DEAD:
                        verdict = 'standby'
                        reasons.append('替代方案，待 %s 失败后启用' % a)
            for src in [x for x in tasks.values() if x.get('degrade_to') == i]:
                if verdict:
                    break
                if state[src['id']] in SATISFIED:
                    verdict = 'unnecessary'
                    reasons.append('%s 已达成，降级目标不再需要' % src['id'])
                elif state[src['id']] not in DEAD:
                    verdict = 'standby'
                    reasons.append('降级目标，待 %s 失败后启用' % src['id'])
            if not verdict:
                for e in edges:
                    if e['type'] == 'after' and e['to'] == i and state[e['from']] not in OVER:
                        verdict = 'blocked'
                        reasons.append('须等 %s 结束' % e['from'])
                    elif e['type'] == 'all' and e['to'] == i:
                        gone = [x for x in e['of'] if dead(x)]
                        lack = [x for x in e['of'] if not satisfied(x)]
                        if gone:
                            verdict = 'impossible'
                            reasons.append('前置 %s 已无法达成，也没有可用替代' % '、'.join(gone))
                        elif lack and verdict != 'impossible':
                            verdict = 'blocked'
                            reasons.append('须等 %s 全部达成' % '、'.join(lack))
                    elif e['type'] == 'any' and e['to'] == i and not any(satisfied(x) for x in e['of']):
                        if all(dead(x) for x in e['of']):
                            verdict = 'impossible'
                            reasons.append('%s 均已无法达成' % '、'.join(e['of']))
                        elif verdict != 'impossible':
                            verdict = 'blocked'
                            reasons.append('须等 %s 之一达成' % '、'.join(e['of']))
            if not verdict and (late or (sop is not None and sop > t['window']['to'])):
                verdict = 'expired'
                reasons.append('窗口 %d–%d 已过' % (t['window']['from'], t['window']['to']))
            if not verdict and sop is not None and sop < t['window']['from']:
                verdict = 'waiting_window'
                reasons.append('窗口从节点 %d 开始' % t['window']['from'])
            state[i] = verdict or 'ready'
        why[i] = reasons

    # 并行声明的一致性
    problems = []
    reach = {}
    for a, b in requirement_arcs(plan):
        reach.setdefault(a, set()).add(b)

    def reaches(a, b, seen=None):
        seen = seen or set()
        for n in reach.get(a, ()):
            if n == b or (n not in seen and not seen.add(n) and reaches(n, b, seen)):
                return True
        return False

    for e in edges:
        if e['type'] != 'parallel':
            continue
        for n, a in enumerate(e['of']):
            for b in e['of'][n + 1:]:
                if reaches(a, b) or reaches(b, a):
                    problems.append('%s 与 %s 声明并行，但二者之间有先后或前置关系' % (a, b))
                shared = set(tasks[a].get('assets', [])) & set(tasks[b].get('assets', []))
                if shared:
                    problems.append('%s 与 %s 声明并行，却共用独占资产 %s' % (a, b, '、'.join(sorted(shared))))
                if any(x['type'] == 'mutex' and a in x['of'] and b in x['of'] for x in edges):
                    problems.append('%s 与 %s 既声明并行又声明互斥' % (a, b))

    # 回合目标：主任务全部达成即达成。替代和降级目标不算主任务，互斥组只需其一
    secondary = {j for v in alts.values() for j, _ in v}
    objectives = {}
    for o in plan['objectives']:
        mine = [t['id'] for t in plan['tasks'] if t['objective'] == o['id']]
        primary = [i for i in mine if i not in secondary]
        groups, used = [], set()
        for e in edges:
            if e['type'] == 'mutex':
                g = [i for i in e['of'] if i in primary and i not in used]
                if len(g) > 1:
                    groups.append(g)
                    used.update(g)
        groups += [[i] for i in primary if i not in used]
        ok = bool(groups) and all(any(satisfied(i) for i in g) for g in groups)
        lost = [g for g in groups if all(dead(i) for i in g)]
        degraded = ok and any(state[i] not in SATISFIED and any(kind == 'degrade' and satisfied(j) for j, kind in alts.get(i, []))
                              for g in groups for i in g)
        holding = ok and any(state[i] == 'holding' for i in mine)
        if o.get('status', 'open') != 'open':
            status = o['status']
        elif not groups:
            status = 'unplanned'
        elif lost:
            status = 'failed'
        elif ok:
            status = 'degraded' if degraded else 'holding' if holding else 'achieved'
        else:
            status = 'open'
        objectives[o['id']] = dict(status=status, cls=o['class'],
                                   ready=[i for i in mine if state[i] == 'ready'],
                                   active=[i for i in mine if state[i] == 'active'],
                                   lost=[i for g in lost for i in g])
    return dict(clock=clock, tasks={i: dict(state=state[i], because=why[i]) for i in state},
                ready=[i for i in order(plan) if state[i] == 'ready'], objectives=objectives, problems=problems)


def linked(plan):
    """互斥组。同组任务最多只有一项真正消耗资源，冲突检测时只计需求最大的一项。additive 为真的边不并组。
    替代和降级不并组：原任务可能花完自己的额度才失败，替代方案的需求要另算。"""
    parent = {t['id']: t['id'] for t in plan['tasks']}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for e in plan['edges']:
        if e['type'] == 'mutex' and not e.get('additive'):
            for x in e['of'][1:]:
                parent[find(x)] = find(e['of'][0])
    return {i: find(i) for i in parent}
