"""条件求值。Python 3.6+。

条件是数据，形如 {"fact":"route","op":"eq","value":"open"}，可用 all、any、not 组合。
结果三值：True 成立，False 不成立，None 证据不足。事实缺失或为 null 是证据不足，不当作成立。
"""
OPS = ('eq', 'ne', 'lt', 'le', 'gt', 'ge', 'in', 'not_in', 'truthy', 'falsy', 'exists', 'missing')
KEYS = ('fact', 'metric', 'path', 'event', 'all', 'any', 'not')
MISSING = object()


def need(ok, why):
    if not ok:
        raise ValueError(why)


def check(c, where='条件'):
    """结构检查，不合格抛 ValueError。"""
    need(isinstance(c, dict) and c, where + '须为非空对象')
    kinds = [k for k in KEYS if k in c]
    need(len(kinds) == 1, where + '须恰有 fact、metric、path、event、all、any、not 之一')
    k = kinds[0]
    if k in ('all', 'any'):
        need(isinstance(c[k], list) and c[k] and set(c) == {k}, where + ' 的 ' + k + ' 须为非空列表')
        for n, sub in enumerate(c[k]):
            check(sub, '{}.{}[{}]'.format(where, k, n))
    elif k == 'not':
        need(set(c) == {'not'}, where + ' 的 not 不带其他键')
        check(c['not'], where + '.not')
    elif k == 'event':
        need(isinstance(c['event'], str) and c['event'] and set(c) == {'event'}, where + ' 的 event 须为字符串')
    else:
        need(isinstance(c[k], str) and c[k], where + ' 的 ' + k + ' 须为字符串')
        need(set(c) <= {k, 'op', 'value'}, where + ' 有多余的键')
        op = c.get('op', 'truthy')
        need(op in OPS, where + ' 的 op 取 ' + '、'.join(OPS))
        valued = op not in ('truthy', 'falsy', 'exists', 'missing')
        need(('value' in c) == valued, where + (' 缺 value' if valued else ' 不需要 value'))
        if op in ('in', 'not_in'):
            need(isinstance(c['value'], list), where + ' 的 value 须为列表')
    return c


def names(c):
    """条件引用的事实名。用于写唤醒条件。"""
    if not isinstance(c, dict):
        return set()
    if 'fact' in c:
        return {c['fact']}
    out = set()
    for sub in (c.get('all') or []) + (c.get('any') or []) + ([c['not']] if 'not' in c else []):
        out |= names(sub)
    return out


def lookup(c, ctx):
    if 'fact' in c:
        v = (ctx.get('facts') or {}).get(c['fact'], MISSING)
        return MISSING if v is None else v  # 值为 null 的事实等同于没有
    if 'metric' in c:
        v = (ctx.get('metrics') or {}).get(c['metric'], MISSING)
        return MISSING if v is None else v
    cur = ctx
    for part in c['path'].split('.'):
        if not isinstance(cur, dict) or part not in cur:
            return MISSING
        cur = cur[part]
    return cur


def holds(c, ctx):
    """True、False 或 None（证据不足）。"""
    if 'all' in c:
        got = [holds(x, ctx) for x in c['all']]
        return False if False in got else None if None in got else True
    if 'any' in c:
        got = [holds(x, ctx) for x in c['any']]
        return True if True in got else None if None in got else False
    if 'not' in c:
        got = holds(c['not'], ctx)
        return None if got is None else not got
    if 'event' in c:
        p = c['event']
        return any(e == p or (p.endswith('*') and str(e).startswith(p[:-1])) for e in ctx.get('events') or [])
    v, op, want = lookup(c, ctx), c.get('op', 'truthy'), c.get('value')
    if op == 'exists':
        return v is not MISSING
    if op == 'missing':
        return v is MISSING
    if v is MISSING:
        return None
    try:
        if op == 'truthy':
            return bool(v)
        if op == 'falsy':
            return not v
        if op == 'eq':
            return v == want
        if op == 'ne':
            return v != want
        if op == 'in':
            return v in want
        if op == 'not_in':
            return v not in want
        if isinstance(v, bool) or isinstance(want, bool) or v is None or want is None:
            return None
        return dict(lt=v < want, le=v <= want, gt=v > want, ge=v >= want)[op]
    except TypeError:
        return None


def actual(c, ctx):
    """叶子条件读到的实际值，供回报使用。组合条件返回各叶子的值。"""
    if 'event' in c:
        return holds(c, ctx)
    for k in ('all', 'any'):
        if k in c:
            return [actual(x, ctx) for x in c[k]]
    if 'not' in c:
        return actual(c['not'], ctx)
    v = lookup(c, ctx)
    return None if v is MISSING else v
