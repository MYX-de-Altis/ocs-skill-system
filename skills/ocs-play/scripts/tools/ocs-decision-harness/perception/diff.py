"""04.17 盘面差异提取器 / 04.18 触发条件匹配器。

差异只陈述两份快照之间变了什么，不推断是谁的决定。事实（facts）是有名字的标量，
名字和取值方式由调用方在触发表里声明；输出的 report 可直接并入调度器的报回
（loop/README.md 的 facts、invalidate、events），由调度器按 watch 和 wake 判断是否有新依据。
"""
from . import base, weather
from .base import PerceptionError, need

UNITS = ('ground', 'air', 'supply', 'transport')


def _place(p):
    return dict(map=p['map'], hex=p['hex'], x=p['x'], y=p['y'])


def _roles(pack):
    c = (pack.get('calendar') if pack else None) or {}
    dead = {m for maps in c.get('holding', {}).get('dead', {}).values() for m in maps}
    main = pack.meta['maps']['main'] if pack else None
    return main, dead


def _hexes(snap, main):
    out = {}
    for p in snap['pieces']:
        if p['map'] == main and p['hex']:
            out.setdefault(p['hex'], []).append(p)
    return out


def holder(pieces, sides):
    """一格的占据方：只看带阵营的地面算子。两方都有为 mixed，都没有为 None。"""
    got = sorted({p['side'] for p in pieces if p['category'] == 'ground' and p['side'] in sides})
    return got[0] if len(got) == 1 else 'mixed' if got else None


