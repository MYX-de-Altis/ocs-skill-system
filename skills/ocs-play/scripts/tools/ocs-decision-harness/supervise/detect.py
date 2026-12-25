"""监督检测器。Python 3.6+。输入输出都是 JSON 对象，不保存状态，不调用模型。

每个检测器返回若干“发现”：
  {kind, id, verdict, category, to, text, detail, covered_by?, wake?}
verdict 取 continue（只记录）、wait、takeover、escalate、blocked；category 对应 authority.json 的键，
to 是有权改这项约束的一方（self、issuer、层级、计划键、player 或对手）。
"""
import cond
import delegation as dg

EPS = 1e-9


def node(c):
    return (c['turn'], c['sop'])


def context(p):
    """把调度器给的监督输入整理成检测器使用的上下文。"""
    d = p.get('delegation') or {}
    item = p.get('item') or {}
    receipt = p.get('receipt') or {}
    pending = p.get('pending')
    clock = p.get('clock') or {}
    track = [t for t in item.get('track') or [] if isinstance(t, dict)]
    side = p.get('side')
    owner = 'none'
    if isinstance(pending, dict) and pending.get('actor'):
        owner = 'self' if pending['actor'] == side else 'other'
    window = 'none'
    w = d.get('window') or {}
    if 'turn' in clock and 'sop' in clock and w:
        window = 'inside'
        if w.get('from') and node(clock) < node(w['from']):
            window = 'before'
        if w.get('to') and node(clock) > node(w['to']):
            window = 'after'
    ctx = dict(phase=p.get('phase'), facts=dict(p.get('facts') or {}), events=list(receipt.get('events') or []),
               receipt=receipt, pending=pending, clock=clock, side=side, plans=p.get('plans') or {},
               snapshot=p.get('snapshot'), item=item, track=track, spent=dict(item.get('spent') or {}),
               batch=p.get('batch'), delegation=d, seen_stops=item.get('seen_stops') or [],
               failed=item.get('failed') or [], point=p.get('point'))
    # 执行次数从最近一次接收委托算起；用量按事项累计
    since = max([i for i, t in enumerate(track) if t.get('kind') == 'accept'] or [-1])
    ctx['derived'] = dict(more=bool(receipt.get('more')), pending_owner=owner, window=window,
                          executions=sum(t.get('kind') == 'execute' for t in track[since + 1:]))
    ctx['metrics'] = metrics(d, ctx)
    return ctx


def owner(category, explicit, d, table=None):
    """约束的主人。条目自带 owner 优先，其次委托的 authority，最后公共权限表。"""
    if explicit:
        return explicit
    if category in (d.get('authority') or {}):
        return d['authority'][category]
    table = table or dg.authority()
    return table['owners'].get(category, {}).get('owner', 'issuer')


def finding(kind, id_, verdict, category, to, text, detail=None, **more):
    out = dict(kind=kind, id=id_, verdict=verdict, category=category, to=to, text=text, detail=detail or {})
    out.update({k: v for k, v in more.items() if v is not None})
    return out


# 08.07 进度指标 ---------------------------------------------------------
def metrics(d, ctx):
    """各指标当前的值。读不到为 None。"""
    out = {}
    base = dict(ctx, metrics={})
    for m in d.get('progress') or []:
        src = m.get('source') or {}
        if 'fact' in src:
            out[m['id']] = ctx['facts'].get(src['fact'])
        elif 'count_events' in src:
            p = src['count_events']
            seen = [e for t in ctx['track'] for e in t.get('events') or []]
            out[m['id']] = sum(str(e).startswith(p) for e in seen)
        elif 'cond' in src:
            got = cond.holds(src['cond'], base)
            out[m['id']] = None if got is None else int(got)
        else:
            out[m['id']] = None
    return out


def moved(m, prev, cur):
    """一个指标从 prev 到 cur：1 有进展，-1 退步，0 没变，None 未知。"""
    if m['kind'] == 'reach':
        if cur is None:
            return None
        if cur == m.get('target'):
            return 1
        return -1 if prev is not None and prev == m.get('target') else 0 if prev is not None else None
    if not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in (prev, cur)):
        return None
    step = max(m.get('min_step', 0), EPS)
    delta = cur - prev if m['kind'] == 'up' else prev - cur
    return 1 if delta >= step - EPS else -1 if -delta >= step - EPS else 0


def reached(m, value):
    """指标是否已达到 target。没有 target 或读不到为 None。"""
    if 'target' not in m or value is None:
        return None
    if m['kind'] == 'reach':
        return value == m['target']
    try:
        return value >= m['target'] if m['kind'] == 'up' else value <= m['target']
    except TypeError:
        return None


