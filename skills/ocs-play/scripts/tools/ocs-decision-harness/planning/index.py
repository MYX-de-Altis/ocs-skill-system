"""依赖反向索引、影响范围判定、行动的下游影响。

索引的键：
  fact:名称  asset:编号  account:账户  task:任务  objective:回合目标  direction:方向  goal:L4 目标
up[键] 是它直接支撑的上一级对象，down 是反向。事实、资产、账户指向用到它们的任务，
任务指向回合目标和等它的后续任务，回合目标指向方向（L3），方向指向 L4。
方向与 L4 的关联来自 links（可直接给方向台方案文件），计划本身不保存这层关系。
"""
import copy

from .plan import validate, need, requirement_arcs, text, num
from .deps import evaluate, DEAD, SATISFIED
from .resources import conflicts, outstanding

OPEN = ('ready', 'active', 'blocked', 'waiting_window', 'standby', 'holding')


def links_of(src):
    """接受 {"directions":{方向:{"goals":[...]}}}，也接受方向台方案（ocs-directions/2）。"""
    if not src:
        return {}
    d = src.get('directions', {})
    if isinstance(d, list):
        return {x['id']: dict(goals=list(x.get('goals', []))) for x in d}
    return {k: dict(goals=list(v.get('goals', []))) for k, v in d.items()}


def build(plan, links=None):
    validate(plan)
    dirs = links_of(links)
    up = {}

    def add(a, b):
        row = up.setdefault(a, [])
        if b not in row:
            row.append(b)
        up.setdefault(b, [])

    for t in plan['tasks']:
        k = 'task:' + t['id']
        add(k, 'objective:' + t['objective'])
        for f in t.get('watch', []):
            add('fact:' + f, k)
        for a in t.get('assets', []):
            add('asset:' + a, k)
        for a in t.get('needs', {}):
            add('account:' + a, k)
    for a, b in requirement_arcs(plan):
        add('task:' + a, 'task:' + b)
    holders = {t['id']: 'task:' + t['id'] for t in plan['tasks']}
    holders.update({o['id']: 'objective:' + o['id'] for o in plan['objectives']})
    for r in plan['reservations']:
        add('account:' + r['account'], holders[r['holder']])
    for c in plan['claims']:
        add('asset:' + c['asset'], holders[c['holder']])
    for o in plan['objectives']:
        k = 'objective:' + o['id']
        up.setdefault(k, [])
        for f in o.get('watch', []):
            add('fact:' + f, k)
        for a in o.get('budget', {}):
            add('account:' + a, k)
        if o.get('direction'):
            add(k, 'direction:' + o['direction'])
    for d, v in dirs.items():
        for g in v['goals']:
            add('direction:' + d, 'goal:' + g)
    down = {k: [] for k in up}
    for a, bs in up.items():
        for b in bs:
            down[b].append(a)
    return dict(version='ocs-index/1', turn=plan['turn'], up=up, down=down)


def reach(index, keys, way='up'):
    """从给定键出发能到达的全部对象，按到达顺序。未知键报错，避免把查不到当成没影响。"""
    out, queue = [], list(keys)
    for k in keys:
        need(k in index[way], '索引里没有 ' + str(k))
    while queue:
        k = queue.pop(0)
        for n in index[way].get(k, []):
            if n not in out and n not in keys:
                out.append(n)
                queue.append(n)
    return out


def _apply(plan, statuses, lost_assets=()):
    p = copy.deepcopy(plan)
    hit = {}
    for t in p['tasks']:
        if t['id'] in statuses:
            t['status'] = statuses[t['id']]
        elif t.get('status', 'pending') in ('pending', 'active') and set(t.get('assets', [])) & set(lost_assets):
            t['status'] = 'failed'
            hit[t['id']] = sorted(set(t['assets']) & set(lost_assets))
    return p, hit


def _diff(before, after):
    rows = []
    for i, a in after['tasks'].items():
        b = before['tasks'][i]
        if a['state'] != b['state']:
            rows.append(dict(task=i, was=b['state'], now=a['state'], because=a['because']))
    objs = []
    for i, a in after['objectives'].items():
        b = before['objectives'][i]
        if a['status'] != b['status']:
            objs.append(dict(objective=i, was=b['status'], now=a['status'], cls=a['cls']))
    return rows, objs


