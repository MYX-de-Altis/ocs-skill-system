"""验收条件求值。输入一条条件和一份事实快照，输出 met、unmet、unknown 及结构化证据。

不读模型的自述。事实缺失或被迷雾遮住时给 unknown，不猜。Python 3.6+，只用标准库。
"""
import hashlib
import json

MET, UNMET, UNKNOWN = 'met', 'unmet', 'unknown'
NUM_OPS = ('<', '<=', '>', '>=')
OPS = ('==', '!=', 'in', 'not_in', 'contains') + NUM_OPS


def canon(x):
    return json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def digest(x):
    """与调度器相同：规范化 JSON 的 SHA-256 前 16 位。"""
    return hashlib.sha256(canon(x).encode('utf8')).hexdigest()[:16]


def ref_of(path):
    """证据引用的写法，如 fact:hexes/B20.25/control。"""
    return 'fact:' + '/'.join(str(p) for p in path)


# 事实查询 -----------------------------------------------------------------
def lookup(facts, path):
    """返回 (known, value, why, path)。why 取 missing（快照里没有）或 hidden（快照声明不可见）。"""
    real = []
    for p in path:
        if isinstance(p, dict):
            known, v, why, _ = lookup(facts, p['ref'])
            if not known:
                return False, None, why, list(real) + ['?']
            p = v
        real.append(p)
    for u in facts.get('unknown', []):
        if real[:len(u)] == list(u):
            return False, None, 'hidden', real
    cur = facts
    for p in real:
        if isinstance(cur, dict) and str(p) in cur:
            cur = cur[str(p)]
        elif isinstance(cur, list) and isinstance(p, int) and not isinstance(p, bool) and 0 <= p < len(cur):
            cur = cur[p]
        else:
            return False, None, 'missing', real
    return True, cur, None, real


def is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def compare(op, a, b):
    """类型不合时抛 TypeError，由调用方记为 unknown。"""
    if op == '==':
        return a == b
    if op == '!=':
        return a != b
    if op in ('in', 'not_in'):
        if not isinstance(b, (list, dict, str)):
            raise TypeError('in 的右侧须是列表')
        return (a in b) == (op == 'in')
    if op == 'contains':
        if not isinstance(a, (list, dict, str)):
            raise TypeError('contains 的左侧须是列表')
        return b in a
    if op in NUM_OPS:
        if not (is_num(a) and is_num(b)):
            raise TypeError('数值比较的两侧须是数')
        return {'<': a < b, '<=': a <= b, '>': a > b, '>=': a >= b}[op]
    raise TypeError('未知比较 ' + str(op))


def operand(facts, value):
    """比较的右侧可以是字面值，也可以是 {"ref": 路径} 指向另一项事实。"""
    if isinstance(value, dict) and set(value) == {'ref'}:
        known, v, why, real = lookup(facts, value['ref'])
        return known, v, dict(ref=ref_of(real), why=why) if not known else dict(ref=ref_of(real))
    return True, value, None


# 写法糖 -------------------------------------------------------------------
def normalize(node):
    """把 control、unit、resource、event、goal 写法换成 fact 或 count。"""
    if 'control' in node:
        by = node['by']
        return dict(fact=['hexes', node['control'], 'control'], op='in' if isinstance(by, list) else '==', value=by)
    if 'unit' in node:
        if 'at' in node:
            at = node['at']
            return dict(fact=['units', node['unit'], 'hex'], op='in' if isinstance(at, list) else '==', value=at)
        return dict(fact=['units', node['unit'], node['field']], op=node.get('op', '=='), value=node.get('value'))
    if 'resource' in node:
        return dict(fact=['resources', node['holder'], node['resource']], op=node['op'], value=node['value'])
    if 'event' in node:
        return dict(count='events', where=node['event'], op=node.get('op', '>='), value=node.get('value', 1))
    if 'goal' in node:
        want = node['is']
        return dict(fact=['goals', node['goal'], 'status'], op='in' if isinstance(want, list) else '==', value=want)
    return node


# 叶子 ---------------------------------------------------------------------
def _fact(node, facts):
    op = node.get('op', '==')
    known, v, why, real = lookup(facts, node['fact'])
    ev = dict(ref=ref_of(real), op=op, known=known)
    if known:
        ev['value'] = v
    else:
        ev['why'] = why
    if op in ('exists', 'absent'):
        if known:
            return (MET if op == 'exists' else UNMET), ev
        if why == 'missing' and real and real[0] in facts.get('complete', []):
            return (UNMET if op == 'exists' else MET), ev
        return UNKNOWN, ev
    ok, want, note = operand(facts, node.get('value'))
    ev['expected'] = want if ok else None
    if note:
        ev['expected_from'] = note
    if not known or not ok:
        return UNKNOWN, ev
    try:
        return (MET if compare(op, v, want) else UNMET), ev
    except TypeError as e:
        ev['why'] = 'type: ' + str(e)
        return UNKNOWN, ev


def _match(facts, base, where):
    """True、False 或 None（有字段看不到）。"""
    unsure = False
    for field, spec in sorted(where.items()):
        path = base + (field.split('/') if isinstance(field, str) else list(field))
        known, v, _, _ = lookup(facts, path)
        op, want = ('==', spec)
        if isinstance(spec, dict) and 'op' in spec:
            op, want = spec['op'], spec.get('value')
        ok, want, _ = operand(facts, want)
        if op in ('exists', 'absent'):
            if known != (op == 'exists'):
                return False
            continue
        if not known or not ok:
            unsure = True
            continue
        try:
            if not compare(op, v, want):
                return False
        except TypeError:
            unsure = True
    return None if unsure else True


