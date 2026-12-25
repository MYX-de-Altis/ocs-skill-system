"""规划层候选行动枚举与行动排序。

枚举器回答“按计划、时序和资源，此刻哪些任务的哪类动作可以拿来办”，并列出被排除的及原因。
它不核对移动力、ZOC、堆叠、射程这类盘面合法性，这些在 unverified 里明示，交区域工具和执行器核对。
排序器只排先后，不选打法，也不估概率。
"""
import csv
import json
import os

from .plan import validate, need, text, num, task_class, CLASSES
from .deps import evaluate
from .resources import outstanding, _claims, _overlap, EPS

HERE = os.path.dirname(os.path.abspath(__file__))
SOP = os.path.join(os.path.dirname(HERE), 'memory-design', 'sop.csv')
UNVERIFIED = ['移动力与路线', 'ZOC 与堆叠', '射程与观察', '补给线与燃油', '模组专规']


def load_sop(path=None):
    with open(path or SOP, encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f))
    need(rows and [int(r['sop']) for r in rows] == list(range(len(rows))), '时序表须从 0 连续编号')
    return rows


def load_segments(path=None):
    with open(path or os.path.join(HERE, 'segments.json'), encoding='utf-8') as f:
        s = json.load(f)
    need(isinstance(s.get('ops'), dict), '环节动作表格式有误')
    return s['ops']


def candidates(plan, clock, role, sop_path=None, segments_path=None):
    """clock: {"turn","sop"}；role: 本方是 first 还是 second。任务用 ops 字段列出它可能用到的动作种类。"""
    validate(plan)
    need(role in ('first', 'second'), 'role 取 first 或 second')
    need(isinstance(clock, dict) and isinstance(clock.get('sop'), int), 'clock 须含 sop')
    rows, ops = load_sop(sop_path), load_segments(segments_path)
    need(0 <= clock['sop'] < len(rows), 'clock.sop 越出时序表')
    node = rows[clock['sop']]
    segment, actor = node['segment'], node['segment_actor']
    allowed = ops.get(segment)
    need(allowed is not None, '环节动作表里没有 ' + segment + '，无法枚举。补全 segments 文件后再试')
    states = evaluate(plan, clock)['tasks']
    claims = _claims(plan)
    out, excluded = [], []
    ours = actor == role
    for t in plan['tasks']:
        s = states[t['id']]
        if s['state'] not in ('ready', 'active'):
            excluded.append(dict(task=t['id'], reason=s['state'], because=s['because']))
            continue
        if not ours:
            excluded.append(dict(task=t['id'], reason='not_actor',
                                 because=['本环节行动方是 ' + actor + '，本方只能处理规则给出的选择']))
            continue
        want = t.get('ops', [])
        if not want:
            excluded.append(dict(task=t['id'], reason='no_ops', because=['任务没有列出 ops，无法判断适用环节']))
            continue
        fit = [o for o in want if o in allowed]
        if not fit:
            excluded.append(dict(task=t['id'], reason='wrong_segment',
                                 because=['环节 %s 只允许 %s' % (segment, '、'.join(allowed) or '无主动动作')]))
            continue
        busy = sorted({c['asset'] for c in claims for a in t.get('assets', [])
                       if c['asset'] == a and c['holder'] != t['id'] and _overlap(c.get('window'), t['window'])
                       and states.get(c['holder'], {}).get('state') in ('ready', 'active')})
        funded, gaps = True, {}
        for acc, amount in t.get('needs', {}).items():
            have = sum(outstanding(r) + r.get('paid', 0) for r in plan['reservations']
                       if r['holder'] == t['id'] and r['account'] == acc)
            if have + EPS < amount:
                funded = False
                gaps[acc] = amount - have
        cls, pri = task_class(plan, t)
        for o in fit:
            out.append(dict(id=t['id'] + '/' + o, task=t['id'], op=o, cls=cls, priority=pri, window=t['window'],
                            assets=t.get('assets', []), funded=funded, funding_gaps=gaps, contested_assets=busy,
                            unverified=UNVERIFIED))
        if cls != 'must':
            out.append(dict(id=t['id'] + '/forgo', task=t['id'], op='forgo', cls=cls, priority=pri,
                            window=t['window'], assets=[], funded=True, funding_gaps={}, contested_assets=[],
                            unverified=[], note='明确放弃本窗口，须由有权层决定'))
    return dict(clock=clock, segment=segment, actor=actor, ours=ours, allowed_ops=allowed, candidates=out,
                excluded=excluded,
                note='这是规划层的候选，不是规则合法性结论。unverified 所列各项须由区域工具核对后才能提交。')