def impact(plan, changes, links=None, clock=None):
    """一批变化影响哪些目标，以及最小需要复评的范围。

    changes: {"facts":{名称:{"old":..,"new":..}}, "tasks":{任务:新状态}, "lost_assets":[...],
              "accounts":[账户], "versions":[...]}
    只有版本号变化、事实值没变、或只涉及已结束任务的变化，一律列入 ignored，不触发复评。
    返回里 invalidate 用调度器的计划键（L2:回合、L3:方向），items 是需要重开的 L1 事项号，
    covered 是已有预案接手、不需要模型的部分。
    """
    validate(plan)
    need(isinstance(changes, dict) and changes, '需要 changes')
    known = {'facts', 'tasks', 'lost_assets', 'accounts', 'versions', 'events'}
    need(set(changes) <= known, 'changes 只接受 ' + '、'.join(sorted(known)))
    index = build(plan, links)
    tasks = {t['id']: t for t in plan['tasks']}
    objs = {o['id']: o for o in plan['objectives']}
    before = evaluate(plan, clock)
    ignored, touched = [], {}

    def touch(i, why):
        if before['tasks'][i]['state'] in OPEN:
            touched.setdefault(i, []).append(why)
        else:
            ignored.append(dict(key='task:' + i, why='任务已结束（%s），%s 不再影响它' % (before['tasks'][i]['state'], why)))

    for v in changes.get('versions', []):
        ignored.append(dict(key=str(v), why='只有版本号变化，没有给出改变了哪个事实或承诺'))
    for name, ch in changes.get('facts', {}).items():
        need(isinstance(ch, dict) and 'new' in ch, '事实变化须给 old 和 new')
        if ch.get('old') == ch['new']:
            ignored.append(dict(key='fact:' + name, why='值没有变化'))
            continue
        users = index['up'].get('fact:' + name)
        if not users:
            ignored.append(dict(key='fact:' + name, why='没有任务或目标登记关注这个事实'))
            continue
        for k in users:
            kind, i = k.split(':', 1)
            for tid in ([i] if kind == 'task' else [t['id'] for t in plan['tasks'] if t['objective'] == i]):
                touch(tid, '事实 %s 由 %r 变为 %r' % (name, ch.get('old'), ch['new']))
    for a in changes.get('accounts', []):
        need('account:' + a in index['up'], '索引里没有账户 ' + str(a))
        for k in index['up']['account:' + a]:
            if k.startswith('task:'):
                touch(k[5:], '账户 %s 有变化' % a)
    for a in changes.get('lost_assets', []):
        if 'asset:' + a not in index['up']:
            ignored.append(dict(key='asset:' + a, why='没有任务使用这件资产'))
    statuses = changes.get('tasks', {})
    need(all(i in tasks for i in statuses), 'changes.tasks 含未知任务')
    after_plan, hit = _apply(plan, statuses, changes.get('lost_assets', []))
    validate(after_plan)
    after = evaluate(after_plan, clock)
    moved, moved_objs = _diff(before, after)
    for i, assets in hit.items():
        touched.setdefault(i, []).append('失去资产 ' + '、'.join(assets))

    affected, items, invalidate, covered, notify = [], [], [], [], []
    for row in moved:
        i = row['task']
        if row['now'] == 'ready' and row['was'] == 'standby':
            covered.append(dict(task=i, why='预案接手：' + '；'.join(tasks[i].get('success', []) or [tasks[i]['title']])))
    for row in moved_objs:
        o = objs[row['objective']]
        key = 'objective:' + o['id']
        if row['now'] == 'failed':
            if o.get('milestone') and o.get('direction') and o['class'] == 'must':
                level, target = 'L3', 'L3:' + o['direction']
                why = '必须完成的回合目标已无法达成，且它对应 L3 里程碑 %s' % o['milestone']
            else:
                level, target = 'L2', 'L2:%d' % plan['turn']
                why = '回合目标已无法按现有任务达成（%s），由 L2 决定替换、延期或放弃' % o['class']
            affected.append(dict(key=key, level=level, action='reassess', why=why))
            if target not in invalidate:
                invalidate.append(target)
        elif row['now'] == 'degraded':
            notify.append(dict(key=key, level='L2', why='按预案降级达成，随下次 L2 调用读取，不单独唤醒'))
        elif row['now'] in ('achieved', 'holding'):
            notify.append(dict(key=key, level='L2', why='回合目标已达成' + ('，仍须保持到指定节点' if row['now'] == 'holding' else '')))
    failed_objs = {r['objective'] for r in moved_objs if r['now'] == 'failed'}
    for i, why in touched.items():
        t = tasks[i]
        if t['objective'] in failed_objs:
            continue
        now = after['tasks'][i]['state']
        if now in DEAD:
            saved = any(c['task'] in [j for _, j in _alts(plan, i)] for c in covered)
            if not saved:
                affected.append(dict(key='task:' + i, level='L1', action='reassess', why='；'.join(why) + '。任务失效但回合目标仍可达成'))
                items.append(i)
        elif i not in statuses:
            affected.append(dict(key='task:' + i, level='L1', action='recheck',
                                 why='；'.join(why) + '。先由工具复核前提，前提不成立再交 L1'))
            items.append(i)
    for row in moved:
        i = row['task']
        if row['now'] in ('impossible',) and tasks[i]['objective'] not in failed_objs and i not in items:
            affected.append(dict(key='task:' + i, level='L1', action='reassess', why='；'.join(row['because'])))
            items.append(i)

    scope = 'none'
    if affected:
        levels = [a['level'] for a in affected]
        scope = 'L3' if 'L3' in levels else 'L2' if 'L2' in levels else 'L1'
    all_dirs = sorted({o['direction'] for o in plan['objectives'] if o.get('direction')})
    hit_dirs = {k.split(':', 1)[1] for k in invalidate if k.startswith('L3:')}
    return dict(scope=scope, affected=affected, invalidate=invalidate, items=sorted(set(items)), covered=covered,
                notify=notify, ignored=ignored, changed_states=moved,
                keep=['L4', 'ORG'] + ['L3:' + d for d in all_dirs if d not in hit_dirs] +
                     ([] if 'L2:%d' % plan['turn'] in invalidate or hit_dirs else ['L2:%d' % plan['turn']]),
                upstream=reach(index, ['task:' + i for i in sorted(set(items))]) if items else [])