# 08.02 授权单位清单、08.05 连续执行范围 --------------------------------------
def scope(d, ctx):
    """下一批是否仍在允许连续执行的范围内。只在有待执行批次时判。"""
    out = []
    s = d.get('scope') or {}
    if ctx['batch'] is None:
        return out
    own = dg.asset_ids(d)
    acts = dg.actions(ctx['batch'], dg.fields(d))
    unknown = [n for n, a in enumerate(acts) if a['action'] is None]
    if unknown and s.get('unknown_action', 'stop') == 'stop':
        out.append(finding('scope', 'unknown_action', 'takeover', 'method', 'self',
                           '批次里有认不出动作名的条目，不能判断是否在授权范围内', dict(index=unknown)))
    if s.get('actions') is not None:
        bad = sorted({a['action'] for a in acts if a['action'] is not None and a['action'] not in s['actions']})
        if bad:
            out.append(finding('scope', 'action', 'takeover', 'method', 'self',
                               '动作不在允许连续执行的范围内：' + '、'.join(bad), dict(actions=bad, allowed=s['actions'])))
    if s.get('areas') is not None:
        bad = sorted({x for a in acts for x in a['areas'] if x not in s['areas']})
        if bad:
            out.append(finding('scope', 'area', 'takeover', 'method', 'self',
                               '涉及授权区域之外的格：' + '、'.join(bad), dict(areas=bad)))
    extra = sorted({u for a in acts for u in a['units'] if u not in own})
    if extra:
        out.append(finding('asset', 'unauthorised', 'escalate', 'assets', owner('assets', None, d),
                           '动用了授权清单之外的资产：' + '、'.join(extra), dict(units=extra)))
    return out


# 08.04 保护条件 ---------------------------------------------------------
def protect(d, ctx):
    out = []
    acts = dg.actions(ctx['batch'], dg.fields(d)) if ctx['batch'] is not None else []
    for p in d.get('protect') or []:
        to = owner('protect', p.get('owner'), d)
        verdict = p.get('on_breach', 'escalate')
        text = p.get('text') or p['id']
        fb = p.get('forbid') or {}
        hit = dict(units=sorted({u for a in acts for u in a['units'] if u in (fb.get('units') or [])}),
                   actions=sorted({a['action'] for a in acts if a['action'] in (fb.get('actions') or [])}),
                   areas=sorted({x for a in acts for x in a['areas'] if x in (fb.get('areas') or [])}))
        if any(hit.values()):
            out.append(finding('protect', p['id'], verdict, 'protect', to, '下一批会触碰保护条件：' + text,
                               {k: v for k, v in hit.items() if v}))
        if 'keep' in p:
            got = cond.holds(p['keep'], ctx)
            if got is False:
                out.append(finding('protect', p['id'], verdict, 'protect', to, '保护条件已不成立：' + text,
                                   dict(actual=cond.actual(p['keep'], ctx))))
            elif got is None:
                out.append(unknown('protect', p['id'], '保护条件证据不足：' + text, p['keep'], ctx))
    return out


def unknown(kind, id_, text, c, ctx):
    """证据不足：有待执行批次时先等事实补齐，不当作成立。执行后只记录。"""
    names = sorted(cond.names(c))
    if ctx['batch'] is not None and names:
        return finding(kind, id_, 'wait', 'evidence', 'self', text, dict(missing=names), wake=dict(facts=names),
                       unknown=True)
    if ctx['batch'] is not None:
        return finding(kind, id_, 'blocked', 'evidence', 'self', text, {}, unknown=True)
    return finding(kind, id_, 'continue', 'evidence', 'self', text, dict(missing=names), unknown=True)


