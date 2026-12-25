"""L2 回合计划表与 L1 任务图（ocs-plan/1）。Python 3.6+，只用标准库。

一份计划文件是一方一个游戏回合的规划数据：全局回合计划、各方向分项目标（L2）、
战术任务节点与边（L1）、资源账户、预留、调拨申请。这里只做结构校验、分项视图、
跨回合结转和记忆记录导出，不读存档、不落子、不判断战果。
模组相关的内容（账户名、资产编号、时序表节点数）全部来自数据。
"""
import copy
import json

VERSION = 'ocs-plan/1'
CLASSES = ('must', 'should', 'may')          # 必须完成、争取完成、可放弃
TASK_STATUS = ('pending', 'active', 'done', 'failed', 'abandoned')
OBJ_STATUS = ('open', 'done', 'failed', 'dropped', 'carried')
EDGE_PAIR = ('after', 'alt')                 # {from, to}
EDGE_GATE = ('all', 'any')                   # {to, of:[...]}
EDGE_GROUP = ('mutex', 'parallel')           # {of:[...]}
CARRY = ('carry', 'review', 'drop')
POINTS = ('start', 'end')


class PlanError(ValueError):
    """输入不合规。命令行据此返回 ok=false 和退出码 2。"""


def need(ok, why):
    if not ok:
        raise PlanError(why)


def text(x):
    return isinstance(x, str) and bool(x.strip())


def num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x >= 0


def amounts(x):
    return isinstance(x, dict) and all(text(k) and num(v) for k, v in x.items())


def strings(x):
    return isinstance(x, list) and all(text(i) for i in x)


def load(path):
    with open(str(path), encoding='utf-8-sig') as f:
        return json.load(f)


def window_ok(w, nodes):
    return (isinstance(w, dict) and isinstance(w.get('from'), int) and isinstance(w.get('to'), int)
            and 0 <= w['from'] <= w['to'] < nodes)


def deadline_ok(d, nodes):
    return (isinstance(d, dict) and isinstance(d.get('sop'), int) and 0 <= d['sop'] < nodes
            and d.get('point', 'end') in POINTS and isinstance(d.get('turn', 0), int))


def edge_ids(e):
    """一条边涉及的全部任务号。"""
    out = list(e.get('of', []))
    for k in ('from', 'to'):
        if k in e:
            out.append(e[k])
    return out


def requirement_arcs(plan):
    """会造成等待的有向弧（前置 → 后续），用于查环和传播。互斥、并行不产生弧。"""
    arcs = []
    for e in plan.get('edges', []):
        if e['type'] in EDGE_PAIR:
            arcs.append((e['from'], e['to']))
        elif e['type'] in EDGE_GATE:
            arcs += [(x, e['to']) for x in e['of']]
    for t in plan['tasks']:
        if t.get('degrade_to'):
            arcs.append((t['id'], t['degrade_to']))
    return arcs


def order(plan):
    """任务的拓扑序。有环时报出环上的任务。"""
    ids = [t['id'] for t in plan['tasks']]
    after = {i: [] for i in ids}
    indeg = {i: 0 for i in ids}
    for a, b in requirement_arcs(plan):
        after[a].append(b)
        indeg[b] += 1
    out, queue = [], [i for i in ids if not indeg[i]]
    while queue:
        i = queue.pop(0)
        out.append(i)
        for j in after[i]:
            indeg[j] -= 1
            if not indeg[j]:
                queue.append(j)
    need(len(out) == len(ids), '任务依赖成环：' + '、'.join(sorted(i for i in ids if indeg[i])))
    return out


