"""资源账、预留与释放、回合目标之间的资源冲突检测。

账户口径（与 memory-design/example/state/reservations.csv 一致）：
  stock      现有库存，付款时扣减
  reserved   已预留未付 = Σ(granted - paid - released)
  free       空闲 = stock - reserved
  consumed   已消耗累计
  in_transit 在途，未到不可用
  expected   预计到达 [{amount, turn, sop}]，只在到达节点之后才计入可用
所有操作返回新计划，不改入参。同一付款事件只记一次。
"""
import copy

from .plan import validate, need, num, text, window_ok, task_class, CLASSES, PlanError
from .deps import evaluate, linked

EPS = 1e-9
LIVE = ('ready', 'active', 'blocked', 'waiting_window')


def outstanding(r):
    return r['granted'] - r.get('paid', 0) - r.get('released', 0)


def summary(plan):
    """每个账户的库存、已预留、空闲、已消耗、在途、预计到达，以及各使用方的预留明细。"""
    validate(plan)
    out = {}
    for a in plan['accounts']:
        rs = [r for r in plan['reservations'] if r['account'] == a['id']]
        held = sum(outstanding(r) for r in rs)
        out[a['id']] = dict(kind=a['kind'], unit=a['unit'], owner=a.get('owner'), stock=a['stock'], reserved=held,
                            free=a['stock'] - held, consumed=a.get('consumed', 0), in_transit=a.get('in_transit', 0),
                            expected=a.get('expected', []),
                            holders=[dict(id=r['id'], holder=r['holder'], granted=r['granted'], paid=r.get('paid', 0),
                                          released=r.get('released', 0), outstanding=outstanding(r),
                                          source=r.get('source'), release_when=r.get('release_when')) for r in rs])
    return out


def _work(plan):
    return copy.deepcopy(validate(plan))


def _log(plan, op, **kw):
    plan['log'].append(dict(seq=len(plan['log']) + 1, op=op, **kw))
    return plan


def _account(plan, i):
    a = next((a for a in plan['accounts'] if a['id'] == i), None)
    need(a, '找不到账户 ' + str(i))
    return a


def _reservation(plan, i):
    r = next((r for r in plan['reservations'] if r['id'] == i), None)
    need(r, '找不到预留 ' + str(i))
    return r


def reserve(plan, rid, account, holder, amount, window=None, release_when=None, source=None):
    """从空闲库存预留。空闲不足即拒绝，不透支、不动别人的预留。"""
    p = _work(plan)
    need(text(rid) and all(r['id'] != rid for r in p['reservations']), '预留号为空或已存在')
    need(num(amount) and amount > 0, '预留数量须为正数')
    free = summary(p)[_account(p, account)['id']]['free']
    need(amount <= free + EPS, '空闲不足：%s 空闲 %g，申请 %g' % (account, free, amount))
    row = dict(id=rid, account=account, holder=holder, granted=amount, paid=0, released=0, events=[])
    if window is not None:
        need(window_ok(window, p.get('sop_nodes', 34)), 'window 无效')
        row['window'] = window
    if release_when:
        row['release_when'] = release_when
    if source:
        row['source'] = source
    p['reservations'].append(row)
    return validate(_log(p, 'reserve', id=rid, account=account, holder=holder, amount=amount))


def pay(plan, rid, amount, event):
    """登记一笔已发布的付款。同一事件重复报入不再扣款。"""
    p = _work(plan)
    r = _reservation(p, rid)
    need(text(event), '付款须给出已发布的事件号')
    if event in r.get('events', []):
        return dict(plan=plan, duplicate=True)
    need(all(event not in x.get('events', []) for x in p['reservations']), '事件 %s 已记在另一笔预留上' % event)
    need(num(amount) and amount > 0 and amount <= outstanding(r) + EPS,
         '超出预留余额：%s 余 %g，付款 %g' % (rid, outstanding(r), amount))
    a = _account(p, r['account'])
    need(amount <= a['stock'] + EPS, '库存不足')
    r['paid'] = r.get('paid', 0) + amount
    r.setdefault('events', []).append(event)
    a['stock'] -= amount
    a['consumed'] = a.get('consumed', 0) + amount
    return dict(plan=validate(_log(p, 'pay', id=rid, amount=amount, event=event)), duplicate=False)


