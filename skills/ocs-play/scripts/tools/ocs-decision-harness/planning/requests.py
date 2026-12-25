"""下级调拨申请与上级裁决的往返协议，以及重复上报检测。

申请：下级说明缺什么、缺多少、试过什么、等待的代价和最迟裁决时点。提交时由权限矩阵算出应请示的层级。
裁决：approve、reject、amend、defer。批准和改案在同一次操作里更新出借方与接收方，新额度到账前不可动用。
往返都能转成调度器的上报七项和 rulings 答复，本模块不直接改调度器。
"""
import copy
import re

from .plan import validate, need, text, num, PlanError
from .authority import shortfall, matrix
from .resources import transfer, reserve, EPS

RULINGS = ('approve', 'reject', 'amend', 'defer')
ESCALATION = ('event', 'evidence', 'threatens', 'gap', 'tried', 'waiting_cost', 'needs')


def _norm(s):
    return re.sub(r'[\s\W_]+', '', str(s), flags=re.UNICODE).lower()


def fingerprint(e, aliases=None):
    """一份上报的实质：谁、威胁什么、要什么。措辞、编号、事件号和证据清单不计入。

    有结构化 ask（账户、数量、来源）时按它比较，换说法不会变成新申请。没有 ask 时只能按 needs 文字去空白比较，
    同义改写识别不了，由调用方或上级判断。aliases 把改过号的任务映射回原沿革。
    """
    aliases = aliases or {}
    root = lambda k: aliases.get(k, k)
    ask = e.get('ask')
    if isinstance(ask, dict):
        want = ['ask', str(ask.get('account')), float(ask.get('amount', 0)), str(ask.get('from') or '')]
    else:
        want = ['text', _norm(e.get('needs', ''))]
    threat = sorted(':'.join([k.split(':')[0]] + [root(x) for x in k.split(':')[1:]]) for k in e.get('threatens', []))
    return [root(str(e.get('source', ''))), threat, want]


def duplicate(history, new, aliases=None):
    """新上报是不是已经报过的同一问题。

    history: [{"request":上报, "status":"open"|"deferred"|"approve"|"reject"|"amend", "facts":{当时的相关事实},
               "evidence":[当时用过的证据号], "id":...}]
    new:     {"request":上报, "facts":{现在的事实}, "evidence":[证据号], "effect":"新依据会改变哪项选择"}
    """
    need(isinstance(history, list) and isinstance(new, dict) and isinstance(new.get('request'), dict), '需要 history 和 new.request')
    fp = fingerprint(new['request'], aliases)
    same = [h for h in history if fingerprint(h['request'], aliases) == fp]
    if not same:
        return dict(duplicate=False, grounds='first', fingerprint=fp)
    last = same[-1]
    status = last.get('status', 'open')
    status = {'approved': 'approve', 'amended': 'amend', 'rejected': 'reject', 'defer': 'deferred'}.get(status, status)
    if status in ('open', 'deferred'):
        return dict(duplicate=True, of=last.get('id'), reason='pending', fingerprint=fp,
                    text='同一申请已提交，尚未裁决。等待答复，不再上报。')
    if status in ('approve', 'amend'):
        return dict(duplicate=True, of=last.get('id'), reason='already_ruled', fingerprint=fp,
                    text='同一申请已有裁决（%s）。按裁决执行，额度不够时提出数量不同的新申请。' % status)
    used_facts = {}
    used_evidence = set()
    for h in same:
        used_facts.update(h.get('facts', {}))
        used_evidence.update(h.get('evidence', []))
    now = new.get('facts', {})
    changed = [dict(fact=k, old=v, new=now[k]) for k, v in sorted(last.get('facts', {}).items()) if k in now and now[k] != v]
    back = [c for c in changed if any(h.get('facts', {}).get(c['fact']) == c['new'] for h in same)]
    changed = [c for c in changed if c not in back]
    fresh = [x for x in new.get('evidence', []) if x not in used_evidence]
    ignored = sorted(k for k in now if k not in used_facts)
    if changed:
        return dict(duplicate=False, grounds='fact', changed=changed, ignored=ignored, fingerprint=fp)
    if fresh and text(new.get('effect')):
        return dict(duplicate=False, grounds='counterexample', evidence=fresh, effect=new['effect'], ignored=ignored, fingerprint=fp)
    return dict(duplicate=True, of=last.get('id'), fingerprint=fp, ignored=ignored,
                reason='no_stated_effect' if fresh else 'no_new_basis',
                text=('有新证据但没有说明它会改变哪项裁决。' if fresh else
                      '同一申请已被驳回，相关事实没有变化' + ('（事实回到了已评估过的状态）' if back else '') +
                      '。保持驳回，改试未评估的合法替代或等待。'))