def span(op, lo, hi, v):
    """真实数量落在 [lo, hi]（hi 为 None 表示没有上界）时，比较的三值结果。"""
    inf = hi is None
    if op == '>=':
        return MET if lo >= v else UNMET if not inf and hi < v else UNKNOWN
    if op == '>':
        return MET if lo > v else UNMET if not inf and hi <= v else UNKNOWN
    if op == '<=':
        return MET if not inf and hi <= v else UNMET if lo > v else UNKNOWN
    if op == '<':
        return MET if not inf and hi < v else UNMET if lo >= v else UNKNOWN
    out = lo > v or (not inf and hi < v)
    same = not inf and lo == hi == v
    if op == '==':
        return MET if same else UNMET if out else UNKNOWN
    if op == '!=':
        return MET if out else UNMET if same else UNKNOWN
    raise TypeError('count 不支持比较 ' + str(op))


def _count(node, facts, blind):
    sec, where = node['count'], node.get('where', {})
    op, want = node.get('op', '>='), node.get('value', 1)
    coll = facts.get(sec)
    ev = dict(section=sec, where=where, op=op, expected=want)
    if not isinstance(coll, (dict, list)):
        ev['why'] = 'missing'
        return UNKNOWN, ev
    pairs = sorted(coll.items()) if isinstance(coll, dict) else list(enumerate(coll))
    hit, maybe = [], []
    for key, it in pairs:
        m = _match(facts, [sec, key], where)
        if m is not False:
            name = it.get('id', key) if isinstance(it, dict) else key
            (hit if m else maybe).append(name)
    complete = sec in facts.get('complete', []) and not blind
    ev.update(matched=hit, unsure=maybe, complete=complete, n=len(hit))
    if not is_num(want):
        ev['why'] = 'type: 数量须与数比较'
        return UNKNOWN, ev
    return span(op, len(hit), len(hit) + len(maybe) if complete else None, want), ev


# 求值 ---------------------------------------------------------------------
def evaluate(cond, facts):
    """返回 {kind, status, evidence|children, ...}。status 取 met、unmet、unknown。"""
    out = {k: cond[k] for k in ('id', 'text') if k in cond}
    blind = []
    for p in cond.get('requires', []):
        known, _, why, real = lookup(facts, p)
        if not known:
            blind.append(dict(ref=ref_of(real), why=why))
    if blind:
        out['requires_missing'] = blind
    if 'all' in cond or 'any' in cond or 'at_least' in cond:
        kind = 'all' if 'all' in cond else 'any' if 'any' in cond else 'at_least'
        kids = [evaluate(c, facts) for c in (cond['of'] if kind == 'at_least' else cond[kind])]
        m = sum(k['status'] == MET for k in kids)
        u = sum(k['status'] == UNKNOWN for k in kids)
        n = len(kids) if kind == 'all' else 1 if kind == 'any' else cond['at_least']
        st = MET if m >= n else UNMET if m + u < n else UNKNOWN
        out.update(kind=kind, status=st, children=kids)
        if kind == 'at_least':
            out['need'] = n
    elif 'not' in cond:
        kid = evaluate(cond['not'], facts)
        st = {MET: UNMET, UNMET: MET, UNKNOWN: UNKNOWN}[kid['status']]
        out.update(kind='not', status=st, children=[kid])
    elif 'informal' in cond:
        out.update(kind='informal', status=UNKNOWN, why='informal', ask=cond.get('ask', 'player'),
                   text=cond['informal'])
        return out
    else:
        core = normalize(cond)
        if 'count' in core:
            st, ev = _count(core, facts, bool(blind))
            out.update(kind='count', status=st, evidence=ev)
            return out
        if 'fact' not in core:
            raise ValueError('无法识别的条件：' + canon(cond))
        st, ev = _fact(core, facts)
        out.update(kind='fact', status=st, evidence=ev)
    if blind and out['status'] != UNKNOWN:
        out.update(status=UNKNOWN, why='requires')
    return out


def leaves(result):
    """展开成叶子列表，供汇总证据和缺口。"""
    if 'children' in result:
        return [x for c in result['children'] for x in leaves(c)]
    return [result]


def gaps(result):
    """无法判定的原因：缺哪些事实，哪些要人确认。"""
    missing, informal = [], []
    def walk(r):
        for b in r.get('requires_missing', []):
            missing.append(b['ref'])
        if 'children' in r:
            for c in r['children']:
                walk(c)
        elif r['status'] == UNKNOWN:
            if r['kind'] == 'informal':
                informal.append(r['text'])
            elif r['kind'] == 'fact':
                missing.append(r['evidence']['ref'])
                if r['evidence'].get('expected_from', {}).get('why'):
                    missing.append(r['evidence']['expected_from']['ref'])
            elif r['kind'] == 'count':
                missing.append('fact:' + r['evidence']['section'] + '/*')
    walk(result)
    return dict(missing=sorted(set(missing)), informal=informal)


def refs(result):
    """本次求值实际读到的事实引用。"""
    out = []
    for r in leaves(result):
        ev = r.get('evidence') or {}
        if ev.get('known') and 'ref' in ev:
            out.append(ev['ref'])
        for name in ev.get('matched', []):
            out.append(('event:{1}' if ev['section'] == 'events' else 'fact:{0}/{1}').format(ev['section'], name))
    return sorted(set(out))