def release(plan, rid, amount=None, reason=''):
    """释放未用预留。不给数量则释放全部余额。已付部分不能释放。"""
    p = _work(plan)
    r = _reservation(p, rid)
    left = outstanding(r)
    amount = left if amount is None else amount
    need(num(amount) and amount > 0 and amount <= left + EPS, '可释放余额为 %g' % left)
    need(text(reason), '释放须写明原因（任务完成、终止、调拨或回合末结转）')
    r['released'] = r.get('released', 0) + amount
    return validate(_log(p, 'release', id=rid, amount=amount, reason=reason))


def transfer(plan, from_rid, to_rid, holder, amount, ruling):
    """经裁决把一笔预留余额从出借方转给接收方。出借方减少和接收方增加在同一次操作里完成。"""
    p = _work(plan)
    r = _reservation(p, from_rid)
    need(text(ruling), '调拨须引用裁决号')
    need(text(to_rid) and all(x['id'] != to_rid for x in p['reservations']), '接收方预留号为空或已存在')
    need(num(amount) and amount > 0 and amount <= outstanding(r) + EPS,
         '出借方余额不足：%s 余 %g，调拨 %g' % (from_rid, outstanding(r), amount))
    r['released'] = r.get('released', 0) + amount
    p['reservations'].append(dict(id=to_rid, account=r['account'], holder=holder, granted=amount, paid=0, released=0,
                                  events=[], source=dict(reservation=from_rid, ruling=ruling)))
    return validate(_log(p, 'transfer', source=from_rid, to=to_rid, holder=holder, amount=amount, ruling=ruling))


def arrive(plan, account, amount, event):
    """预计到达或在途的数量到账。按事件号去重。"""
    p = _work(plan)
    a = _account(p, account)
    need(text(event) and num(amount) and amount > 0, '到账须有事件号和正数量')
    if any(x['op'] == 'arrive' and x['event'] == event for x in p['log']):
        return dict(plan=plan, duplicate=True)
    a['stock'] += amount
    left = amount
    for x in sorted(a.get('expected', []), key=lambda x: (x['turn'], x.get('sop', 0))):
        take = min(left, x['amount'])
        x['amount'] -= take
        left -= take
    a['expected'] = [x for x in a.get('expected', []) if x['amount'] > EPS]
    a['in_transit'] = max(0, a.get('in_transit', 0) - left)
    return dict(plan=validate(_log(p, 'arrive', account=account, amount=amount, event=event)), duplicate=False)


def claim(plan, asset, holder, window=None):
    """占用一件独占资产。与同一资产上窗口重叠的其他占用冲突时拒绝。"""
    p = _work(plan)
    for c in _claims(p):
        if c['asset'] == asset and c['holder'] != holder and _overlap(c.get('window'), window):
            raise PlanError('资产 %s 已被 %s 占用' % (asset, c['holder']))
    p['claims'].append(dict(asset=asset, holder=holder, window=window))
    return validate(_log(p, 'claim', asset=asset, holder=holder))


def unclaim(plan, asset, holder, reason=''):
    p = _work(plan)
    keep = [c for c in p['claims'] if not (c['asset'] == asset and c['holder'] == holder)]
    need(len(keep) < len(p['claims']), '%s 没有占用 %s' % (holder, asset))
    need(text(reason), '释放须写明原因')
    p['claims'] = keep
    return validate(_log(p, 'unclaim', asset=asset, holder=holder, reason=reason))


def _overlap(a, b):
    return a is None or b is None or (a['from'] <= b['to'] and b['from'] <= a['to'])


def _claims(plan):
    """任务的 assets 字段和显式占用合在一起看。"""
    out = [dict(asset=x, holder=t['id'], window=t['window']) for t in plan['tasks'] for x in t.get('assets', [])]
    return out + [c for c in plan['claims'] if not any(o['asset'] == c['asset'] and o['holder'] == c['holder'] for o in out)]


