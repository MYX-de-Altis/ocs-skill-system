"""决策质量：预计与实际的偏差（11.01–11.04）。Python 3.6+。

预计值取自决策账里已通过核算的提案（proposal.forecast），实际值取自已入账的事实 outcome:<目标>
或调用方另给的结果文件。字段见 forecast.schema.json。两边缺哪一项就如实列为缺失，不推断、不补数。
预计必须先于实际入账，否则视为事后补写，不参与统计。
"""
from common import level_of_target, ratio, target_of

PREFIX = 'outcome:'
BINS = ((0.0, 0.2), (0.2, 0.4), (0.4, 0.6), (0.6, 0.8), (0.8, 1.0001))
SMALL = 10


def number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def forecasts(d):
    """每个目标最后一份通过核算、带 forecast 的提案。"""
    by_step = {st['ins'].get('id'): st for st in d['steps']}
    idents = {q['key']: q.get('ident') or {} for q in d['questions']}
    out = {}
    for a in d['attempts']:
        res = a.get('result')
        prop = res.get('proposal') if isinstance(res, dict) else None
        f = prop.get('forecast') if isinstance(prop, dict) else None
        if a['outcome'] != 'accepted' or not isinstance(f, dict):
            continue
        st = by_step.get(a.get('step'))
        target = target_of(st['ins']) if st else idents.get(a['key'], {}).get('lineage')
        out[target] = dict(target=target, forecast=f, attempt=a['n'], key=a['key'], at=a.get('at'),
                           level=d['level'].get(a['key']), clock=st['ins'].get('clock') if st else None,
                           n=(st['rn'] or st['n']) if st else None)
    return out


def actuals(d, outcomes=None):
    """已入账的实际结果。事实优先，结果文件只补事实里没有的目标。"""
    out = {}
    facts = d['state'].get('facts', {})
    for key, value in facts.items():
        if not key.startswith(PREFIX) or not isinstance(value, dict):
            continue
        n = None
        for j in d['journal']:
            body = j['body'] if isinstance(j['body'], dict) else {}
            if j['kind'] in ('report', 'note') and (body.get('facts') or {}).get(key) == value:
                n = j['n']
        out[key[len(PREFIX):]] = dict(value=value, n=n, source='fact')
    for target, value in (outcomes or {}).items():
        if target not in out and isinstance(value, dict):
            out[target] = dict(value=value, n=None, source='file')
    return out


def finished(d):
    """事项办结时的调度器时点：最后一次确认且不再继续的执行。"""
    out = {}
    items = d['state'].get('items', {})
    for st in d['steps']:
        ins, r = st['ins'], st['report'] or {}
        key = ins.get('item')
        if ins.get('kind') == 'EXECUTE' and key and r.get('status') == 'confirmed' and not r.get('more') \
                and items.get(key, {}).get('status') == 'done':
            out[key] = ins.get('clock')
    return out


def nodes(clock, size):
    return clock['turn'] * size + clock['sop']


def spread(pairs):
    """pairs 为 (预计, 实际)。误差 = 实际 − 预计。"""
    if not pairs:
        return dict(n=0)
    err = [a - f for f, a in pairs]
    return dict(n=len(err), mean_forecast=round(sum(f for f, _ in pairs) / len(err), 4),
                mean_actual=round(sum(a for _, a in pairs) / len(err), 4),
                mean_error=round(sum(err) / len(err), 4), mean_abs_error=round(sum(map(abs, err)) / len(err), 4),
                over=sum(e > 0 for e in err), under=sum(e < 0 for e in err), small_sample=len(err) < SMALL)


def calibration(rows):
    """rows 为 (预计成功率, 实际是否成功, 层级)。"""
    if not rows:
        return dict(n=0)
    n = len(rows)
    bins = []
    for lo, hi in BINS:
        got = [(p, s) for p, s, _ in rows if lo <= p < hi]
        if got:
            bins.append(dict(range=[lo, min(hi, 1.0)], n=len(got),
                             mean_forecast=round(sum(p for p, _ in got) / len(got), 4),
                             success_rate=ratio(sum(s for _, s in got), len(got))))
    levels = {}
    for p, s, lv in rows:
        x = levels.setdefault(lv or '?', dict(n=0, p=0.0, hit=0))
        x['n'] += 1
        x['p'] += p
        x['hit'] += s
    for x in levels.values():
        x.update(mean_forecast=round(x.pop('p') / x['n'], 4), success_rate=ratio(x.pop('hit'), x['n']))
    return dict(n=n, mean_forecast=round(sum(p for p, _, _ in rows) / n, 4),
                success_rate=ratio(sum(s for _, s, _ in rows), n),
                brier=round(sum((p - s) ** 2 for p, s, _ in rows) / n, 4), bins=bins, levels=levels,
                small_sample=n < SMALL)