# 08.03 委托额度、08.10 剩余预算 -------------------------------------------
def budget(d, ctx):
    """返回 (rows, findings)。rows 每项额度一行：used、max、remaining、reserve、next、state。"""
    rows, out = [], []
    acts = dg.actions(ctx['batch'], dg.fields(d)) if ctx['batch'] is not None else []
    pending = ctx['batch'] is not None
    for lim in d.get('limits') or []:
        src = lim.get('source')
        if src:
            v = ctx['facts'].get(src['fact'])
            ok = isinstance(v, (int, float)) and not isinstance(v, bool)
            used = None if not ok else v if src.get('mode', 'used') == 'used' else src['baseline'] - v
        else:
            used = ctx['spent'].get(lim['id'], 0)
        nxt = sum(a['cost'].get(lim['id'], 0) for a in acts)
        reserve = lim.get('reserve', 0)
        row = dict(id=lim['id'], unit=lim.get('unit'), max=lim['max'], reserve=reserve, used=used, next=nxt,
                   remaining=None if used is None else lim['max'] - used)
        if used is None:
            row['state'] = 'unknown'
        elif used > lim['max'] + EPS:
            row['state'] = 'over'
        elif pending and nxt > row['remaining'] + EPS:
            row['state'] = 'short'
        elif row['remaining'] - nxt < reserve - EPS:
            row['state'] = 'reserve'
        elif row['remaining'] <= EPS:
            row['state'] = 'exhausted'
        elif lim.get('warn') and lim['max'] and used / lim['max'] >= lim['warn'] - EPS:
            row['state'] = 'warn'
        else:
            row['state'] = 'ok'
        rows.append(row)
        to = owner('limits', lim.get('owner'), d)
        label = '{}{}'.format(lim['id'], '（' + lim['unit'] + '）' if lim.get('unit') else '')
        if row['state'] == 'over':
            out.append(finding('budget', lim['id'], 'escalate', 'limits', to,
                               '{} 已用 {}，超出上限 {}'.format(label, used, lim['max']), row))
        elif row['state'] == 'short':
            out.append(finding('budget', lim['id'], 'escalate', 'limits', to,
                               '{} 余 {}，下一批需要 {}'.format(label, row['remaining'], nxt), row))
        elif row['state'] == 'reserve':
            out.append(finding('budget', lim['id'], 'escalate', 'limits', to,
                               '{} 执行后余量低于最低预留 {}'.format(label, reserve), row))
        elif row['state'] == 'unknown':
            c = dict(fact=src['fact'], op='exists')
            f = unknown('budget', lim['id'], label + ' 的用量读不到', c, ctx)
            if f['verdict'] == 'wait' and ctx['facts'].get(src['fact']) is not None:
                f.update(verdict='blocked', text=label + ' 的用量不是数值')
                f.pop('wake', None)
            out.append(f)
        elif row['state'] in ('exhausted', 'warn'):
            out.append(finding('budget', lim['id'], 'continue', 'limits', to,
                               '{} 已用 {} / {}'.format(label, used, lim['max']), row))
    cap = (d.get('scope') or {}).get('max_batches')
    if cap is not None:
        done = ctx['derived']['executions']
        row = dict(id='batches', unit='批', max=cap, reserve=0, used=done, next=1 if pending else 0,
                   remaining=cap - done, state='ok')
        if pending and done >= cap:
            row['state'] = 'short'
            out.append(finding('budget', 'batches', 'escalate', 'limits', owner('limits', None, d),
                               '已连续执行 {} 批，达到上限 {}'.format(done, cap), row))
        elif done >= cap:
            row['state'] = 'exhausted'
        rows.append(row)
    w = (d.get('window') or {}).get('to')
    clock = ctx['clock']
    if w and 'turn' in clock and clock['turn'] == w['turn']:
        left = w['sop'] - clock['sop']
        rows.append(dict(id='window', unit='节点', max=None, reserve=0, used=None, next=0, remaining=left,
                         state='ok' if left > 0 else 'exhausted' if left == 0 else 'over'))
    return rows, out


# 08.11 前提有效性 -------------------------------------------------------
def premises(d, ctx):
    out = []
    for p in d.get('premises') or []:
        got = cond.holds(p['check'], ctx)
        text = p.get('text') or p['id']
        if got is False:
            out.append(finding('premise', p['id'], p.get('on_fail', 'escalate'), 'premise',
                               owner('premise', p.get('owner'), d), '前提已不成立：' + text,
                               dict(actual=cond.actual(p['check'], ctx)),
                               wake=dict(facts=sorted(cond.names(p['check']))) if p.get('on_fail') == 'wait' else None))
        elif got is None:
            out.append(unknown('premise', p['id'], '前提证据不足：' + text, p['check'], ctx))
    for key, version in sorted((d.get('plans') or {}).items()):
        plan = ctx['plans'].get(key)
        if not plan:
            out.append(finding('premise', 'plan:' + key, 'blocked', 'premise', key, '所依据的上级计划 ' + key + ' 不存在', {}))
        elif plan.get('status') not in ('valid', 'waived'):
            out.append(finding('premise', 'plan:' + key, 'wait', 'premise', key,
                               '上级计划 {} 正在重定（{}），等它发布'.format(key, plan.get('status')),
                               dict(status=plan.get('status')), wake=dict(events=['plan:' + key + '@*'])))
        elif plan.get('version') != version:
            # 仅版本号变化不构成重算的理由：有没有影响由上面的各条前提判定
            out.append(finding('premise', 'plan:' + key, 'continue', 'premise', key,
                               '上级计划 {} 已从第 {} 版变为第 {} 版，各项前提仍按当前事实核对'.format(
                                   key, version, plan.get('version')),
                               dict(was=version, now=plan.get('version'))))
    return out