def validate(plan):
    """结构与引用校验。通过则原样返回。"""
    need(isinstance(plan, dict) and plan.get('version') == VERSION, '需要 ' + VERSION + ' 计划文件')
    for k in ('game', 'side'):
        need(text(plan.get(k)), '缺少 ' + k)
    need(isinstance(plan.get('turn'), int) and plan['turn'] >= 0, 'turn 须为非负整数')
    nodes = plan.get('sop_nodes', 34)
    need(isinstance(nodes, int) and nodes > 0, 'sop_nodes 须为正整数')
    for k in ('objectives', 'tasks'):
        need(isinstance(plan.get(k), list), '缺少列表 ' + k)
    for k in ('edges', 'accounts', 'reservations', 'claims', 'requests', 'carried', 'log'):
        need(isinstance(plan.setdefault(k, []), list), k + ' 须为列表')
    g = plan.setdefault('global', {})
    need(isinstance(g, dict) and amounts(g.get('reserve', {})) and strings(g.get('success', [])),
         'global 须为对象，reserve 为账户到数量的表，success 为文字列表')
    need(isinstance(plan.get('floors', {}), dict) and all(amounts(v) for v in plan.get('floors', {}).values()),
         'floors 须为 方向 → 账户 → 最低保留量')

    seen = set()

    def register(o, what):
        need(isinstance(o, dict) and text(o.get('id')) and o['id'] not in seen, what + ' 的 id 为空或重复')
        seen.add(o['id'])

    accounts = {}
    for a in plan['accounts']:
        register(a, '账户')
        need(text(a.get('kind')) and text(a.get('unit')) and num(a.get('stock')), '账户须有 kind、unit、stock')
        need(a.get('owner') is None or text(a.get('owner')), '账户 owner 须为方向号或 null（全局共享）')
        for k in ('consumed', 'in_transit'):
            need(num(a.get(k, 0)), '账户 ' + k + ' 须为非负数')
        for x in a.get('expected', []):
            need(isinstance(x, dict) and num(x.get('amount')) and isinstance(x.get('turn'), int)
                 and isinstance(x.get('sop', 0), int), '预计到达须有 amount、turn，可给 sop')
        accounts[a['id']] = a

    objectives = {}
    for o in plan['objectives']:
        register(o, '回合目标')
        need(text(o.get('title')) and o.get('class') in CLASSES, '回合目标须有 title，class 取 ' + ' / '.join(CLASSES))
        need(o.get('direction') is None or text(o.get('direction')), '回合目标 direction 须为方向号或 null（全局项）')
        need(window_ok(o.get('window'), nodes), '「' + o['id'] + '」缺少行动窗口 window.from/to，或越出时序表')
        need(deadline_ok(o.get('deadline'), nodes), '「' + o['id'] + '」缺少截止 deadline.sop/point')
        need(o['deadline']['sop'] >= o['window']['from'], '「' + o['id'] + '」截止早于行动窗口')
        need(strings(o.get('success')) and o['success'], '「' + o['id'] + '」缺少可验证的成功条件')
        need(amounts(o.get('budget', {})) and all(k in accounts for k in o.get('budget', {})),
             '「' + o['id'] + '」budget 引用了未知账户')
        need(isinstance(o.get('priority', 0), int), 'priority 须为整数')
        need(o.get('status', 'open') in OBJ_STATUS, '回合目标 status 取 ' + ' / '.join(OBJ_STATUS))
        c = o.get('carry', {})
        need(isinstance(c, dict) and c.get('policy', 'review') in CARRY and isinstance(c.get('max_turns', 1), int),
             'carry.policy 取 ' + ' / '.join(CARRY))
        objectives[o['id']] = o

    tasks = {}
    for t in plan['tasks']:
        register(t, '任务')
        need(text(t.get('title')) and t.get('objective') in objectives, '任务须有 title，objective 须指向已有回合目标')
        need(t.get('status', 'pending') in TASK_STATUS, '任务 status 取 ' + ' / '.join(TASK_STATUS))
        need(window_ok(t.get('window'), nodes), '「' + t['id'] + '」缺少行动窗口')
        o = objectives[t['objective']]
        need(t['window']['from'] >= o['window']['from'] and t['window']['to'] <= o['deadline']['sop'],
             '「' + t['id'] + '」的窗口越出回合目标「' + o['id'] + '」的窗口或截止')
        need(amounts(t.get('needs', {})) and all(k in accounts for k in t.get('needs', {})),
             '「' + t['id'] + '」needs 引用了未知账户')
        for k in ('assets', 'watch', 'success', 'stop_when'):
            need(strings(t.get(k, [])), '「' + t['id'] + '」的 ' + k + ' 须为文字列表')
        need(t.get('class', o['class']) in CLASSES, '任务 class 取值有误')
        h = t.get('hold_until')
        need(h is None or (isinstance(h, int) and t['window']['from'] <= h < nodes), '「' + t['id'] + '」hold_until 须为不早于窗口起点的节点')
        tasks[t['id']] = t
    for t in plan['tasks']:
        d = t.get('degrade_to')
        need(d is None or (d in tasks and d != t['id']), '「' + t['id'] + '」degrade_to 须指向另一项任务')

    for e in plan['edges']:
        kind = isinstance(e, dict) and e.get('type')
        need(kind in EDGE_PAIR + EDGE_GATE + EDGE_GROUP, '边的 type 取 ' + ' / '.join(EDGE_PAIR + EDGE_GATE + EDGE_GROUP))
        if kind in EDGE_PAIR:
            need(e.get('from') in tasks and e.get('to') in tasks and e['from'] != e['to'], kind + ' 边须有不同的 from、to')
        else:
            need(strings(e.get('of')) and len(set(e['of'])) == len(e['of']) and all(x in tasks for x in e['of'])
                 and len(e['of']) >= (1 if kind in EDGE_GATE else 2), kind + ' 边的 of 须为已有任务，且不重复')
            if kind in EDGE_GATE:
                need(e.get('to') in tasks and e['to'] not in e['of'], kind + ' 边须有 to，且不在 of 中')
    order(plan)

    holders = set(tasks) | set(objectives)
    for r in plan['reservations']:
        register(r, '预留')
        need(r.get('account') in accounts and r.get('holder') in holders, '预留须指向已有账户和使用方（任务或回合目标）')
        for k in ('granted', 'paid', 'released'):
            need(num(r.get(k, 0)), '预留 ' + k + ' 须为非负数')
        need(r.get('paid', 0) + r.get('released', 0) <= r['granted'] + 1e-9, '预留「' + r['id'] + '」已付加已释放超过批准额')
        need(strings(r.get('events', [])) and len(set(r.get('events', []))) == len(r.get('events', [])), '预留的付款事件不得重复')
    for c in plan['claims']:
        need(isinstance(c, dict) and text(c.get('asset')) and c.get('holder') in holders
             and (c.get('window') is None or window_ok(c['window'], nodes)), '资产占用须有 asset、holder，可给 window')
    return plan


