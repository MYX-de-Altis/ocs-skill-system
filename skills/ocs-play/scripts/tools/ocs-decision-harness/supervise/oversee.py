"""监督结论。Python 3.6+。

调度器在三个时点调用：accept 模型交来新的批次和委托时，before 批次交执行器之前，after 回执入账之后。
输出一条结论，status 取 continue、wait、takeover、escalate、blocked，格式见 status.schema.json。
本模块不保存状态；轨迹、已触发的事件、失败记录都由调度器保存并随输入给出。
"""
import cond
import delegation as dg
import detect
import recover

PHASES = ('accept', 'before', 'after')
ORDER = ['continue', 'takeover', 'escalate', 'wait', 'blocked']


def watch(d):
    """委托的各项条件和额度引用到的事实名。调度器据此记下失败时的事实值。"""
    names = set()
    for _, c in dg.conds(d):
        names |= cond.names(c)
    for lim in d.get('limits') or []:
        if lim.get('source'):
            names.add(lim['source']['fact'])
    for m in d.get('progress') or []:
        if 'fact' in (m.get('source') or {}):
            names.add(m['source']['fact'])
    return sorted(names)


def oversee(p, stops=None, auth=None):
    cond.need(isinstance(p, dict) and p.get('phase') in PHASES, 'phase 取 ' + '、'.join(PHASES))
    phase, d = p['phase'], p.get('delegation')
    stops = stops or dg.stop_table()
    auth = auth or dg.authority()
    val = dg.validate(d, stops)
    out = dict(phase=phase, status='continue', to=None, reasons=[], findings=[], marks=[], metrics={}, budget=[],
               fired=[], watch=[], unknown=[], warnings=val['warnings'])
    if not val['ok']:
        out.update(status='takeover' if phase == 'accept' else 'blocked', to='self',
                   reasons=['委托不合格：' + x for x in val['problems']], marks=['delegation:invalid'])
        return out
    ctx = detect.context(p)
    if phase == 'accept':
        cond.need(ctx['batch'] is not None, 'accept 须给出 batch')
        fs = []
        dd = recover.dedup(d, ctx['batch'], ctx['failed'], ctx['facts'], (ctx['item'].get('evidence') or []))
        out['dedup'] = dd
        if dd['duplicate'] and not dd['allow']:
            fs.append(detect.finding('dedup', 'same_batch', 'takeover', 'method', 'self', dd['text'],
                                     dict(of=dd['of'], signature=dd['signature'])))
        if ctx['derived']['window'] == 'after':
            fs.append(detect.finding('scope', 'window', 'escalate', 'window', detect.owner('window', None, d, auth),
                                     '已过委托的行动窗口', dict(clock=ctx['clock'])))
        fs += detect.scope(d, ctx) + detect.protect(d, ctx)
        rows, more = detect.budget(d, ctx)
        fs += more + detect.premises(d, ctx) + detect.objective(d, ctx)
    else:
        fs = detect.stops(d, ctx, stops) + detect.scope(d, ctx) + detect.protect(d, ctx)
        rows, more = detect.budget(d, ctx)
        fs += more + detect.premises(d, ctx) + detect.objective(d, ctx) + detect.deviation(d, ctx) + \
            detect.stall(d, ctx)
    active = [f for f in fs if f['verdict'] != 'continue']
    out.update(findings=fs, metrics=ctx['metrics'], budget=rows, watch=watch(d),
               marks=['{}:{}'.format(f['kind'], f['id']) for f in active],
               unknown=['{}:{}'.format(f['kind'], f['id']) for f in fs if f.get('unknown')])
    if not active:
        return out
    out['reasons'] = [f['text'] for f in active]
    decide = [f for f in active if f['verdict'] in ('takeover', 'escalate')]
    lv = recover.min_level(decide, d, ctx, auth)
    out['level'] = lv
    if phase == 'accept':
        # 接收时不放行：不合格的委托作为反例退回提出它的那一层
        out.update(status='takeover', to='self')
        return out
    found = recover.contingencies(d, ctx, active)
    out['contingencies'] = found['rows']
    soft = all(f['verdict'] == 'takeover' and f['kind'] != 'objective' for f in active) and lv['self']
    # 正要执行的就是这份预案时，换成它自己解决不了问题
    now = None if ctx['batch'] is None else dg.substance(ctx['batch'], dg.fields(d))
    chosen = next((r for r in found['rows'] if r['valid'] and dg.substance(r['batch'], dg.fields(d)) != now), None)
    if soft and chosen:
        out['fired'] = [f['fired'] for f in active if f.get('fired')]
        out.update(status='continue', to=None,
                   switch=dict(contingency=chosen['id'], batch=chosen['batch'], covers=out['marks']),
                   reasons=out['reasons'] + ['改用已核定的预案 ' + chosen['id']])
        return out
    status = max((f['verdict'] for f in active), key=ORDER.index)
    if status == 'escalate' and lv['self']:
        status = 'takeover'
    out['status'] = status
    # 只有这次真正据以处置的事件才算触发过；被等待或阻塞压住的收回类发现列为 deferred，恢复后重新处理
    acted = ('wait', 'blocked') if status in ('wait', 'blocked') else ('takeover', 'escalate')
    out['fired'] = [f['fired'] for f in active if f.get('fired') and f['verdict'] in acted]
    out['deferred'] = ['{}:{}'.format(f['kind'], f['id']) for f in active if f['verdict'] not in acted]
    if status == 'blocked':
        out['to'] = 'self'
        wake = merge([f for f in active if f['verdict'] == 'blocked'])
        if wake:
            out['wake'] = wake
    elif status == 'wait':
        waits = [f for f in active if f['verdict'] == 'wait']
        out['to'] = waits[0]['to']
        out['wake'] = merge(waits)
    elif status == 'takeover':
        out['to'] = 'player' if lv['target'] == 'player' else 'self'
    else:
        out['to'] = lv['target']
        out['request'] = request(d, ctx, decide, lv, found)
    return out