def demand(plan, clock=None, states=LIVE):
    """每项仍在办理的任务对各账户还缺多少未预留的需求。待命的替代方案另用 states=('standby',) 查。"""
    now = evaluate(plan, clock)['tasks']
    rows = []
    for t in plan['tasks']:
        if now[t['id']]['state'] not in states:
            continue
        cls, pri = task_class(plan, t)
        for acc, want in t.get('needs', {}).items():
            got = sum(r['granted'] - r.get('released', 0) for r in plan['reservations']
                      if r['holder'] == t['id'] and r['account'] == acc)
            rows.append(dict(task=t['id'], objective=t['objective'], account=acc, need=want, covered=min(want, got),
                             short=max(0, want - got), cls=cls, priority=pri, window=t['window']))
    return rows


def _direction(plan, task_id):
    t = next(t for t in plan['tasks'] if t['id'] == task_id)
    return next(o for o in plan['objectives'] if o['id'] == t['objective']).get('direction')


def _settle(plan, rows, available):
    """按 class 和 priority 排序看能不能唯一决定让谁先。让出方不得是 must。"""
    rank = lambda r: (CLASSES.index(r['cls']), -r['priority'])
    rows = sorted(rows, key=lambda r: rank(r) + (r['task'],))
    kept, left = [], available
    for n, r in enumerate(rows):
        if r['short'] <= left + EPS:
            kept.append(r)
            left -= r['short']
            continue
        losers = rows[n:]
        tie = bool(kept) and rank(kept[-1]) == rank(r)
        if not kept or tie or any(x['cls'] == 'must' for x in losers) or any(rank(a) == rank(b) for a in losers for b in rows[:n]):
            return None
        return dict(rule='class、priority', keep=[x['task'] for x in kept], give_way=[x['task'] for x in losers])
    return None


