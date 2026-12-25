"""决策权限矩阵与自动执行边界。

三件事分开算：
  授权范围  这一层在不请示的情况下可以改什么（矩阵的 may_change）
  影响范围  这件事波及哪些承诺（threatens）
  裁决权限  要改动的承诺归哪一层（decider）。取“能解决问题且需要改动的承诺最窄”的一层
缺口先找不破坏任何承诺的办法，找不到再往上。影响严重不等于要交最高层。
"""
import json
import os

from .plan import validate, need, num
from .deps import evaluate
from .resources import summary, outstanding, EPS

HERE = os.path.dirname(os.path.abspath(__file__))
SPECIAL = ('player', 'opponent')


def matrix(path=None):
    with open(path or os.path.join(HERE, 'authority.json'), encoding='utf-8') as f:
        m = json.load(f)
    need(m.get('version') == 'ocs-authority/1' and isinstance(m.get('matrix'), list), '权限矩阵格式有误')
    return m


def widest(levels, m):
    """层级列表里范围最广的一层。player、opponent 优先于一切层级。"""
    for s in SPECIAL:
        if s in levels:
            return s
    order = m['levels']
    known = [x for x in levels if x in order]
    return min(known, key=order.index) if known else None


def narrowest(levels, m):
    order = m['levels']
    known = [x for x in levels if x in order]
    return max(known, key=order.index) if known else None


def decide(request, m=None):
    """按要改动的承诺种类定裁决层。

    request: {"source":"L1", "changes":["l2_commitment", ...], "threatens":["L3:center", ...], "preauthorized":false}
    返回 decider、impact（受影响的最广层级）以及两者是否不同。
    """
    m = m or matrix()
    rows = {r['change']: r for r in m['matrix']}
    changes = request.get('changes')
    need(isinstance(changes, list) and changes and all(c in rows for c in changes),
         'changes 须取自权限矩阵：' + '、'.join(rows))
    deciders = []
    for c in changes:
        r = rows[c]
        deciders.append(r['preauthorized'] if request.get('preauthorized') and r.get('preauthorized') else r['decider'])
    decider = widest(deciders, m)
    impact = widest([k.split(':')[0] for k in request.get('threatens', [])], m)
    src = request.get('source')
    return dict(decider=decider, impact=impact, differs=impact is not None and impact != decider,
                escalate=src is None or decider in SPECIAL or src not in m['levels'] or
                m['levels'].index(decider) < m['levels'].index(src),
                may_change=[rows[c]['may_change'] for c in changes],
                why='要改动的承诺：%s。裁决层取其中范围最广者，不按影响范围上推。' % '、'.join(changes))