def task_class(plan, t):
    o = next(o for o in plan['objectives'] if o['id'] == t['objective'])
    return t.get('class', o['class']), t.get('priority', o.get('priority', 0))


def table(plan):
    """全局回合计划与各方向分项。direction 为 null 的目标列在全局项里。"""
    validate(plan)
    by = {}
    for o in plan['objectives']:
        by.setdefault(o.get('direction'), []).append(o)

    def row(o):
        return dict(id=o['id'], title=o['title'], cls=o['class'], priority=o.get('priority', 0),
                    window=o['window'], deadline=o['deadline'], budget=o.get('budget', {}),
                    status=o.get('status', 'open'), strategy=o.get('strategy'),
                    carried_from=o.get('carried_from'),
                    tasks=[t['id'] for t in plan['tasks'] if t['objective'] == o['id']])

    rank = lambda o: (CLASSES.index(o['class']), -o.get('priority', 0), o['id'])
    total = {}
    for o in plan['objectives']:
        for k, v in o.get('budget', {}).items():
            total[k] = total.get(k, 0) + v
    return dict(turn=plan['turn'], game=plan['game'], side=plan['side'],
                global_plan=dict(title=plan['global'].get('title', ''), success=plan['global'].get('success', []),
                                 reserve=plan['global'].get('reserve', {}), budget_total=total,
                                 objectives=[row(o) for o in sorted(by.get(None, []), key=rank)]),
                directions={d: [row(o) for o in sorted(v, key=rank)] for d, v in sorted(by.items(), key=lambda x: str(x[0])) if d},
                classes={c: [o['id'] for o in sorted(plan['objectives'], key=rank) if o['class'] == c] for c in CLASSES})