def to_escalation(req):
    """转成调度器 MODEL 结果里的 escalate 对象。"""
    e = dict(event=req['event'], evidence=req['evidence'], threatens=req['threatens'],
             gap='%s 缺 %g（账户 %s）' % (req['from']['task'], req['ask']['amount'], req['ask']['account']),
             tried=[a['text'] + '：' + a['result'] for a in req['alternatives']], waiting_cost=req['damage'],
             needs='请 %s 在 T%d/%d 之前裁决是否调拨' % (req['decider'], req['decide_by']['turn'], req['decide_by']['sop']),
             ask=dict(req['ask']), source=req['from']['task'])
    return e


def submit(plan, req, m=None, aliases=None):
    """登记一份调拨申请。返回新计划、补全后的申请和可交调度器的上报。"""
    p = copy.deepcopy(validate(plan))
    need(isinstance(req, dict) and text(req.get('id')) and all(r['id'] != req['id'] for r in p['requests']), '申请号为空或已存在')
    src = req.get('from')
    need(isinstance(src, dict) and src.get('level') in ('L1', 'L0', 'L2') and text(src.get('task')), 'from 须有 level 和 task')
    need(text(req.get('event')), '申请须指出触发它的事件号')
    need(isinstance(req.get('evidence'), list) and req['evidence'] and all(text(x) for x in req['evidence']),
         '证据不足：evidence 须列出检查点、核算或事件的编号')
    alts = req.get('alternatives')
    need(isinstance(alts, list) and alts and all(isinstance(a, dict) and text(a.get('text')) and text(a.get('result')) for a in alts),
         'alternatives 须列出本层试过的替代及各自结果，至少一项')
    need(text(req.get('damage')), '须写明不批准或等待的代价 damage')
    d = req.get('decide_by')
    need(isinstance(d, dict) and isinstance(d.get('turn'), int) and isinstance(d.get('sop'), int), '须给最迟裁决时点 decide_by.turn/sop')
    verdict = shortfall(p, dict(task=src['task'], **(req.get('ask') or {})), m)
    need(verdict['escalate'], '任务自己的预留还有余额，不需要申请')
    full = dict(id=req['id'], kind='allocation', event=req['event'], evidence=req['evidence'], alternatives=alts,
                damage=req['damage'], decide_by=d, ask=dict(account=verdict['account'], amount=verdict['amount']),
                threatens=verdict['threatens'], decider=verdict['decider'], impact=verdict['impact'],
                options=verdict['options'], status='open', ruling=None)
    full['from'] = dict(src)
    esc = to_escalation(full)
    hist = [dict(id=r['id'], request=to_escalation(r), status=r['status'],
                 facts=r.get('facts', {}), evidence=r['evidence']) for r in p['requests']]
    dup = duplicate(hist, dict(request=esc, facts=req.get('facts', {}), evidence=req['evidence'], effect=req.get('effect')), aliases)
    if dup['duplicate']:
        raise PlanError('重复申请（%s，原申请 %s）：%s' % (dup['reason'], dup['of'], dup['text']))
    full['facts'] = req.get('facts', {})
    full['grounds'] = dup['grounds']
    p['requests'].append(full)
    p['log'].append(dict(seq=len(p['log']) + 1, op='request', id=full['id'], decider=full['decider']))
    return dict(plan=validate(p), request=full, escalation=esc)