def shortfall(plan, ask, m=None):
    """一项任务缺资源时，列出各种补法各自要改动哪些承诺，并给出应请示的最低一层。

    ask: {"task":"T1B", "account":"B13.30", "amount":1}，amount 是现有预留之外还要追加的数量
    """
    validate(plan)
    m = m or matrix()
    tasks = {t['id']: t for t in plan['tasks']}
    objs = {o['id']: o for o in plan['objectives']}
    need(isinstance(ask, dict) and ask.get('task') in tasks, 'ask.task 须为已有任务')
    need(any(a['id'] == ask.get('account') for a in plan['accounts']), 'ask.account 须为已有账户')
    need(num(ask.get('amount')) and ask['amount'] > 0, 'ask.amount 须为正数')
    t, amount = tasks[ask['task']], ask['amount']
    o = objs[t['objective']]
    direction = o.get('direction')
    acc = next(a for a in plan['accounts'] if a['id'] == ask['account'])
    info = summary(plan)
    states = evaluate(plan)['tasks']
    threatens = ['L1:' + t['id'], 'L2:%d' % plan['turn']]
    if o.get('milestone') and direction:
        threatens.append('L3:' + direction)
    options = []

    def option(kind, changes, keeps, breaks, **kw):
        pre = kw.pop('preauthorized', False)
        d = decide(dict(source='L1', changes=changes, preauthorized=pre), m)
        options.append(dict(kind=kind, decider=d['decider'], changes=changes, keeps=keeps, breaks=breaks, **kw))

    def floor_left(account, take):
        a = info[account]
        fl = plan.get('floors', {}).get(a['owner'], {}).get(account) if a['owner'] else None
        return fl, a['stock'] - a['reserved'] - take

    def preauth(src_dir, account):
        return any(x.get('to') == direction and x.get('from') == src_dir and x.get('account') == account
                   and x.get('max', 0) + EPS >= amount for x in plan.get('preauth', []))

    def foreign(owner):
        return owner != direction

    # 1　任务自己的预留在原计划需求之外还有富余：不用请示。amount 指现有预留之外还要追加的数量
    own = sum(outstanding(r) for r in plan['reservations'] if r['holder'] == t['id'] and r['account'] == acc['id'])
    paid = sum(r.get('paid', 0) for r in plan['reservations'] if r['holder'] == t['id'] and r['account'] == acc['id'])
    planned = t.get('needs', {}).get(acc['id'], 0)
    if own - max(0, planned - paid) + EPS >= amount:
        option('own_reservation', ['l1_method'], ['全部承诺'], [], amount=amount)

    # 2　账户空闲
    for a in plan['accounts']:
        if a['kind'] != acc['kind'] or info[a['id']]['free'] + EPS < amount:
            continue
        fl, left = floor_left(a['id'], amount)
        reserve = plan['global'].get('reserve', {}).get(a['id'], 0)
        breaks, changes = [], ['l2_commitment']
        if foreign(a['owner']):
            changes = ['cross_direction']
        if fl is not None and left < fl - EPS:
            breaks.append('方向 %s 的最低保留量 %g' % (a['owner'], fl))
            changes.append('l3_commitment')
        if info[a['id']]['free'] - amount < reserve - EPS:
            breaks.append('全局保留 %g' % reserve)
            changes.append('cross_direction')
        option('free_stock', sorted(set(changes)), ['其他任务的预留'], breaks, account=a['id'], amount=amount,
               preauthorized=foreign(a['owner']) and preauth(a['owner'], a['id']) and not breaks)

    # 3　向别的预留借
    for r in plan['reservations']:
        a = next(x for x in plan['accounts'] if x['id'] == r['account'])
        if r['holder'] == t['id'] or a['kind'] != acc['kind'] or outstanding(r) + EPS < amount:
            continue
        lender = tasks.get(r['holder'])
        lo = objs[lender['objective']] if lender else objs.get(r['holder'])
        ldir = lo.get('direction') if lo else a['owner']
        still = 0
        if lender and states[lender['id']]['state'] not in ('done', 'failed', 'abandoned', 'excluded', 'unnecessary', 'expired'):
            still = max(0, lender.get('needs', {}).get(r['account'], 0) - r.get('paid', 0))
        short = still - (outstanding(r) - amount)
        keeps, breaks, changes = [], [], ['l2_commitment']
        if foreign(ldir):
            changes = ['cross_direction']
        if short > EPS:
            cls = (lender or {}).get('class', lo['class'] if lo else 'should')
            breaks.append('出借方 %s 将缺 %g（%s）' % (r['holder'], short, cls))
            if cls == 'must' and lo and lo.get('milestone'):
                changes.append('l3_commitment')
        else:
            keeps.append('出借方 %s 仍够用' % r['holder'])
        if r.get('protected'):
            breaks.append('预留 %s 标为禁止动用' % r['id'])
            changes.append('player_constraint' if r['protected'] == 'player' else 'l3_commitment')
        option('borrow', sorted(set(changes)), keeps, breaks, reservation=r['id'], lender=r['holder'], amount=amount,
               preauthorized=foreign(ldir) and preauth(ldir, r['account']) and not breaks)

    # 4　无处可补：只能改承诺
    if not options:
        if o.get('milestone'):
            option('revise_milestone', ['l3_commitment'], [], ['回合目标 %s 对应的 L3 里程碑 %s' % (o['id'], o['milestone'])])
        else:
            option('revise_objective', ['l2_commitment'], [], ['回合目标 %s（%s）' % (o['id'], o['class'])])

    order = m['levels']
    cost = lambda x: (len(x['breaks']), -order.index(x['decider']) if x['decider'] in order else 1)
    options.sort(key=cost)
    best = options[0]
    clean = [x for x in options if not x['breaks']]
    return dict(task=t['id'], account=acc['id'], amount=amount, threatens=threatens,
                impact=widest([k.split(':')[0] for k in threatens], m), decider=best['decider'], recommended=best,
                options=options, escalate=best['decider'] != 'L1',
                why=('有不破坏任何承诺的补法，交 %s 决定即可' % best['decider']) if clean else
                    '所有补法都要改动既有承诺，按代价最小的一项交 %s' % best['decider'])


