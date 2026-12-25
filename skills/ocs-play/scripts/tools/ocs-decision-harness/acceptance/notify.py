"""验收结果的通知：转成调度器现有的报回字段，以及给依赖管理器的事件。

不改 loop 下的文件，只按 loop/README.md 的口径生成 facts、events、invalidate、resolve、defects。Python 3.6+。
"""
from goal import LIFE, TERMINAL

# 各类指令允许的报回字段，取自 loop/scheduler.py 的 ALLOW。测试里与原件比对，防止走样。
ALLOW = dict(
    SURVEY={'status', 'items', 'pending', 'first', 'facts', 'directions', 'invalidate', 'events'},
    TOOL={'status', 'defects', 'facts', 'events', 'pending', 'invalidate'},
    CLOSE={'status', 'resolve', 'items', 'facts', 'events', 'invalidate', 'pending'},
    VALIDATE={'status', 'reason', 'snapshot', 'pending', 'first', 'facts', 'directions', 'invalidate', 'events'})
RESOLVE = ('done', 'dropped', 'deferred', 'failed')
REVIEW = ('failed', 'expired', 'partial')      # 这些结局要让上级计划重评


def fact_name(goal):
    return 'accept:' + goal


def event_id(ev):
    """同一次转换只有一个事件号，重复通知可按它去重。"""
    return 'accept:{}:{}:{}'.format(ev['goal'], ev['to'], ev['evidence'])


def unmet(res):
    """未达成的验收项，写成调度器 defects 认得的 {id, text}。"""
    out = []
    for row in res['evidence']['criteria']:
        if row['status'] != 'met' and row['required']:
            out.append(dict(id='accept:{}:{}:{}'.format(res['state']['goal'], row['id'], row['status']),
                            text='{} 未达成（{}）：{}'.format(row['id'], row['status'], row['text'])))
    for f in res['evidence']['fail_when']:
        if f['status'] == 'met':
            out.append(dict(id='accept:{}:{}:fail'.format(res['state']['goal'], f['id']),
                            text='失败条件成立：' + (f['text'] or f['id'])))
    return out


def affected(spec, res):
    """这次验收要让哪些计划重评。只在状态发生转换或条件丢失时给，不重复触发。"""
    keys = spec.get('bind', {}).get('invalidate', [])
    hit = any(e['to'] in REVIEW or e['event'] == 'reopen' for e in res['events'])
    hit = hit or any(n['note'] in ('lost', 'criterion_missed') for n in res['notes'])
    return list(keys) if hit else []


def to_scheduler(kind, specs, results, instruction=None):
    """把一轮验收结果转成对某类指令的报回片段（不含 id）。

    kind 取 SURVEY、CLOSE、TOOL、VALIDATE。specs、results 以目标 id 为键，results 是 goal.step 的返回。
    - facts：每个目标一项 accept:<目标> = 状态。事项把它列进 watch，状态变了才算新依据。
    - events：只有发生转换的目标才出事件号。
    - invalidate：目标失败、过期、部分达成、重开或条件丢失时，bind.invalidate 里的计划键。
    - CLOSE 的 resolve：指令 unresolved 里绑定了目标的事项，按转换表给结局；未到终态的给 deferred。
    - TOOL：指令的 item 绑定的目标达成才报 ok，否则给 defects。
    """
    if kind not in ALLOW:
        raise ValueError('不支持的指令类型 ' + str(kind))
    out = dict(status='ok', facts={}, events=[], invalidate=[])
    for gid in sorted(results):
        res = results[gid]
        out['facts'][fact_name(gid)] = res['state']['status']
        out['events'] += [event_id(e) for e in res['events']]
        out['invalidate'] += [k for k in affected(specs[gid], res) if k not in out['invalidate']]
    by_item = {specs[g].get('bind', {}).get('item'): g for g in results}
    if kind == 'CLOSE':
        out['resolve'] = {}
        for item in (instruction or {}).get('unresolved', []):
            if item in by_item:
                out['resolve'][item] = LIFE['scheduler_item'][results[by_item[item]]['state']['status']]
    if kind == 'TOOL':
        gid = by_item.get((instruction or {}).get('item'))
        if gid is None:
            out.update(status='fail', defects=[dict(id='accept:unbound', text='该事项没有绑定验收目标')])
        elif results[gid]['state']['status'] != 'achieved':
            out.update(status='fail', defects=unmet(results[gid]) or [dict(
                id='accept:{}:{}'.format(gid, results[gid]['state']['status']),
                text='目标尚未达成，状态 ' + results[gid]['state']['status'])])
    if kind in ('TOOL', 'VALIDATE'):
        out.pop('resolve', None)
    for k in ('events', 'invalidate'):
        if not out[k]:
            del out[k]
    extra = set(out) - ALLOW[kind]
    assert not extra, extra
    return out


def merge(base, extra):
    """把验收片段并进调用方自己的报回。status 以调用方为准；验收不通过时取 fail。"""
    out = dict(base)
    for k, v in extra.items():
        if k == 'status':
            out['status'] = v if v != 'ok' else out.get('status', v)
        elif isinstance(v, dict):
            out[k] = dict(out.get(k, {}), **v)
        elif isinstance(v, list):
            out[k] = list(out.get(k, [])) + [x for x in v if x not in out.get(k, [])]
        else:
            out[k] = v
    return out


def to_dependency(specs, results):
    """给依赖管理器（模块 03）的事件：谁的状态变了、证据在哪、牵连哪些上级和计划。"""
    out = []
    for gid in sorted(results):
        res, spec = results[gid], specs[gid]
        up = [spec['parent']] if 'parent' in spec else []
        common = dict(goal=gid, level=spec['level'], rev=spec['rev'], parents=up,
                      plans=affected(spec, res), evidence=res['evidence']['id'], at=res['evidence']['at'],
                      progress=res['evidence']['summary']['progress'])
        for e in res['events']:
            out.append(dict(common, type='goal_status', id=event_id(e), event=e['event'], to=e['to'],
                            terminal=e['to'] in TERMINAL, open=res['evidence']['summary']['open'],
                            **{'from': e['from']}))
        for n in res['notes']:
            if n['note'] in ('lost', 'criterion_missed', 'hold_broken', 'hold_unverified'):
                out.append(dict(common, type='goal_note', note=n['note'],
                                id='accept:{}:{}:{}'.format(gid, n['note'], res['evidence']['id']),
                                criteria=n.get('criteria') or [n['criterion']]))
    return out