def compare(a, b, pack=None):
    """两份快照的结构化差异。a 为较早的一份。"""
    need(a['schema'] == b['schema'] == 'ocs-perception/snapshot/1', 'bad_request', '须给两份快照')
    need((a['module'] or {}).get('name') == (b['module'] or {}).get('name'), 'bad_request', '两份存档不是同一个模组')
    need(a.get('viewer') == b.get('viewer'), 'bad_request', '两份快照的视角不同')
    main, dead = _roles(pack)
    sides = pack.sides if pack else []
    pa, pb = {p['id']: p for p in a['pieces']}, {p['id']: p for p in b['pieces']}
    moved, state, restacked, events = [], [], 0, []
    touched = set()
    for i in sorted(set(pa) & set(pb)):
        x, y = pa[i], pb[i]
        ident = dict(id=i, name=y['name'], side=y['side'], category=y['category'])
        if (x['map'], x['x'], x['y']) != (y['map'], y['x'], y['y']):
            moved.append(dict(ident, **{'from': _place(x), 'to': _place(y)}))
            touched.update(h for h in (x['hex'], y['hex']) if h)
            if y['map'] in dead and x['map'] not in dead:
                events.append(dict(ident, event='eliminated', **{'from': _place(x)}))
            elif main and y['map'] == main and x['map'] != main:
                events.append(dict(ident, event='returned' if x['map'] in dead else 'entered', to=_place(y), origin=x['map']))
            elif main and x['map'] == main and y['map'] != main:
                events.append(dict(ident, event='left_map', **{'from': _place(x), 'to': _place(y)}))
        elif (x['stack'], x['stack_index']) != (y['stack'], y['stack_index']):
            restacked += 1
        fields = {}
        for k in sorted(set(x['state']) | set(y['state'])):
            if x['state'].get(k) != y['state'].get(k):
                fields[k] = [x['state'].get(k), y['state'].get(k)]
        for k in sorted(set(x['layers']) | set(y['layers'])):
            if x['layers'].get(k) != y['layers'].get(k) and k:
                fields.setdefault('layer:' + k, [x['layers'].get(k), y['layers'].get(k)])
        if x['visibility'] != y['visibility']:
            fields['visibility'] = [x['visibility'], y['visibility']]
        if fields:
            state.append(dict(ident, hex=y['hex'], changes=fields))
            if y['hex']:
                touched.add(y['hex'])
    added = [dict(id=i, name=pb[i]['name'], side=pb[i]['side'], category=pb[i]['category'], at=_place(pb[i]))
             for i in sorted(set(pb) - set(pa))]
    removed = [dict(id=i, name=pa[i]['name'], side=pa[i]['side'], category=pa[i]['category'], at=_place(pa[i]))
               for i in sorted(set(pa) - set(pb))]
    touched.update(r['at']['hex'] for r in added + removed if r['at']['hex'])
    ha, hb = _hexes(a, main), _hexes(b, main)
    hexes = {}
    for h in sorted(touched):
        row = {}
        for label, src in (('before', ha), ('after', hb)):
            ps = src.get(h, [])
            row[label] = dict(holder=holder(ps, sides), units=sorted(p['id'] for p in ps if p['category'] in UNITS),
                              markers=sorted(p['name'] for p in ps if p['category'] not in UNITS and p['name']))
        row['holder_changed'] = row['before']['holder'] != row['after']['holder']
        hexes[h] = row
    supply = {}
    for s in sides:
        row = []
        for snap in (a, b):
            row.append(sum((p['state'].get('T') or 0) for p in snap['pieces']
                           if p['map'] == main and p['side'] == s and p['category'] in ('supply', 'transport')))
        supply[s] = dict(before_T=row[0], after_T=row[1], delta_T=row[1] - row[0])
    wx = None
    if pack and pack.get('weather'):
        wa, wb = weather.read(a, pack), weather.read(b, pack)
        wx = dict(before=dict(ground={k: v['state'] for k, v in wa['ground'].items()}, date=wa['date']),
                  after=dict(ground={k: v['state'] for k, v in wb['ground'].items()}, date=wb['date']))
        wx['changed'] = wx['before'] != wx['after']
    data = dict(before=dict(sha256=a['source']['sha256'], phase=a['clock']['phase']),
                after=dict(sha256=b['source']['sha256'], phase=b['clock']['phase']),
                same=a['source']['sha256'] == b['source']['sha256'],
                counts=dict(moved=len(moved), state=len(state), added=len(added), removed=len(removed), restacked=restacked,
                            hexes=len(hexes), holder_changed=sum(r['holder_changed'] for r in hexes.values())),
                moved=moved, state=state, added=added, removed=removed, events=events, hexes=hexes,
                supply=supply, weather=wx)
    gaps = []
    if not pack:
        gaps.append('没有数据包：不分阵营，不识别阵亡堆和主图，holder、supply、events 为空')
    off = sum(1 for m in moved if m['to']['map'] == main and not m['to']['hex'])
    if off:
        gaps.append('%d 枚算子移动到没有格号的图幅，只有像素坐标' % off)
    return base.result('diff', data, {k: 'observed' for k in data}, b, pack, files=('calendar',),
                       assumptions=['只比较两份存档的状态，不含中间步骤，也不推断是谁的行动或为什么',
                                    'holder 只看带阵营的地面算子是否在格内，不是规则意义上的控制权'], gaps=gaps)


# ---- 事实 ----