def merge(findings):
    """合并几项等待的唤醒条件：任何一项满足即唤醒。"""
    wake = {}
    for f in findings:
        w = f.get('wake') or {}
        for k in ('facts', 'events'):
            if w.get(k):
                wake[k] = sorted(set(wake.get(k, [])) | set(w[k]))
        if w.get('pending'):
            wake['pending'] = True
        if isinstance(w.get('after'), dict):
            a = w['after']
            if 'after' not in wake or (a['turn'], a.get('sop', 0)) < (wake['after']['turn'], wake['after'].get('sop', 0)):
                wake['after'] = a
    return wake


def request(d, ctx, findings, lv, found):
    """按调度器的上报格式写全七项。内容全部来自检测结果，不含推测。"""
    self_key = '{}:{}'.format(d['level'], d['item'])
    marks = ['{}:{}'.format(f['kind'], f['id']) for f in findings]
    tried = ['预案 {}：{}'.format(r['id'], '；'.join(r['why'])) for r in found['rows'] if not r['valid']]
    w = (d.get('window') or {}).get('to')
    goal = (d.get('objective') or {}).get('text')
    cost = '任务“{}”停在 {}'.format(goal or d['item'], ctx.get('point') or '当前节点')
    if w:
        cost += '，窗口到 T{}/{} 为止'.format(w['turn'], w['sop'])
    threat = [lv['target']] + ([self_key] if lv['target'] != self_key else [])
    return dict(event=(ctx['events'][-1] if ctx['events'] else 'supervise:' + dg.digest([d['id'], marks, ctx['snapshot']])),
                evidence=marks, threatens=threat, gap='；'.join(f['text'] for f in findings),
                tried=tried or ['委托里没有可用的预案'], waiting_cost=cost,
                needs='{} 决定：放宽上述约束、改任务，或确认放弃'.format(lv['target']))