def may_auto(action, ctx, m=None):
    """一步动作能否不经模型直接执行。返回 mode：auto、decide（交回重新决策）或 stop（停下交有权方）。

    action: {"task":任务号, "branch":预案分支号, "costs":{账户:数量}, "needs_choice":bool, "choice_kind":选择种类,
             "opponent_choice":bool, "unknown_outcome":bool, "max_loss":数, "touches":[硬约束号]}
    ctx:    {"permission":"execute"|"plan_only", "delegated":[...]|null, "pending":对象|null, "snapshot":指纹,
             "clock":{"turn","sop"}, "stop":{"turn","sop"}|null, "unclear":bool, "plan":计划, "loss_limit":数|null,
             "constraints":[硬约束号]}
    """
    m = m or matrix()
    rules = m['auto']
    need(isinstance(action, dict) and isinstance(ctx, dict) and isinstance(ctx.get('plan'), dict), '需要 action、ctx 和 ctx.plan')
    plan = validate(ctx['plan'])
    stop, redo = [], []
    clock = ctx.get('clock')
    need(isinstance(clock, dict) and isinstance(clock.get('sop'), int), 'ctx.clock 须含 sop')
    if ctx.get('permission') != 'execute':
        stop.append('not_execute')
    if ctx.get('pending'):
        stop.append('pending')
    if action.get('opponent_choice'):
        stop.append('opponent_choice')
    if ctx.get('unclear'):
        stop.append('result_unclear')
    if plan.get('baseline') is not None and ctx.get('snapshot') is not None and plan['baseline'] != ctx['snapshot'] \
            and not ctx.get('snapshot_reviewed'):
        stop.append('snapshot_changed')
    s = ctx.get('stop')
    if s and (clock.get('turn', plan['turn']), clock['sop']) > (s['turn'], s['sop']):
        stop.append('beyond_stop')
    if set(action.get('touches', [])) & set(ctx.get('constraints', [])):
        stop.append('red_line')
    delegated = ctx.get('delegated')
    if action.get('needs_choice'):
        if delegated is not None and action.get('choice_kind') not in delegated:
            stop.append('not_delegated')
        else:
            redo.append('needs_choice')
    task = next((t for t in plan['tasks'] if t['id'] == action.get('task')), None)
    need(task, 'action.task 须为计划里的任务')
    state = evaluate(plan, clock)['tasks'][task['id']]
    if not task['window']['from'] <= clock['sop'] <= task['window']['to'] or state['state'] == 'expired':
        redo.append('outside_window')
    elif state['state'] not in ('ready', 'active'):
        redo.append('task_not_ready')
    branches = {b['id']: b for b in task.get('branches', []) if isinstance(b, dict)}
    b = branches.get(action.get('branch'))
    if not (b and b.get('approved')):
        redo.append('no_branch')
    for acc, amount in action.get('costs', {}).items():
        left = sum(outstanding(r) for r in plan['reservations'] if r['holder'] == task['id'] and r['account'] == acc)
        if amount > left + EPS:
            redo.append('unreserved_cost')
            break
    limit = ctx.get('loss_limit')
    if limit is not None and action.get('max_loss', 0) > limit:
        redo.append('over_loss_limit')
    mode = 'stop' if stop else 'decide' if redo else 'auto'
    out = dict(mode=mode, stop=[dict(code=c, text=rules['stop'][c]) for c in stop],
               decide=[dict(code=c, text=rules['decide'][c]) for c in redo], task_state=state['state'])
    # 动作本身可以自动执行，但其后是未知结果：批次到此为止，结果出来再判
    out['halt_after'] = bool(action.get('unknown_outcome')) and mode == 'auto'
    if out['halt_after']:
        out['note'] = rules['decide']['unknown_outcome']
    return out