def reservations(memory):
    """记忆库里现成的补给口径：预留额度与已付、已释放。"""
    rows, total = [], dict(granted_T=0, paid_T=0, released_T=0)
    for h in memory.get('holdings', []):
        g, p, r = (int(h.get(k) or 0) for k in ('granted_T', 'paid_T', 'released_T'))
        rows.append(dict(id=h.get('id'), owner=h.get('owner'), purpose=h.get('purpose'), granted_T=g, paid_T=p,
                         released_T=r, open_T=g - p - r))
        for k, v in (('granted_T', g), ('paid_T', p), ('released_T', r)):
            total[k] += v
    held = {r['id']: r for r in rows}
    plans = []
    for rec in memory.get('records', {}).values():
        if rec.get('kind') == 'turn' and rec.get('level') == 'M2':
            ids = [i for i in rec['data'].get('reservation_ids', []) if i in held]
            plans.append(dict(id=rec['id'], budget_T=rec['data'].get('budget_T'),
                              granted_T=sum(held[i]['granted_T'] for i in ids),
                              paid_T=sum(held[i]['paid_T'] for i in ids), deadline=rec['data'].get('deadline')))
    return dict(source='memory:holdings', seq=memory.get('seq'), holdings=rows, total=total, turn_plans=plans,
                note='这是预留额度与实付的对照，不是模型对消耗的预计。任务未结束时 open_T 不代表节余')


def deviation(d, outcomes=None, memory=None):
    fc, ac, done = forecasts(d), actuals(d, outcomes), finished(d)
    size = len(d['state'].get('sop') or []) or 1
    prob, own, enemy, supply, time, pairs, late = [], [], [], [], [], [], []
    for target in sorted(set(fc) | set(ac), key=str):
        f, a = fc.get(target), ac.get(target)
        row = dict(target=target, level=(f or {}).get('level') or level_of_target(d, target),
                   forecast=f and f['forecast'], actual=a and a['value'], actual_source=a and a['source'])
        pairs.append(row)
        if not f or not a:
            continue
        if a['n'] is not None and f['n'] is not None and f['n'] >= a['n']:
            row['excluded'] = 'forecast_after_outcome'
            late.append(target)
            continue
        if a['n'] is None:
            row['order_unverified'] = True       # 结果来自文件，无法用 journal 证明预计在先
        fv, av = f['forecast'], a['value']
        if number(fv.get('p_success')) and 0 <= fv['p_success'] <= 1 and isinstance(av.get('success'), bool):
            prob.append((float(fv['p_success']), int(av['success']), row['level']))
        for side, bucket in (('own', own), ('enemy', enemy)):
            x, y = (fv.get('loss') or {}).get(side), (av.get('loss') or {}).get(side)
            if number(x) and number(y):
                bucket.append((x, y))
        if number(fv.get('supply_T')) and number(av.get('supply_T')):
            supply.append((fv['supply_T'], av['supply_T']))
        end = av.get('finished') or done.get(target)
        if isinstance(fv.get('finish'), dict) and isinstance(end, dict):
            try:
                time.append((nodes(fv['finish'], size), nodes(end, size)))
            except (KeyError, TypeError):
                pass
    items = d['state'].get('items', {})
    windowed = [i for i in items.values() if i.get('sop')]
    accepted = sum(a['outcome'] == 'accepted' for a in d['attempts'])
    out = dict(
        probability=calibration(prob), loss=dict(own=spread(own), enemy=spread(enemy)),
        supply=dict(forecast=spread(supply), reservations=reservations(memory) if memory else None),
        time=dict(nodes=spread(time), unit='时序节点；误差为正表示比预计晚',
                  windows=dict(items=len(windowed), done=sum(i['status'] == 'done' for i in windowed),
                               expired=sum(i['status'] == 'expired' for i in windowed),
                               note='事项办理窗口内完成与过窗未完成的数量，来自调度器事项状态')),
        pairs=pairs,
        coverage=dict(accepted_proposals=accepted, with_forecast=len(fc), with_outcome=len(ac),
                      paired=sum(1 for p in pairs if p['forecast'] and p['actual'] and not p.get('excluded')),
                      forecast_after_outcome=late))
    missing = []
    if not fc:
        missing.append('决策账里没有带 forecast 的已通过提案。预计成功率、损失、补给、完成时点需由各层规划模板在 '
                       'proposal.forecast 里给出')
    if not ac:
        missing.append('没有已入账的 outcome:<目标> 事实，也没有结果文件。实际损失和补给消耗需由执行回执或节点末核对报入，'
                       '目标是否达成需独立验收给出')
    if missing:
        out['missing'] = missing
    return out