def sequence(actions, clock=None, available=None):
    """给一组已选定的行动排先后。

    每项：{"id", "after":[先做的行动], "window":{"from","to"}, "cls", "priority", "chain":正在结算,
           "irreversible":不可撤回, "reveals":[会揭晓的事实], "needs_facts":[要等揭晓的事实],
           "costs":{账户:数量}, "mutex":[互斥的行动]}
    规则依次为：正在结算的先做；先后和信息依赖必须满足；按可办理的最早节点；窗口先关的先做；
    会揭晓别人所需信息的先做；可撤回的先于不可撤回的；must 先于 should 先于 may；priority 大的先；最后按 id。
    available 给出各账户可用量时，沿顺序累计扣减，钱不够的非 must 行动顺延到 deferred，must 行动列入 shortfall。
    """
    need(isinstance(actions, list) and actions, 'actions 须为非空列表')
    by = {}
    for a in actions:
        need(isinstance(a, dict) and text(a.get('id')) and a['id'] not in by, '行动 id 为空或重复')
        need(a.get('cls', 'should') in CLASSES, 'cls 取 ' + ' / '.join(CLASSES))
        w = a.get('window')
        need(w is None or (isinstance(w, dict) and isinstance(w.get('from'), int) and isinstance(w.get('to'), int)
                           and w['from'] <= w['to']), '「%s」window 无效' % a['id'])
        need(all(num(v) for v in a.get('costs', {}).values()), '「%s」costs 须为非负数' % a['id'])
        by[a['id']] = a
    for a in actions:
        need(all(x in by and x != a['id'] for x in a.get('after', []) + a.get('mutex', [])),
             '「%s」的 after 或 mutex 引用了未知行动' % a['id'])
    sop = None if clock is None else clock['sop']
    excluded, live = [], []
    for a in actions:
        if sop is not None and a.get('window') and a['window']['to'] < sop:
            excluded.append(dict(id=a['id'], why='窗口 %d–%d 已过' % (a['window']['from'], a['window']['to'])))
        else:
            live.append(a['id'])
    gone = {e['id'] for e in excluded}
    for i in list(live):
        dead = [x for x in by[i].get('after', []) if x in gone]
        if dead:
            live.remove(i)
            gone.add(i)
            excluded.append(dict(id=i, why='前置行动 %s 已不能办理' % '、'.join(dead)))
    revealers = {}
    for i in live:
        for f in by[i].get('reveals', []):
            revealers.setdefault(f, []).append(i)
    pre = {i: set(x for x in by[i].get('after', []) if x in live) for i in live}
    waits = {i: [] for i in live}
    for i in live:
        for f in by[i].get('needs_facts', []):
            srcs = [x for x in revealers.get(f, []) if x != i]
            if srcs:
                pre[i].update(srcs)
                waits[i].append('等 %s 揭晓 %s' % ('、'.join(srcs), f))
    useful = {i: sum(1 for j in live if j != i and set(by[i].get('reveals', [])) & set(by[j].get('needs_facts', [])))
              for i in live}
    ready_at = {}

    def key(i):
        a = by[i]
        w = a.get('window') or {}
        start = max([w.get('from', 0)] + [ready_at[x] for x in pre[i]])
        if sop is not None:
            start = max(start, sop)
        return (0 if a.get('chain') else 1, start, w.get('to', 10 ** 6), -useful[i], 1 if a.get('irreversible') else 0,
                CLASSES.index(a.get('cls', 'should')), -a.get('priority', 0), i)

    placed, out, left = [], [], set(live)
    while left:
        free = [i for i in left if pre[i] <= set(placed)]
        need(free, '行动的先后或信息依赖成环：' + '、'.join(sorted(left)))
        i = min(free, key=key)
        k = key(i)
        ready_at[i] = k[1]
        placed.append(i)
        left.remove(i)
        why = []
        if by[i].get('chain'):
            why.append('正在结算，先处理')
        if pre[i]:
            why.append('在 %s 之后' % '、'.join(sorted(pre[i])))
        why += waits[i]
        if useful[i]:
            why.append('它揭晓的信息有 %d 项行动在等' % useful[i])
        if by[i].get('window'):
            why.append('窗口 %d–%d' % (by[i]['window']['from'], by[i]['window']['to']))
        if by[i].get('irreversible'):
            why.append('不可撤回，排在同条件的可撤回行动之后')
        late = by[i].get('window') and k[1] > by[i]['window']['to']
        out.append(dict(id=i, sop=k[1], cls=by[i].get('cls', 'should'), why=why, late=bool(late)))

    # 互斥：只保留排在最前的一项
    alternates, taken = [], set()
    for row in list(out):
        rivals = set(by[row['id']].get('mutex', [])) | {j for j in by if row['id'] in by[j].get('mutex', [])}
        if rivals & taken:
            out.remove(row)
            alternates.append(dict(id=row['id'], why='与已排入的 %s 互斥，留作备选' % '、'.join(sorted(rivals & taken))))
        else:
            taken.add(row['id'])
    kept = {r['id'] for r in out}
    for row in list(out):
        lost = [x for x in pre[row['id']] if x not in kept]
        if lost:
            out.remove(row)
            kept.discard(row['id'])
            alternates.append(dict(id=row['id'], why='它的前置 %s 被留作备选' % '、'.join(lost)))

    deferred, shortfall = [], []
    if available is not None:
        need(isinstance(available, dict) and all(num(v) for v in available.values()), 'available 须为账户到数量的表')
        pool = dict(available)
        for row in list(out):
            a = by[row['id']]
            lack = {k: v - pool.get(k, 0) for k, v in a.get('costs', {}).items() if v > pool.get(k, 0) + EPS}
            blocked = [x for x in pre[row['id']] if x not in kept]
            if lack or blocked:
                if a.get('cls', 'should') == 'must' and lack:
                    shortfall.append(dict(id=row['id'], lack=lack))
                    row['unfunded'] = lack
                    continue
                out.remove(row)
                kept.discard(row['id'])
                deferred.append(dict(id=row['id'], why=('资源不足：' + '、'.join('%s 缺 %g' % kv for kv in sorted(lack.items())))
                                     if lack else '前置 %s 已顺延' % '、'.join(blocked)))
                continue
            for k, v in a.get('costs', {}).items():
                pool[k] = pool.get(k, 0) - v
            row['left_after'] = dict(pool)
    late = [r['id'] for r in out if r['late']]
    return dict(ok=not shortfall and not late, order=out, alternates=alternates, deferred=deferred, excluded=excluded,
                shortfall=shortfall, late=late)