def carry_over(plan, results, next_turn=None):
    """回合末处理未完成目标，生成下一回合计划骨架和结转记录。

    results: {目标号: {"status": "done"|"failed"|"unfinished", "reason": "...", "evidence": [...]}}。
    未列出的开放目标按 unfinished 处理。结转只搬运记录，不替上级决定是否继续：
    carry 且未超过 max_turns 的自动结转并要求重新给窗口；review 或已到上限的列入 review；drop 的关闭。
    未付的预留一律释放，下一回合重新申请，避免旧预留在新回合里被重复占用。
    """
    validate(plan)
    turn = plan['turn'] + 1 if next_turn is None else next_turn
    need(isinstance(turn, int) and turn > plan['turn'], '下一回合须晚于本回合')
    need(isinstance(results, dict) and all(k in {o['id'] for o in plan['objectives']} for k in results), 'results 含未知目标')
    nxt = dict(version=VERSION, game=plan['game'], side=plan['side'], turn=turn,
               sop_nodes=plan.get('sop_nodes', 34), floors=copy.deepcopy(plan.get('floors', {})),
               objectives=[], tasks=[], edges=[], accounts=copy.deepcopy(plan['accounts']), reservations=[],
               claims=[], requests=[], carried=[], log=[])
    if 'branch' in plan:
        nxt['branch'] = plan['branch']
    nxt['global'] = dict(title='', success=[], reserve=copy.deepcopy(plan['global'].get('reserve', {})))
    records, review, closed, released = [], [], [], []
    kept_tasks = set()
    for o in plan['objectives']:
        r = results.get(o['id'], {})
        status = r.get('status', 'unfinished' if o.get('status', 'open') == 'open' else o['status'])
        need(status in ('done', 'failed', 'unfinished', 'dropped', 'carried'), '结果 status 取 done / failed / unfinished')
        times = (o.get('carried_from') or {}).get('times', 0)
        lineage = o.get('lineage', o['id'])
        rec = dict(lineage=lineage, from_turn=plan['turn'], from_id=o['id'], result=status,
                   reason=r.get('reason', ''), evidence=r.get('evidence', []), times=times)
        if status in ('done', 'dropped', 'carried'):
            rec['action'] = 'closed'
            closed.append(rec)
            continue
        policy, limit = o.get('carry', {}).get('policy', 'review'), o.get('carry', {}).get('max_turns', 1)
        if policy == 'drop':
            rec['action'] = 'dropped'
            closed.append(rec)
        elif policy == 'review' or times >= limit or status == 'failed':
            rec['action'] = 'review'
            rec['why'] = ('目标要求结转前复评' if policy == 'review' else
                          '本回合已判失败，是否继续由上级决定' if status == 'failed' else
                          '已结转 %d 次，达到上限 %d' % (times, limit))
            review.append(rec)
        else:
            rec.update(action='carried', to_turn=turn, to_id=o['id'], times=times + 1)
            new = copy.deepcopy(o)
            new.update(status='open', lineage=lineage, window=None, deadline=None,
                       carried_from=dict(turn=plan['turn'], id=o['id'], times=times + 1, reason=r.get('reason', '')))
            nxt['objectives'].append(new)
            for t in plan['tasks']:
                if t['objective'] == o['id'] and t.get('status', 'pending') not in ('done', 'abandoned'):
                    nt = copy.deepcopy(t)
                    nt.update(status='pending', window=None, carried=True)
                    nt.pop('hold_until', None)
                    nxt['tasks'].append(nt)
                    kept_tasks.add(t['id'])
        records.append(rec)
    for e in plan['edges']:
        ids = [i for i in edge_ids(e) if i in kept_tasks]
        if len(ids) == len(edge_ids(e)):
            nxt['edges'].append(copy.deepcopy(e))
    for t in nxt['tasks']:
        if t.get('degrade_to') not in kept_tasks:
            t.pop('degrade_to', None)
    for r in plan['reservations']:
        left = r['granted'] - r.get('paid', 0) - r.get('released', 0)
        if left > 0:
            released.append(dict(id=r['id'], account=r['account'], holder=r['holder'], amount=left))
    nxt['carried'] = records
    todo = ['「%s」须重新给出 window 和 deadline' % o['id'] for o in nxt['objectives']]
    todo += ['任务「%s」须重新给出 window' % t['id'] for t in nxt['tasks']]
    return dict(next=nxt, carried=[r for r in records if r['action'] == 'carried'], review=review, closed=closed,
                released=released, todo=todo)


