"""Harness 运行质量统计（11.05、11.08–11.12）。Python 3.6+。

输入是一方的调度器库（只读）。可选输入：运行计量文件（模型用量和耗时，调度器本身不记）、单价表。
全部结果只作复盘用途，不回写调度器，也不作为下一次决策的输入。
"""
import datetime

from common import bump, level_of_target, load, ratio, target_of

HELD = ('no_new_basis', 'no_stated_effect', 'budget')
RECEIPT_KINDS = ('EXECUTE', 'ADVANCE', 'RECOVER')
TOOL_KINDS = ('VALIDATE', 'SURVEY', 'TOOL', 'CLOSE', 'SETTLE')
ENDED = ('done', 'failed', 'expired', 'dropped')
USAGE_FIELDS = ('input_tokens', 'output_tokens', 'cost', 'seconds')


def usage_index(usage):
    out = {}
    for u in usage or []:
        if isinstance(u, dict) and u.get('id'):
            out.setdefault(u['id'], []).append(u)
    return out


def priced(u, prices):
    """计量条目自带 cost 时用它；否则按单价表（每百万 token）折算。没有单价不估算。"""
    if u.get('cost') is not None:
        return float(u['cost'])
    p = (prices or {}).get(u.get('model'))
    if not p or u.get('input_tokens') is None or u.get('output_tokens') is None:
        return None
    return (u['input_tokens'] * p['input'] + u['output_tokens'] * p['output']) / 1e6


def calls(d, usage=None, prices=None):
    """11.08 各层模型调用次数与成本。"""
    levels = {}

    def slot(level):
        return levels.setdefault(level or '?', dict(model_calls=0, answered=0, questions=0, attempts=0,
                                                    spent=0, budget=0, granted=0, outcomes={}))
    index = usage_index(usage)
    seen, measured = set(), {}
    for st in d['steps']:
        ins = st['ins']
        if ins.get('kind') != 'MODEL':
            continue
        s = slot(ins.get('level'))
        s['model_calls'] += 1
        s['answered'] += st['report'] is not None
        for u in index.get(ins.get('id'), []):
            seen.add(ins['id'])
            m = measured.setdefault(ins.get('level') or '?', dict(calls=0, input_tokens=0, output_tokens=0,
                                                                 cost=0.0, seconds=0.0, unpriced=0))
            m['calls'] += 1
            for k in ('input_tokens', 'output_tokens', 'seconds'):
                m[k] += u.get(k) or 0
            c = priced(u, prices)
            if c is None:
                m['unpriced'] += 1
            else:
                m['cost'] += c
    for q in d['questions']:
        s = slot(q.get('level'))
        s['questions'] += 1
        s['spent'] += q.get('used') or 0
        s['budget'] += q.get('budget') or 0
    for a in d['attempts']:
        s = slot(d['level'].get(a['key']))
        s['attempts'] += 1
        bump(s['outcomes'], a['outcome'])
    for g in d['grants']:
        slot(d['level'].get(g['key']))['granted'] += g.get('amount') or 0
    total = sum(s['model_calls'] for s in levels.values())
    out = dict(levels=levels, model_calls=total, usage=None)
    if usage is None:
        out['missing'] = ['调度器库不记录 token、费用和耗时。需模型会话层按指令 id 提供运行计量文件'
                          '（字段 id、model、input_tokens、output_tokens、cost、seconds）']
    else:
        for m in measured.values():
            m['cost'] = round(m['cost'], 6)
            m['seconds'] = round(m['seconds'], 3)
        out['usage'] = dict(levels=measured, measured_calls=len(seen), unmeasured_calls=total - len(seen),
                            unknown_ids=sorted(set(index) - {st['ins'].get('id') for st in d['steps']}))
    return out


