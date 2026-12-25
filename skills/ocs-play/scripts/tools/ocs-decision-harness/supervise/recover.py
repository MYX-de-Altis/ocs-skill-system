"""收回执行权之后：找仍有效的预案、定最小裁决层、挡住无依据的重复委托。Python 3.6+。"""
import cond
import delegation as dg
import detect


# 08.15 有效预案检索 ------------------------------------------------------
def contingencies(d, ctx, findings=()):
    """逐个核对委托里随案核定的预案。返回 {rows, chosen}。

    预案可用的条件：被触发（when 成立，或某项偏差的 covered_by 指到它）、requires 全部成立、
    没有超过使用次数、这一批此前没有被拒绝或收回、仍在授权清单、范围、保护条件和额度之内。
    证据不足按不可用处理。
    """
    wanted = {f['covered_by'] for f in findings if f.get('covered_by')}
    f = dg.fields(d)
    failed = {dg.substance(x['batch'], f) for x in ctx.get('failed') or [] if x.get('batch') is not None}
    used = {}
    for t in ctx.get('track') or []:
        if t.get('contingency'):
            used[t['contingency']] = used.get(t['contingency'], 0) + 1
    rows = []
    order = sorted(enumerate(d.get('contingencies') or []), key=lambda x: (-x[1].get('priority', 0), x[0]))
    for _, c in order:
        why = []
        trig = cond.holds(c['when'], ctx) if 'when' in c else False
        triggered = c['id'] in wanted or trig is True
        if not triggered:
            why.append('触发条件证据不足' if trig is None else '没有被触发')
        for n, r in enumerate(c.get('requires') or []):
            got = cond.holds(r, ctx)
            if got is not True:
                why.append('第 {} 项条件{}'.format(n + 1, '证据不足' if got is None else '不成立'))
        if used.get(c['id'], 0) >= c.get('max_uses', 1):
            why.append('已用过 {} 次'.format(used[c['id']]))
        if dg.substance(c['batch'], f) in failed:
            why.append('这一批此前已被拒绝或收回')
        trial = dict(ctx, batch=c['batch'])
        static = detect.scope(d, trial) + detect.protect(d, trial) + detect.budget(d, trial)[1]
        why += [x['text'] for x in static if x['verdict'] != 'continue']
        row = dict(id=c['id'], text=c.get('text', ''), triggered=triggered, valid=not why, why=why)
        if not why:
            row['batch'] = c['batch']
        rows.append(row)
    chosen = next((r for r in rows if r['valid']), None)
    return dict(rows=rows, chosen=chosen and chosen['id'])


# 08.16 最小裁决层 --------------------------------------------------------
def level_of(key):
    return str(key).split(':')[0]


def resolve(raw, d, ctx, rank):
    """把 self、issuer、层级名换成调度器里的对象键。"""
    self_key = '{}:{}'.format(d['level'], d['item'])
    if raw == 'self':
        return self_key
    if raw == 'issuer':
        return d['issuer']
    if raw in rank:
        if rank.index(raw) >= rank.index(d['level']):
            return self_key
        if level_of(d['issuer']) == raw:
            return d['issuer']
        if raw == 'L3' and d.get('direction'):
            return 'L3:' + d['direction']
        keys = sorted(k for k in ctx.get('plans') or {} if level_of(k) == raw)
        return keys[0] if len(keys) == 1 else raw
    return raw


def min_level(findings, d, ctx, table=None):
    """需要重新决定时，应当叫到的最低一层。

    每项发现指向“有权改这项约束的最低一方”。要同时处理全部发现，取其中范围最广的一层；
    中间各层不逐级询问。涉及玩家或对手的，直接交对应有权方，本方任何层级都不能代答。
    """
    table = table or dg.authority()
    rank = table['rank']
    self_key = '{}:{}'.format(d['level'], d['item'])
    rows = []
    for f in findings:
        if f['verdict'] not in ('takeover', 'escalate'):
            continue
        raw = f.get('to') or detect.owner(f['category'], None, d, table)
        rows.append(dict(finding='{}:{}'.format(f['kind'], f['id']), category=f['category'], owner=raw,
                         target=resolve(raw, d, ctx, rank)))
    if not rows:
        return dict(target=None, level=None, self=False, why=[], skipped=[], parties=[])
    parties = sorted({r['target'] for r in rows if level_of(r['target']) not in rank})
    if parties:
        target = 'player' if 'player' in parties else parties[0]
        return dict(target=target, level=None, self=False, why=rows, skipped=[], parties=parties)
    top = min(rows, key=lambda r: rank.index(level_of(r['target'])))['target']
    lo, hi = rank.index(level_of(self_key)), rank.index(level_of(top))
    return dict(target=top, level=level_of(top), self=top == self_key, why=rows,
                skipped=rank[hi + 1:lo], parties=[])


# 08.17 失败委托去重 ------------------------------------------------------
def dedup(d, batch, failed, facts=None, evidence=()):
    """这一批是否与此前被拒绝或被收回的某一批实质相同，且之后没有新依据。

    实质相同：去掉编号、备注等键（scope.fields.ignore）后内容一致。只换措辞、换编号不算不同。
    新依据只认两种：失败时记下的相关事实的值变了；上级或玩家对相应上报作了答复（ruling:*）。
    """
    f = dg.fields(d or {})
    facts = facts or {}
    sig = dg.substance(batch, f)
    out = dict(duplicate=False, allow=True, signature=sig, of=None, changed={}, rulings=[], text='')
    for n, x in enumerate(failed or []):
        if x.get('batch') is None or dg.substance(x['batch'], f) != sig:
            continue
        changed = {k: [old, facts.get(k)] for k, old in sorted((x.get('facts') or {}).items())
                   if facts.get(k) != old}
        rulings = [e for e in evidence if str(e).startswith('ruling:') and e not in (x.get('evidence') or [])]
        out.update(duplicate=True, of=n, changed=changed, rulings=rulings, allow=bool(changed or rulings),
                   failed=dict(at=x.get('at'), status=x.get('status'), findings=x.get('findings') or []))
        if out['allow']:
            out['text'] = '与第 {} 条失败记录相同，但之后有新依据，可以重新委托'.format(n + 1)
        else:
            out['text'] = '这一批此前已被{}（{}），之后相关事实没有变化，也没有新的答复'.format(
                '执行器拒绝' if x.get('status') == 'rejected' else '监督收回',
                '、'.join(x.get('findings') or []) or x.get('at') or '原因未记')
            return out
    return out