def to_records(plan, scope=None, visibility=None, source='planning'):
    """导出记忆记录（M2 turn、M1 task），供记忆库补丁使用。新增字段均为 record.schema.json 的可选字段。"""
    validate(plan)
    scope = scope or plan['game'] + '/' + plan.get('branch', 'main')
    visibility = visibility or plan['side']
    common = lambda i, kind, level, title, links, data: dict(
        id=i, rev=1, level=level, kind=kind, scope=scope, visibility=visibility, since=plan['turn'], until=None,
        source=source, title=title, links=sorted(set(links)), data=data)
    out = []
    for o in plan['objectives']:
        res = [r['id'] for r in plan['reservations'] if r['holder'] == o['id'] or
               any(t['id'] == r['holder'] and t['objective'] == o['id'] for t in plan['tasks'])]
        t_budget = sum(v for k, v in o.get('budget', {}).items()
                       if next(a for a in plan['accounts'] if a['id'] == k)['unit'] == 'T')
        data = dict(strategy_ids=[o['strategy']] if o.get('strategy') else [], turn=plan['turn'],
                    deadline=dict(sop=o['deadline']['sop'], point=o['deadline'].get('point', 'end')),
                    success=o['success'], budget_T=int(t_budget), reservation_ids=res,
                    baseline=str(plan.get('baseline', 'unbound')),
                    plan_scope='direction' if o.get('direction') else 'global', window=o['window'],
                    budget=o.get('budget', {}), priority=o.get('priority', 0),
                    carry_policy=o.get('carry', {}).get('policy', 'review'))
        data['class'] = o['class']
        if o.get('direction'):
            data['direction'] = o['direction']
        if o.get('carried_from'):
            data['carried_from'] = o['carried_from']
        out.append(common(o['id'], 'turn', 'M2', o['title'], data['strategy_ids'] + ([o['direction']] if o.get('direction') else []), data))
    for t in plan['tasks']:
        o = next(o for o in plan['objectives'] if o['id'] == t['objective'])
        rel = [e for e in plan['edges'] if t['id'] in edge_ids(e)]
        pre = sorted({a for a, b in requirement_arcs(plan) if b == t['id']})
        data = dict(owner=o.get('direction') or 'global', supports=[o['id']], status=t.get('status', 'pending'),
                    depends_on=pre, success=t.get('success', []), stop_when=t.get('stop_when', []),
                    branch=t.get('branch', '未展开'), next_if_failed=t.get('next_if_failed') or t.get('degrade_to') or '交上级重估',
                    window=t['window'], needs=t.get('needs', {}), assets=t.get('assets', []),
                    watch=t.get('watch', []), relations=rel)
        data['class'] = task_class(plan, t)[0]
        for k in ('hold_until', 'degrade_to'):
            if t.get(k) is not None:
                data[k] = t[k]
        out.append(common(t['id'], 'task', 'M1', t['title'], [o['id']] + pre, data))
    return out