def intercepts(d):
    """11.09 无依据重复推理的拦截次数。"""
    levels = {}

    def slot(level):
        return levels.setdefault(level or '?', dict(held={}, repeat=0, revoked=0, ledger_refused=0, model_calls=0))
    for st in d['steps']:
        if st['ins'].get('kind') == 'MODEL':
            slot(st['ins'].get('level'))['model_calls'] += 1
    for a in d['attempts']:
        s = slot(d['level'].get(a['key']))
        note = a.get('note') or ''
        if a['outcome'] == 'waiting' and note in HELD:
            bump(s['held'], note)            # 调用前就被拦下，没有发出模型指令
        if a['outcome'] == 'repeat':
            s['repeat'] += 1                 # 模型原样重提已否决的候选
        if a['outcome'] == 'revoked':
            s['revoked'] += 1                # 执行器拒绝后撤回结论，该候选不得再用
        if a['outcome'] in ('rejected', 'repeat') and note == 'checked_by:ledger':
            s['ledger_refused'] += 1         # 决策账直接挡下，没有再送核算
    reused = dict(reuse=0, default=0)
    asked = 0
    cache = {}
    for st in d['steps']:
        ins, r = st['ins'], st['report'] or {}
        src = (ins.get('answer') or {}).get('source')
        if ins.get('kind') == 'EXECUTE' and ins.get('mode') == 'resume' and src in reused:
            reused[src] += 1
        if ins.get('kind') == 'WAIT' and ins.get('choice') == 'unresolved':
            asked += 1
        if ins.get('kind') == 'MODEL' and ins.get('cache_review'):
            bump(cache, 'offered')
            v = (r.get('cache_review') or {}).get('verdict')
            if v:
                bump(cache, v)
    held = sum(sum(s['held'].values()) for s in levels.values())
    made = sum(s['model_calls'] for s in levels.values())
    return dict(levels=levels, held_before_call=held,
                held_by_reason={k: sum(s['held'].get(k, 0) for s in levels.values()) for k in HELD},
                repeat=sum(s['repeat'] for s in levels.values()),
                revoked=sum(s['revoked'] for s in levels.values()),
                ledger_refused=sum(s['ledger_refused'] for s in levels.values()),
                answered_without_model=reused, handed_to_player=asked, semantic_cache=cache,
                held_share=ratio(held, held + made),
                note='held_before_call 是没有发出的模型调用；repeat 和 ledger_refused 是已发出但被判为重复的调用。'
                     '计划层直接复用旧结论不落账，不在此列')


def autonomy(d):
    """11.10 自动执行比例与玩家接管次数。"""
    s = d['state']
    side = s.get('side')
    by = {}
    waits, confirms = {}, dict(approved=0, declined=0)
    opponent = 0
    decisions = {}
    stops = []
    auto = manual = 0
    handed = 0
    verdicts = {}
    for st in d['steps']:
        ins, r = st['ins'], st['report']
        if ins.get('kind') == 'WAIT' and ins.get('choice') == 'confirm' and ins.get('subject') == 'receipt' \
                and r and isinstance(r.get('approve'), bool):
            verdicts[ins.get('about')] = r['approve']      # 没有回执核验器时由玩家确认
    for i, st in enumerate(d['steps']):
        ins, r = st['ins'], st['report']
        kind = ins.get('kind')
        nxt = d['steps'][i + 1]['ins'].get('kind') if i + 1 < len(d['steps']) else None
        if kind in ('EXECUTE', 'ADVANCE', 'RECOVER'):
            origin = ins if kind != 'RECOVER' else (ins.get('frozen') or {}).get('instruction') or {}
            if kind != 'RECOVER':
                bump(by.setdefault(kind, {}), ins.get('by') or '?')
            # 报了 confirmed 但随即冻结的不算完成；恢复后确认的算在原指令的执行方名下
            settled = r and r.get('status') == 'confirmed' and verdicts.get(ins.get('id')) is not False and \
                nxt != 'RECOVER' and not (kind == 'RECOVER' and nxt == 'STOP')
            if settled:
                if origin.get('by') == 'executor' and r.get('verified_by') != 'player' and ins.get('id') not in verdicts:
                    auto += 1
                else:
                    manual += 1
            if kind == 'EXECUTE' and ins.get('mode') == 'resume':
                bump(decisions, (ins.get('answer') or {}).get('source') or '?')
        elif kind == 'WAIT':
            if ins.get('to') == 'player':
                bump(waits, ins.get('choice') or '?')
                if ins.get('choice') == 'confirm' and r and isinstance(r.get('approve'), bool):
                    confirms['approved' if r['approve'] else 'declined'] += 1
                if ins.get('pending') and (ins['pending'].get('actor') == side) and \
                        s.get('permission') == 'execute' and ins.get('choice') not in ('ruling',):
                    handed += 1
            else:
                opponent += 1
        elif kind == 'STOP':
            stops.append(ins.get('reason'))
    planned = ('到达授权终点', '终局', '本游戏回合结束，等待玩家授权继续')
    unplanned = [x for x in stops if x not in planned]
    takeover = dict(unresolved=waits.get('unresolved', 0), declined_confirm=confirms['declined'],
                    own_choice_returned=handed, unplanned_stop=len(unplanned))
    return dict(permission=s.get('permission'), executions=by, confirmed_auto=auto, confirmed_by_player=manual,
                auto_share=ratio(auto, auto + manual), player_waits=waits, confirms=confirms,
                opponent_waits=opponent, pending_decided_by=decisions, stops=stops,
                takeover=takeover, takeovers=sum(takeover.values()),
                note='接管指本应由 harness 完成、最终交回玩家的情形：无依据可重算、玩家否决核对、'
                     '已委托的本方选择退回玩家、计划外停止。玩家按分工确定 L4 和方向、逐次确认属于正常分工，列在 player_waits')