def conflicts(plan, clock=None):
    """资源冲突检测。返回冲突清单；每项给出竞争者、缺口，以及能否按既有优先规则自动裁定。

    auto 不为空表示优先规则足以唯一决定；否则 decider 指出应由哪一层裁决。检测器不执行任何调整。
    """
    validate(plan)
    group = linked(plan)
    rows = demand(plan, clock)
    info = summary(plan)
    out = []
    turn = plan['turn']

    def reduce(rs):
        """互斥组和替代链里只计需求最大的一项。"""
        best = {}
        for r in rs:
            k = group[r['task']]
            if k not in best or r['short'] > best[k]['short']:
                best[k] = r
        return list(best.values())

    def decider(tasks, base='L2'):
        dirs = {_direction(plan, i) for i in tasks}
        return base if len(dirs) <= 1 else 'ORG'

    for acc, a in info.items():
        if a['reserved'] > a['stock'] + EPS:
            out.append(dict(type='overdrawn', account=acc, shortfall=a['reserved'] - a['stock'],
                            contenders=[h['holder'] for h in a['holders'] if h['outstanding'] > 0], auto=None,
                            decider=decider([h['holder'] for h in a['holders'] if any(t['id'] == h['holder'] for t in plan['tasks'])]),
                            why='已预留 %g 超过库存 %g' % (a['reserved'], a['stock'])))
            continue
        mine = [r for r in rows if r['account'] == acc and r['short'] > EPS]
        arrivals = sorted([x for x in a['expected'] if x['turn'] <= turn], key=lambda x: (x['turn'], x.get('sop', 0)))
        marks = sorted({x.get('sop', 0) for x in arrivals if x['turn'] == turn}) + [None]
        for mark in marks:
            supply = a['free'] + sum(x['amount'] for x in arrivals
                                     if x['turn'] < turn or mark is None or x.get('sop', 0) < mark)
            due = reduce([r for r in mine if mark is None or r['window']['to'] < mark])
            want = sum(r['short'] for r in due)
            if want > supply + EPS:
                auto = _settle(plan, due, supply)
                when = '本回合内' if mark is None else '节点 %d 的到达之前' % mark
                out.append(dict(type='shortfall', account=acc, available=supply, wanted=want, shortfall=want - supply,
                                before_sop=mark, contenders=[dict(task=r['task'], short=r['short'], cls=r['cls'],
                                                                  priority=r['priority']) for r in due],
                                auto=auto, decider=None if auto else decider([r['task'] for r in due]),
                                why='%s：%s 可用 %g，未预留需求 %g' % (when, acc, supply, want)))
                break
        reserve = plan['global'].get('reserve', {}).get(acc)
        want = sum(r['short'] for r in reduce(mine))
        if reserve is not None and a['free'] - want < reserve - EPS and a['free'] - want >= -EPS:
            out.append(dict(type='reserve_breach', account=acc, reserve=reserve, left=a['free'] - want, auto=None,
                            contenders=[r['task'] for r in reduce(mine)], decider=decider([r['task'] for r in mine]),
                            why='满足全部需求后 %s 只剩 %g，低于全局保留 %g' % (acc, a['free'] - want, reserve)))
        owner = a['owner']
        floor = plan.get('floors', {}).get(owner, {}).get(acc) if owner else None
        if floor is not None and -EPS <= a['stock'] - a['reserved'] - want < floor - EPS:
            out.append(dict(type='floor_breach', account=acc, direction=owner, floor=floor,
                            left=a['stock'] - a['reserved'] - want, auto=None, decider='L3',
                            contenders=[r['task'] for r in reduce(mine)],
                            why='方向 %s 的 %s 将低于 L3 规定的最低保留量 %g' % (owner, acc, floor)))

    # 回合目标的额度
    all_rows = {}
    for r in rows:
        all_rows.setdefault((r['objective'], r['account']), []).append(dict(r, short=r['need']))
    for o in plan['objectives']:
        for acc, cap in o.get('budget', {}).items():
            used = sum(r['short'] for r in reduce(all_rows.get((o['id'], acc), [])))
            paid = sum(r.get('paid', 0) for r in plan['reservations'] if r['account'] == acc and
                       any(t['id'] == r['holder'] and t['objective'] == o['id'] and
                           t.get('status') in ('done', 'failed', 'abandoned') for t in plan['tasks']))
            if used + paid > cap + EPS:
                out.append(dict(type='over_budget', objective=o['id'], account=acc, budget=cap, wanted=used + paid,
                                shortfall=used + paid - cap, auto=None, decider='L2',
                                contenders=[r['task'] for r in all_rows.get((o['id'], acc), [])],
                                why='回合目标 %s 的任务需求 %g 超过额度 %g' % (o['id'], used + paid, cap)))

    # 独占资产
    states = evaluate(plan, clock)['tasks']
    cs = [c for c in _claims(plan) if c['holder'] not in states or states[c['holder']]['state'] in LIVE]
    for n, a in enumerate(cs):
        for b in cs[n + 1:]:
            if a['asset'] != b['asset'] or a['holder'] == b['holder'] or not _overlap(a.get('window'), b.get('window')):
                continue
            if group.get(a['holder'], a['holder']) == group.get(b['holder'], b['holder']):
                continue
            pair = [x for x in (a['holder'], b['holder']) if x in states]
            cand = [dict(task=i, short=1, cls=task_class(plan, next(t for t in plan['tasks'] if t['id'] == i))[0],
                         priority=task_class(plan, next(t for t in plan['tasks'] if t['id'] == i))[1]) for i in pair]
            auto = _settle(plan, cand, 1) if len(cand) == 2 else None
            out.append(dict(type='asset', asset=a['asset'], contenders=[a['holder'], b['holder']], auto=auto,
                            decider=None if auto else decider(pair),
                            why='%s 与 %s 在重叠的窗口里都要用 %s' % (a['holder'], b['holder'], a['asset'])))
    # 待命的替代方案：现在不占资源，但启用时钱够不够要提前知道。原任务失败后它的未付预留会释放，一并算入
    warnings = []
    for r in demand(plan, clock, ('standby',)):
        srcs = [e['from'] for e in plan['edges'] if e['type'] == 'alt' and e['to'] == r['task']]
        srcs += [t['id'] for t in plan['tasks'] if t.get('degrade_to') == r['task']]
        back = sum(outstanding(x) for x in plan['reservations'] if x['holder'] in srcs and x['account'] == r['account'])
        lack = r['short'] - back - info[r['account']]['free']
        if lack > EPS:
            warnings.append(dict(type='contingency_unfunded', task=r['task'], account=r['account'], shortfall=lack,
                                 why='替代方案 %s 启用时 %s 将缺 %g，需提前安排来源或届时上报' % (r['task'], r['account'], lack)))
    return dict(ok=not out, conflicts=out, warnings=warnings)