def _one(snap, pack, world, f):
    kind = f.get('kind')
    main, dead = _roles(pack)
    sides = pack.sides if pack else []
    here = [p for p in snap['pieces'] if p['map'] == main]
    if kind == 'holder':
        return holder([p for p in here if p['hex'] == f['hex']], sides)
    if kind == 'count':
        hexes = set(f.get('hexes') or ([f['hex']] if f.get('hex') else []))
        return sum(1 for p in here if (not hexes or p['hex'] in hexes) and (not f.get('side') or p['side'] == f['side'])
                   and p['category'] == f.get('category', 'ground'))
    if kind in ('unit_hex', 'unit_state', 'present'):
        p = next((x for x in snap['pieces'] if x['id'] == f['id']), None)
        if kind == 'present':
            return bool(p and p['map'] == main)
        if p is None:
            return None
        if kind == 'unit_hex':
            return p['hex'] if p['map'] == main and p['hex'] else p['map'] if p['map'] != main else '%d,%d' % (p['x'], p['y'])
        return p['state'].get(f['field'])
    if kind == 'supply_T':
        return sum((p['state'].get('T') or 0) for p in here if p['side'] == f['side']
                   and p['category'] in ('supply', 'transport') and (not f.get('hex') or p['hex'] == f['hex']))
    if kind == 'dead':
        return sum(1 for p in snap['pieces'] if p['map'] in dead and p['side'] == f['side'])
    if kind == 'phase':
        return snap['clock']['phase']
    if kind in ('weather', 'flight'):
        w = weather.read(snap, pack)
        row = w['ground' if kind == 'weather' else 'flight'].get(f.get('region', 'north'))
        return row['state'] if row else None
    # 以下需要规则计算；不可用或未覆盖时为 None，由 unknown 报告原因。
    need(world is not None, 'not_covered', '该事实需要规则计算')
    if kind == 'stack_re':
        return world.field.control(f['hex'], world.limit)['stack_re'][f['side']]
    if kind == 'odds':
        r = world.strength(f['hex'], f['side'])['result']
        return r['crt']['high']['odds'] if r['crt'] else None
    if kind == 'reachable':
        r = world.reach(f['unit'], f.get('legs', [1]))['result']['reachable']
        return f['hex'] in r
    if kind == 'supplied':
        net = world.field.supply_net(world.field.profiles[world.key(f['unit'])]['side'])
        return net['units'][world.key(f['unit'])]['on_map']
    raise PerceptionError('bad_request', '未知的事实类型 ' + str(kind))


KINDS = ('holder', 'count', 'unit_hex', 'unit_state', 'present', 'supply_T', 'dead', 'phase', 'weather', 'flight',
         'stack_re', 'odds', 'reachable', 'supplied')
RULED = ('stack_re', 'odds', 'reachable', 'supplied')


def facts(snap, pack, specs, world=None):
    """按声明逐项取值。返回 (值表, 未知表)。取不出的事实值为 None，原因写在未知表里。"""
    values, unknown = {}, {}
    seen = set()
    for f in specs:
        need(isinstance(f, dict) and f.get('name') and f.get('kind') in KINDS, 'bad_request',
             '事实须有 name 和 kind，kind 取 ' + '、'.join(KINDS), fact=f)
        need(f['name'] not in seen, 'bad_request', '事实重名 ' + f['name'])
        seen.add(f['name'])
        try:
            values[f['name']] = _one(snap, pack, world, f)
        except PerceptionError as e:
            if e.code == 'bad_request':
                raise
            values[f['name']] = None
            unknown[f['name']] = e.message
        except KeyError as e:
            raise PerceptionError('bad_request', '事实 %s 缺参数 %s' % (f['name'], e))
    return values, unknown


# ---- 触发条件 ----

OPS = ('changed', 'becomes', 'leaves', 'eq', 'ne', 'lt', 'le', 'gt', 'ge', 'drop_by', 'rise_by', 'unknown')


def _holds(op, value, arg):
    if op == 'eq':
        return value == arg
    if op == 'ne':
        return value != arg
    if op == 'unknown':
        return value is None
    if value is None or isinstance(value, (bool, str)) or isinstance(arg, (bool, str)) or arg is None:
        return False
    return {'lt': value < arg, 'le': value <= arg, 'gt': value > arg, 'ge': value >= arg}[op]


def _fires(t, before, after, first):
    op, arg = t['when']['op'], t['when'].get('value')
    if op in ('changed', 'becomes', 'leaves', 'drop_by', 'rise_by'):
        if first:
            return False          # 没有上一份盘面，谈不上变化
        if op == 'changed':
            return before != after
        if op == 'becomes':
            return before != after and after == arg
        if op == 'leaves':
            return before != after and before == arg
        if any(v is None or isinstance(v, (bool, str)) for v in (before, after, arg)):
            return False
        return (before - after if op == 'drop_by' else after - before) >= arg
    now = _holds(op, after, arg)
    if first or t.get('repeat'):
        return now
    return now and not _holds(op, before, arg)      # 只在条件由不成立变为成立时触发