# 08.06 中止事件 ---------------------------------------------------------
def stops(d, ctx, table=None):
    table = table or dg.stop_table()
    st = d.get('stops') or {}
    use, skip = st.get('use', ['*']), set(st.get('skip') or [])
    rows = [e for e in table['events'] if ('*' in use or e['id'] in use) and e['id'] not in skip]
    rows += list(st.get('extra') or [])
    out = []
    seen = [list(x) for x in ctx['seen_stops']]
    for e in rows:
        if e.get('native') or (e.get('phase') and ctx['phase'] not in e['phase']):
            continue
        if cond.holds(e['when'], ctx) is not True:
            continue
        basis = stop_basis(e, ctx)
        if [e['id'], basis] in seen:
            continue
        to = e.get('to', 'self')
        wake = dict(e['wake']) if e.get('wake') else None
        if wake and wake.get('after') == 'window.from':
            wake['after'] = (d.get('window') or {}).get('from')
        out.append(finding('stop', e['id'], e['verdict'], 'stop', to, e.get('text') or e['id'],
                           dict(actual=cond.actual(e['when'], ctx), basis=e.get('basis')), wake=wake,
                           fired=[e['id'], basis]))
    return out


def stop_basis(e, ctx):
    """同一事件在同样的取值下只触发一次。读回执或待决的条件按盘面区分。"""
    local = _uses_path(e['when'])
    return dg.digest([e['id'], cond.actual(e['when'], ctx), ctx['snapshot'] if local else None])


def _uses_path(c):
    if not isinstance(c, dict):
        return False
    if 'path' in c or 'event' in c:
        return True
    return any(_uses_path(x) for x in (c.get('all') or []) + (c.get('any') or []) +
               ([c['not']] if 'not' in c else []))


# 08.08 执行偏差 ---------------------------------------------------------
SEVERITY = dict(info='continue', replan='takeover', stop='escalate')


def deviation(d, ctx):
    """预计状态与实际状态的差异。只在执行之后判。读不到实际值时单列为证据不足，不算符合。"""
    out = []
    if ctx['phase'] != 'after':
        return out
    n = ctx['derived']['executions']
    for e in d.get('expect') or []:
        if n < e.get('after', 1):
            continue
        got = cond.holds(e['check'], ctx)
        sev = e.get('severity', 'replan')
        text = e.get('text') or e['id']
        if got is False:
            cat = 'method' if sev != 'stop' else 'objective'
            out.append(finding('deviation', e['id'], SEVERITY[sev], cat, owner(cat, e.get('owner'), d),
                               '实际与预计不符：' + text,
                               dict(expected=e['check'], actual=cond.actual(e['check'], ctx), after=n),
                               covered_by=e.get('covered_by')))
        elif got is None:
            out.append(finding('deviation', e['id'], 'continue', 'evidence', 'self', '无法核对预计状态：' + text,
                               dict(missing=sorted(cond.names(e['check']))), unknown=True))
    for m in d.get('progress') or []:
        due = [x for x in m.get('expect') or [] if x['after'] <= n]
        if not due:
            continue
        x = max(due, key=lambda x: x['after'])
        cur = ctx['metrics'].get(m['id'])
        sev = x.get('severity', 'replan')
        if cur is None:
            out.append(finding('deviation', 'metric:' + m['id'], 'continue', 'evidence', 'self',
                               '指标 {} 读不到，无法与预计值比较'.format(m['id']), {}, unknown=True))
            continue
        try:
            ok = cur == x['value'] if m['kind'] == 'reach' else \
                cur >= x['value'] if m['kind'] == 'up' else cur <= x['value']
            delta = None if m['kind'] == 'reach' else cur - x['value']
        except TypeError:
            ok, delta = False, None
        if not ok:
            cat = 'method' if sev != 'stop' else 'objective'
            out.append(finding('deviation', 'metric:' + m['id'], SEVERITY[sev], cat, owner(cat, None, d),
                               '指标 {} 第 {} 次执行后应为 {}，实际 {}'.format(m['id'], x['after'], x['value'], cur),
                               dict(expected=x['value'], actual=cur, delta=delta, after=n),
                               covered_by=x.get('covered_by')))
    return out