def _alts(plan, i):
    out = [('alt', e['to']) for e in plan['edges'] if e['type'] == 'alt' and e['from'] == i]
    t = next(t for t in plan['tasks'] if t['id'] == i)
    if t.get('degrade_to'):
        out.append(('degrade', t['degrade_to']))
    return out


def downstream(plan, action, clock=None):
    """一步行动的各个结果分支对后续任务的影响。

    action: {"task":任务, "costs":{账户:数量}, "outcomes":[{"name":..., "status":"done"|"failed"|"active",
             "extra_costs":{账户:数量}, "lost_assets":[...], "p":{"value":0.72,"source":"tool:probability ..."}}]}
    概率只接受带工具来源的数值，本函数不估概率。全部分支都带概率且合计为 1 时，另给按分支加权的目标失败概率。
    """
    validate(plan)
    tasks = {t['id']: t for t in plan['tasks']}
    need(isinstance(action, dict) and action.get('task') in tasks, 'action.task 须为计划里的任务')
    outs = action.get('outcomes')
    need(isinstance(outs, list) and outs and all(isinstance(o, dict) and text(o.get('name')) for o in outs)
         and len({o['name'] for o in outs}) == len(outs), 'outcomes 须为带 name 的非空列表，名称不重复')
    tid = action['task']
    before = evaluate(plan, clock)
    base_conf = {_ckey(c) for c in conflicts(plan, clock)['conflicts']}
    rows, probs = [], []
    for o in outs:
        need(o.get('status') in ('done', 'failed', 'active'), '分支 status 取 done / failed / active')
        p = o.get('p')
        if p is not None:
            need(isinstance(p, dict) and num(p.get('value')) and p['value'] <= 1 and text(p.get('source'))
                 and p['source'].startswith('tool:'), '概率须为 {"value":0..1,"source":"tool:…"}，不接受没有工具来源的数值')
            probs.append(p['value'])
        sim, hit = _apply(plan, {tid: o['status']}, o.get('lost_assets', []))
        unreserved = {}
        cost = dict(action.get('costs', {}))
        for k, v in o.get('extra_costs', {}).items():
            cost[k] = cost.get(k, 0) + v
        for acc, amount in cost.items():
            a = next((a for a in sim['accounts'] if a['id'] == acc), None)
            need(a and num(amount), '费用引用了未知账户 ' + str(acc))
            left = amount
            for r in sim['reservations']:
                if r['holder'] == tid and r['account'] == acc and left > 0:
                    take = min(left, outstanding(r))
                    r['paid'] = r.get('paid', 0) + take
                    left -= take
            if left > 1e-9:
                unreserved[acc] = left
            a['stock'] = max(0, a['stock'] - amount)
            a['consumed'] = a.get('consumed', 0) + amount
        if o['status'] != 'active':                      # 任务结束，未用预留回到空闲
            for r in sim['reservations']:
                if r['holder'] == tid:
                    r['released'] = r.get('released', 0) + outstanding(r)
        after = evaluate(sim, clock)
        moved, moved_objs = _diff(before, after)
        new_conf = [c for c in conflicts(sim, clock)['conflicts'] if _ckey(c) not in base_conf]
        rows.append(dict(name=o['name'], p=p, costs=cost, unreserved_costs=unreserved,
                         tasks=[m for m in moved if m['task'] != tid],
                         unlocked=[m['task'] for m in moved if m['now'] == 'ready' and m['task'] != tid],
                         lost=sorted({m['task'] for m in moved if m['now'] in DEAD and m['task'] != tid} | set(hit)),
                         objectives=moved_objs, new_conflicts=new_conf, ready_after=after['ready']))
    out = dict(task=tid, outcomes=rows)
    if len(probs) == len(outs) and abs(sum(probs) - 1) <= 1e-6:
        risk = {}
        for r in rows:
            for o in r['objectives']:
                if o['now'] == 'failed':
                    risk[o['objective']] = risk.get(o['objective'], 0) + r['p']['value']
        out['p_objective_failed'] = risk
        out['p_new_conflict'] = sum(r['p']['value'] for r in rows if r['new_conflicts'])
    else:
        out['note'] = '分支没有全部带工具给出的概率，或合计不为 1，未计算加权结果'
    return out


def _ckey(c):
    return (c['type'], c.get('account') or c.get('asset') or c.get('objective'))