def parse_iso(x):
    # Python 3.6 没有 fromisoformat
    for fmt in ('%Y-%m-%dT%H:%M:%S%z', '%Y-%m-%dT%H:%M:%S.%f%z', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%dT%H:%M:%S.%f'):
        try:
            text = x
            if '%z' in fmt and len(x) > 6 and x[-3] == ':':
                text = x[:-3] + x[-2:]
            return datetime.datetime.strptime(text, fmt)
        except (TypeError, ValueError):
            continue
    return None


def elapsed(a, b):
    a, b = parse_iso(a), parse_iso(b)
    if a is None or b is None or (a.tzinfo is None) != (b.tzinfo is None):
        return None
    return (b - a).total_seconds()


def tools(d, usage=None):
    """11.11 工具失败率、恢复率与耗时。"""
    index = usage_index(usage)
    kinds = {}
    receipts = {}
    freezes = recovered = lost = 0
    why = {}
    for i, st in enumerate(d['steps']):
        ins, r = st['ins'], st['report']
        kind = ins.get('kind')
        if kind not in TOOL_KINDS + RECEIPT_KINDS:
            continue
        k = kinds.setdefault(kind, dict(issued=0, reported=0, ok=0, failed=0, seconds=None, timed=0))
        k['issued'] += 1
        if kind == 'RECOVER':
            freezes += 1
            bump(why, (ins.get('frozen') or {}).get('why') or '?')
        if r is None:
            continue
        k['reported'] += 1
        if kind in RECEIPT_KINDS:
            status = r.get('status')
            bump(receipts.setdefault(kind, {}), status or '?')
            good = status == 'confirmed'
        elif kind == 'SETTLE':
            good = True
        else:
            good = r.get('status') == 'ok'
        nxt = d['steps'][i + 1]['ins'].get('kind') if i + 1 < len(d['steps']) else None
        if kind in RECEIPT_KINDS and good and nxt == 'RECOVER':
            good = False                       # 报了 confirmed，但逐项核对不符而冻结
        if kind == 'RECOVER':
            if nxt in ('RECOVER', 'STOP') or r.get('status') == 'unclear':
                lost += 1
            elif nxt is not None or not d['state'].get('frozen'):
                recovered += 1
        k['ok' if good else 'failed'] += 1
        took = [u['seconds'] for u in index.get(ins.get('id'), []) if u.get('seconds') is not None]
        t = sum(took) if took else elapsed(st['at'], st['rat'])
        if t is not None:
            k['seconds'] = round((k['seconds'] or 0) + t, 3)
            k['timed'] += 1
    for k in kinds.values():
        k['failure_rate'] = ratio(k['failed'], k['reported'])
        k['mean_seconds'] = ratio(k['seconds'], k['timed']) if k['timed'] else None
    checkers = {}
    for a in d['attempts']:
        note = a.get('note') or ''
        if note.startswith('checked_by:') and a['outcome'] in ('accepted', 'rejected', 'repeat'):
            c = checkers.setdefault(note[len('checked_by:'):], dict(accepted=0, rejected=0))
            c['accepted' if a['outcome'] == 'accepted' else 'rejected'] += 1
    out = dict(kinds=kinds, receipts=receipts, freezes=freezes, recovered=recovered, not_recovered=lost,
               recovery_rate=ratio(recovered, freezes), freeze_reasons=why, checkers=checkers,
               still_frozen=bool(d['state'].get('frozen')))
    missing = ['核算工具自身报错（退出码非 0、超时）会让整笔事务回滚，库里不留痕迹，此处统计不到']
    if not any(k['timed'] for k in kinds.values()):
        missing.append('journal 没有时间列，运行计量文件也未给 seconds，耗时为空')
    out['missing'] = missing
    return out


def defect_key(x):
    """缺陷约定为 {id, kind, rule, text}。自由文本归为未分类，原文保留。"""
    if isinstance(x, dict):
        return (x.get('kind') or 'unclassified', x.get('rule') or '', x.get('text') or x.get('id') or str(x))
    return ('unclassified', '', str(x))


def rules(d):
    """11.12 规则错误与遗漏事项。"""
    found = {}

    def add(x, level, source):
        kind, rule, text = defect_key(x)
        f = found.setdefault((kind, rule, text), dict(kind=kind, rule=rule, text=text, count=0, levels={}, sources={}))
        f['count'] += 1
        bump(f['levels'], level or '?')
        bump(f['sources'], source)
    for a in d['attempts']:
        if a['outcome'] in ('rejected', 'revoked'):   # repeat 是同一缺陷的重复，不再计数
            for x in a.get('reasons') or []:
                add(x, d['level'].get(a['key']), 'executor' if a['outcome'] == 'revoked' else 'check')
    omitted = []
    unresolved_at_close = 0
    for st in d['steps']:
        ins, r = st['ins'], st['report'] or {}
        kind = ins.get('kind')
        if kind == 'TOOL' and r.get('status') not in (None, 'ok'):
            for x in r.get('defects') or []:
                add(x, level_of_target(d, ins.get('item')), 'tool')
        if kind == 'CLOSE':
            unresolved_at_close += len(ins.get('unresolved') or [])
            for key, state in (r.get('resolve') or {}).items():
                if state != 'done':
                    omitted.append(dict(item=key, result=state, at=ins.get('clock'), level=level_of_target(d, key)))
        if kind == 'ADVANCE' and r.get('status') == 'confirmed':
            for key in ins.get('lapsed') or []:
                if d['state'].get('items', {}).get(key, {}).get('status') == 'expired':
                    omitted.append(dict(item=key, result='expired', at=ins.get('clock'),
                                        level=level_of_target(d, key)))
    by_kind = {}
    for f in found.values():
        bump(by_kind, f['kind'], f['count'])
    return dict(defects=sorted(found.values(), key=lambda f: (-f['count'], f['text'])), by_kind=by_kind,
                omitted=omitted, omitted_count=len(omitted), unresolved_at_close=unresolved_at_close,
                note='缺陷带 kind（如 rule_error、omission、resource、format）和 rule（条款号）时按其归类；'
                     '核算工具只给自由文本时列为 unclassified，不由本工具猜测归类')


def goals(d, outcomes=None, memory=None):
    """11.05 各层目标完成率。事项结局取自调度器；上层目标是否达成只认外部给出的验收结论。"""
    s = d['state']
    items = {}
    for i in s.get('items', {}).values():
        lv = items.setdefault(i.get('level', 'L0'), dict(total=0, status={}))
        lv['total'] += 1
        bump(lv['status'], i.get('status') or '?')
    for lv in items.values():
        ended = sum(lv['status'].get(k, 0) for k in ENDED)
        lv.update(ended=ended, open=lv['total'] - ended, completion=ratio(lv['status'].get('done', 0), ended))
    plans = {}
    for key, p in s.get('plans', {}).items():
        lv = plans.setdefault(key.split(':')[0], dict(total=0, status={}, replans=0))
        lv['total'] += 1
        bump(lv['status'], p.get('status') or '?')
        lv['replans'] += max(0, (p.get('version') or 0) - 1)
    out = dict(items=items, plans=plans, accepted=None, tasks=None)
    if outcomes:
        acc = {}
        for target, o in outcomes.items():
            if isinstance(o, dict) and isinstance(o.get('success'), bool):
                lv = acc.setdefault(level_of_target(d, target), dict(judged=0, met=0))
                lv['judged'] += 1
                lv['met'] += o['success']
        for lv in acc.values():
            lv['rate'] = ratio(lv['met'], lv['judged'])
        out['accepted'] = acc
    else:
        out['missing'] = ['计划发布不等于目标达成。L4 至 L2 的目标是否达成需独立验收结论（outcome:目标 的 success），当前库中没有']
    if memory:
        tasks = {}
        for r in memory.get('records', {}).values():
            if r.get('kind') == 'task' and r.get('until') is None:
                bump(tasks, (r.get('data') or {}).get('status') or '?')
        out['tasks'] = dict(source='memory:M1 task.status', status=tasks)
    return out


def summary(path, usage=None, prices=None, outcomes=None, memory=None, label=None):
    d = load(path)
    s = d['state']
    import forecast
    merged = forecast.actuals(d, outcomes)
    return dict(purpose='review_only', label=label, game=s.get('game'), side=s.get('side'), branch=s.get('branch'),
                module=s.get('module'), scenario=s.get('scenario'), seq=d['seq'], clock=s.get('clock'),
                instructions=len(d['steps']),
                goals=goals(d, {k: v['value'] for k, v in merged.items()}, memory),
                calls=calls(d, usage, prices), intercepts=intercepts(d), autonomy=autonomy(d),
                tools=tools(d, usage), rules=rules(d), forecast=forecast.deviation(d, outcomes, memory))