# 08.09 任务停滞 ---------------------------------------------------------
def stall(d, ctx):
    """停滞和无效执行。依据是调度器保存的执行轨迹：每次执行的批次指纹、起止盘面、事件和指标值。"""
    out = []
    if ctx['phase'] != 'after':
        return out
    cfg = d.get('stall') or {}
    max_idle, max_repeat = cfg.get('max_idle', 2), cfg.get('max_repeat', 1)
    defs = d.get('progress') or []
    seq = []
    for t in ctx['track']:
        if t.get('kind') in ('accept', 'execute'):
            seq.append(dict(t))
    if not seq or seq[-1].get('kind') != 'execute':
        return out
    seq[-1]['metrics'] = ctx['metrics']
    execs = [t for t in seq if t['kind'] == 'execute']
    last = execs[-1]
    detail = dict(executions=len(execs))
    if last.get('start') is not None and last.get('start') == last.get('snapshot') and not last.get('events'):
        out.append(finding('stall', 'noop', 'takeover', 'method', 'self',
                           '执行确认了，但盘面没有变化，也没有入账事件', dict(detail, snapshot=last.get('snapshot'))))
    earlier = [t.get('snapshot') for t in seq[:-1]] + [t.get('start') for t in execs[:-1]]
    if last.get('snapshot') is not None and last.get('start') != last.get('snapshot') \
            and last['snapshot'] in earlier:
        out.append(finding('stall', 'cycle', 'takeover', 'method', 'self', '盘面回到了本委托执行中出现过的状态',
                           dict(detail, snapshot=last['snapshot'])))
    # 逐次执行的进展：1 有进展，0 没有，None 判断不了
    steps = []
    for i, t in enumerate(seq):
        if t['kind'] != 'execute':
            continue
        prev = seq[i - 1].get('metrics') if i else None
        cur = t.get('metrics')
        if not defs or prev is None or cur is None:
            steps.append((None, []))
            continue
        marks = [moved(m, prev.get(m['id']), cur.get(m['id'])) for m in defs]
        back = [m['id'] for m, k in zip(defs, marks) if k == -1]
        steps.append((1 if 1 in marks else 0 if 0 in marks or -1 in marks else None, back))
    idle = 0
    for mark, _ in reversed(steps):
        if mark != 0:
            break
        idle += 1
    if steps[-1][1]:
        out.append(finding('stall', 'regress', 'continue', 'method', 'self',
                           '指标退步：' + '、'.join(steps[-1][1]), dict(detail, metrics=steps[-1][1])))
    if idle >= max_idle:
        out.append(finding('stall', 'no_progress', 'takeover', 'method', 'self',
                           '连续 {} 次执行没有任何指标进展'.format(idle),
                           dict(detail, idle=idle, max_idle=max_idle, metrics=ctx['metrics'])))
    repeat = 1
    for t, (mark, _) in zip(reversed(execs[:-1]), reversed(steps[:-1])):
        if t.get('batch') != last.get('batch'):
            break
        repeat += 1
    if repeat > max_repeat and steps[-1][0] != 1:
        out.append(finding('stall', 'repeat_batch', 'takeover', 'method', 'self',
                           '同一批次已连续执行 {} 次而没有进展'.format(repeat),
                           dict(detail, repeat=repeat, max_repeat=max_repeat, batch=last.get('batch'))))
    if steps[-1][0] is None and defs:
        out.append(finding('stall', 'unknown', 'continue', 'evidence', 'self',
                           '指标读不到或没有上一次的值，这次执行有没有进展无法判断', detail, unknown=True))
    # 收回过一次仍然停滞：打法层面的修正已经试过，交给下达任务的上级
    before = [f for f in ctx['failed'] if any(str(r).startswith('stall:') for r in f.get('findings') or [])]
    if before:
        for f in out:
            if f['verdict'] == 'takeover':
                f.update(verdict='escalate', category='objective', to=owner('objective', None, d),
                         text=f['text'] + '；此前已因停滞收回过 {} 次'.format(len(before)))
    return out


def objective(d, ctx):
    """目标判据已全部成立：停手交还，不再执行剩下的批次。是否算任务成功由验收模块判定。"""
    crit = (d.get('objective') or {}).get('criteria') or []
    if not crit or ctx['batch'] is None:
        return []
    got = [cond.holds(c, ctx) for c in crit]
    if all(g is True for g in got):
        return [finding('objective', 'criteria_met', 'takeover', 'method', 'self',
                        '目标判据已全部成立，剩余批次不再执行，交本层确认收尾', dict(criteria=len(crit)))]
    return []