def rule(plan, rid, ruling, m=None):
    """登记裁决并落实。批准或改案时出借方和接收方一起更新。

    ruling: {"decision", "by":裁决层, "text", "amount":改案数量, "from":出借的预留号或账户, "wake":延期的唤醒条件}
    """
    m = m or matrix()
    p = copy.deepcopy(validate(plan))
    r = next((x for x in p['requests'] if x['id'] == rid), None)
    need(r, '找不到申请 ' + str(rid))
    need(r['status'] in ('open', 'deferred'), '申请 %s 已裁决（%s），不能再次裁决' % (rid, r['status']))
    need(isinstance(ruling, dict) and ruling.get('decision') in RULINGS, 'decision 取 ' + ' / '.join(RULINGS))
    need(text(ruling.get('text')), '裁决须写明理由 text')
    by, order = ruling.get('by'), m['levels']
    need(by in order or by == 'player', 'by 须为裁决层级或 player')
    wider = lambda a, b: a == 'player' or (b != 'player' and b in order and order.index(a) <= order.index(b))
    decision = ruling['decision']
    reply = dict(request=rid, to=r['from']['task'], decision=decision, text=ruling['text'], by=by)
    if decision == 'defer':
        need(ruling.get('wake'), 'defer 须写明 wake')
        need(wider(by, r['decider']), '越权：该申请应由 %s 裁决，%s 无权延期' % (r['decider'], by))
        reply['wake'] = ruling['wake']
    elif decision == 'reject':
        need(wider(by, r['decider']), '越权：该申请应由 %s 裁决，%s 无权驳回' % (r['decider'], by))
    else:
        amount = ruling.get('amount', r['ask']['amount'])
        need(num(amount) and amount > 0, '批准数量须为正数')
        need(decision == 'amend' or abs(amount - r['ask']['amount']) <= EPS, '数量与申请不同应使用 amend')
        src = ruling.get('from')
        fresh = shortfall(p, dict(task=r['from']['task'], account=r['ask']['account'], amount=amount), m)
        opt = next((o for o in fresh['options'] if src in (o.get('reservation'), o.get('account'))
                    and o['kind'] in ('borrow', 'free_stock')), None)
        need(opt, '按当前账面，%r 不是可用的来源。可用来源：%s' % (
            src, '、'.join(str(o.get('reservation') or o.get('account')) for o in fresh['options'] if o['kind'] in ('borrow', 'free_stock')) or '无'))
        need(wider(by, opt['decider']), '越权：从 %s 调拨要改动 %s，须由 %s 裁决' % (src, '、'.join(opt['changes']), opt['decider']))
        new_id = rid + '-grant'
        if opt['kind'] == 'borrow':
            p = transfer(p, src, new_id, r['from']['task'], amount, rid)
        else:
            p = reserve(p, new_id, src, r['from']['task'], amount, source=dict(ruling=rid))
        r = next(x for x in p['requests'] if x['id'] == rid)
        reply.update(granted=dict(reservation=new_id, amount=amount, source=src), breaks=opt['breaks'])
    r['status'] = decision if decision == 'defer' else {'approve': 'approved', 'reject': 'rejected', 'amend': 'amended'}[decision]
    if decision == 'defer':
        r['status'] = 'deferred'
    r['ruling'] = dict(ruling)
    p['log'].append(dict(seq=len(p['log']) + 1, op='ruling', id=rid, decision=decision, by=by))
    answer = dict(decision=decision, text=ruling['text'])
    if decision == 'defer':
        answer['wake'] = ruling['wake']
    return dict(plan=validate(p), reply=reply, scheduler_ruling=answer)