def check_spec(spec):
    need(isinstance(spec, dict) and spec.get('schema') == 'ocs-perception/triggers/1', 'bad_request',
         '触发表的 schema 须为 ocs-perception/triggers/1')
    names = [f.get('name') for f in spec.get('facts', [])]
    ids = set()
    for t in spec.get('triggers', []):
        need(t.get('id') and t['id'] not in ids, 'bad_request', '触发条件须有唯一 id', trigger=t)
        ids.add(t['id'])
        need(t.get('fact') in names, 'bad_request', '触发条件 %s 引用了未声明的事实' % t['id'])
        w = t.get('when') or {}
        need(w.get('op') in OPS, 'bad_request', '触发条件 %s 的 op 取 %s' % (t['id'], '、'.join(OPS)))
        need(w['op'] in ('changed', 'unknown') or 'value' in w, 'bad_request', '触发条件 %s 缺 value' % t['id'])
        need(t.get('wake') or t.get('invalidate'), 'bad_request', '触发条件 %s 须写 wake 或 invalidate' % t['id'])
        need(set(t) <= {'id', 'fact', 'when', 'wake', 'invalidate', 'level', 'text', 'repeat'}, 'bad_request',
             '触发条件 %s 有未知字段' % t['id'])
    return spec


def match(spec, after, pack, before=None, world_after=None, world_before=None, known=None):
    """把盘面变化对到决策的触发条件上。

    before 为上一份快照；没有时可用 known 给出上次记下的事实值（调度器 status 里的 facts）。
    """
    check_spec(spec)
    now, unknown = facts(after, pack, spec.get('facts', []), world_after)
    if before is not None:
        old, lost = facts(before, pack, spec.get('facts', []), world_before)
        old = {k: v for k, v in old.items() if k not in lost}     # 上一份取不出的事实不当作"原值为空"
    else:
        old = {k: known[k] for k in now if known and k in known}
    first = before is None and known is None
    changed = {k: dict(before=old.get(k), after=v) for k, v in now.items() if k in old and old[k] != v}
    fired, wake, invalidate, events = [], [], [], []
    for t in spec.get('triggers', []):
        name = t['fact']
        if name in unknown and t['when']['op'] != 'unknown':
            continue                                              # 取不出的事实不触发比较类条件
        if _fires(t, old.get(name), now[name], first or name not in old):
            fired.append(dict(id=t['id'], fact=name, op=t['when']['op'], value=t['when'].get('value'),
                              before=old.get(name), after=now[name], wake=t.get('wake', []),
                              invalidate=t.get('invalidate', []), level=t.get('level'), text=t.get('text', ''),
                              basis='derived' if next(f for f in spec['facts'] if f['name'] == name)['kind'] in RULED else 'observed'))
            wake += [x for x in t.get('wake', []) if x not in wake]
            invalidate += [x for x in t.get('invalidate', []) if x not in invalidate]
            events.append('trigger:%s@%s' % (t['id'], after['source']['sha256'][:12]))
    data = dict(first=first, facts=now, previous=old if not first else None, changed=changed, unknown=unknown,
                fired=fired, wake=wake,
                report=dict(facts=now, invalidate=invalidate, events=events))
    gaps = ['事实 %s 取不出：%s' % kv for kv in sorted(unknown.items())]
    if first:
        gaps.append('没有上一份盘面或上次事实值：只判断当前成立的条件，changed、becomes 等变化类条件不触发')
    return base.result('triggers', data, dict(first='observed', facts='derived', previous='derived', changed='derived',
                                              unknown='unknown', fired='derived', wake='derived', report='derived'),
                       after, pack, files=('counters', 'hexes', 'terrain'), rules=['loop/README.md：facts、watch、wake、invalidate'],
                       assumptions=['事实值的证据类别见各触发项的 basis：observed 为直接读数，derived 为规则计算',
                                    'report 只是建议并入报回的内容；是否唤醒由调度器和决策账按 watch、wake 判定'],
                       gaps=gaps)
