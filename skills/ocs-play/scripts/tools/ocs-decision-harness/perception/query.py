"""04.19 分层态势查询协议。

一次请求指明决策层级、本方和焦点，返回该层级应看的态势分节。上层只给汇总，下层才给逐格逐枚的细节；
请求本层之外的分节按越权拒绝。每个分节各自带证据分类和缺项，取不出的分节列在 unavailable 里，不影响其余分节。
"""
import json

from . import base, coverage, reader, summary, traffic, weather
from . import world as W
from .base import PerceptionError, need

PROTOCOL = 'ocs-perception/query/1'
# 各层可见的分节，按预算不足时的保留优先级排列（靠后的先被舍弃）。
LEVELS = {
    'L4': ['clock', 'coverage', 'weather', 'forces', 'directions', 'arrivals', 'transport'],
    'ORG': ['clock', 'coverage', 'forces', 'directions', 'transport', 'arrivals'],
    'L3': ['clock', 'coverage', 'weather', 'directions', 'supply', 'traffic', 'air', 'arrivals'],
    'L2': ['clock', 'coverage', 'weather', 'control', 'supply', 'traffic', 'air', 'directions'],
    'L1': ['clock', 'coverage', 'weather', 'control', 'strength', 'moves', 'supply', 'air', 'reach'],
    'L0': ['clock', 'coverage', 'units', 'control', 'moves'],
}
HARD = ('clock', 'coverage')
RULED = ('control', 'strength', 'moves', 'reach', 'supply', 'air', 'traffic')
FIELDS = {'protocol', 'level', 'side', 'focus', 'want', 'plan', 'legs', 'year', 'state', 'first', 'budget'}
FOCUS = {'hexes', 'units', 'target', 'direction'}


def validate(req):
    need(isinstance(req, dict), 'bad_request', '请求须为对象')
    need(req.get('protocol') == PROTOCOL, 'bad_request', 'protocol 须为 ' + PROTOCOL)
    need(set(req) <= FIELDS, 'bad_request', '未知字段 ' + '、'.join(sorted(set(req) - FIELDS)))
    need(req.get('level') in LEVELS, 'unknown_level', 'level 取 ' + '、'.join(LEVELS), level=req.get('level'))
    need(isinstance(req.get('side'), str), 'bad_request', '须给出 side')
    focus = req.get('focus', {})
    need(isinstance(focus, dict) and set(focus) <= FOCUS, 'bad_request', 'focus 只接受 ' + '、'.join(sorted(FOCUS)))
    allowed = LEVELS[req['level']]
    want = req.get('want', allowed)
    need(isinstance(want, list) and want, 'bad_request', 'want 须为非空列表')
    extra = [x for x in want if x not in allowed]
    if extra:
        where = {x: [lv for lv, names in LEVELS.items() if x in names] for x in extra}
        raise PerceptionError('not_in_level', '%s 层不提供这些分节：%s' % (req['level'], '、'.join(extra)),
                              provided_by=where, allowed=allowed)
    need(isinstance(req.get('budget', 1), int) and req.get('budget', 1) > 0, 'bad_request', 'budget 为正整数（紧凑 JSON 字符数）')
    return [x for x in allowed if x in want]


def _trim(r):
    return dict(ok=True, result=r['result'], basis=r['evidence']['basis'], rules=r['evidence']['rules'],
                assumptions=r['evidence']['assumptions'], gaps=r['evidence']['gaps'])


def _forces(snap, pack):
    main = pack.meta['maps']['main']
    out = {s: dict(ground=0, ground_printed=0, air=0, air_active=0, supply_T=0, transport=0, transport_T=0) for s in pack.sides}
    for p in snap['pieces']:
        if p['map'] != main or p['side'] not in out:
            continue
        row = out[p['side']]
        if p['category'] == 'ground':
            row['ground'] += 1
            row['ground_printed'] += 'printed' not in p['unknown']
        elif p['category'] == 'air':
            row['air'] += 1
            row['air_active'] += bool(p['state'].get('active'))
        elif p['category'] == 'supply':
            row['supply_T'] += p['state'].get('T') or 0
        elif p['category'] == 'transport':
            row['transport'] += 1
            row['transport_T'] += p['state'].get('T') or 0
    return base.result('forces', dict(sides=out), dict(sides='observed'), snap, pack,
                       assumptions=['只数主图上的算子；数量不是战斗力'],
                       gaps=['ground_printed 以外的地面算子没有印刷数值'])


def answer(save, req, pack='auto'):
    """执行一次查询。请求不合法抛 PerceptionError；分节级的失败写进 unavailable。"""
    names = validate(req)
    snap = reader.read_save(save, pack)
    pack = base.open_pack(pack, save) if not isinstance(pack, base.Pack) else pack
    need(pack, 'no_pack', '这个模组没有数据包，分层查询不可用。可用 read 命令读原始盘面', module=snap['module'])
    need(req['side'] in pack.sides, 'bad_request', 'side 须为 ' + ' 或 '.join(pack.sides))
    side, focus, level = req['side'], req.get('focus', {}), req['level']
    world, world_error = None, None
    if any(n in RULED for n in names) or 'directions' in names or 'units' in names or 'clock' in names:
        try:
            world = W.World(save, pack, state=req.get('state'), first=req.get('first'), snapshot=snap)
        except PerceptionError as e:
            world_error = e

    def ruled():
        if world is None:
            raise world_error
        return world

    def section(name):
        if name == 'clock':
            data = dict(phase=snap['clock']['phase'], window=None, owner=None, actor=None)
            if world and snap['clock']['phase'] is not None:
                from field_ops import clock
                try:
                    c = clock(snap['clock']['phase'], req.get('first'))
                    data.update(window=c['window'], owner=c['owner'], actor=c['actor'])
                except ValueError:
                    pass
            return base.result('clock', data, dict(phase='observed', window='derived', owner='derived', actor='derived'),
                               snap, pack, rules=['memory-design/sop.csv'],
                               gaps=[] if req.get('first') else ['没有给先手（first），阶段归属未知'])
        if name == 'coverage':
            r = coverage.report(pack, snap, error=world_error.message if world_error else None)
            r['result'] = dict(capabilities={k: v['status'] for k, v in r['result']['capabilities'].items()},
                               board=r['result']['datasets'].get('board'),
                               region=r['result']['datasets'].get('hexes', {}).get('region'))
            r['evidence']['basis'] = dict(capabilities='derived', board='observed', region='module_data')
            return r
        if name == 'weather':
            return weather.table(snap, pack)
        if name == 'forces':
            return _forces(snap, pack)
        if name == 'directions':
            need(req.get('plan'), 'missing_focus', 'directions 分节需要 plan（方向台方案或简表）')
            plan = dict(req['plan'], side=req['plan'].get('side', side))
            r = summary.directions(snap, pack, plan, world)
            if focus.get('direction'):
                need(focus['direction'] in r['result']['directions'], 'missing_focus', '方案里没有方向 ' + focus['direction'])
                r['result']['directions'] = {focus['direction']: r['result']['directions'][focus['direction']]}
            elif level == 'L3':
                raise PerceptionError('missing_focus', 'L3 须用 focus.direction 指明方向')
            return r
        if name == 'arrivals':
            r = summary.calendar(snap, pack, req.get('year'))
            r['result']['arrivals'] = [a for a in r['result']['arrivals'] if a['side'] == side and a['status'] != 'past']
            return r
        if name == 'transport':
            r = summary.transport(snap, pack)
            for s in pack.sides:
                r['result']['vehicles'][s].pop('by_hex')
                r['result']['dumps'][s].pop('by_hex')
            r['result'].pop('railheads')
            r['evidence']['basis'].pop('railheads')
            return r
        if name == 'control':
            return ruled().control(focus.get('hexes'))
        if name == 'strength':
            need(focus.get('target'), 'missing_focus', 'strength 分节需要 focus.target')
            return ruled().strength(focus['target'], side)
        if name == 'units':
            need(focus.get('units') or focus.get('hexes'), 'missing_focus', 'units 分节需要 focus.units 或 focus.hexes')
            want_ids, want_hex = set(focus.get('units', [])), set(focus.get('hexes', []))
            rows = {}
            for p in snap['pieces']:
                if p['id'] in want_ids or p.get('alias') in want_ids or (p['hex'] in want_hex and p['hex']):
                    k = world.field.ids.get(p['id']) if world else None
                    rows[p['id']] = dict(piece=p, stats=world.field.stats(k) if k else None)
            need(rows, 'not_covered', '焦点里没有找到算子')
            return base.result('units', dict(units=rows), dict(units='derived'), snap, pack, files=('counters',),
                               rules=['ocs:5', 'ocs:12.6'], assumptions=['piece 为存档原始读数；stats 为按印刷数值和标志算出的当前值'],
                               gaps=['%d 枚没有印刷数值，stats 为空' % sum(r['stats'] is None for r in rows.values())]
                               if any(r['stats'] is None for r in rows.values()) else [])
        if name in ('moves', 'reach'):
            need(focus.get('units'), 'missing_focus', name + ' 分节需要 focus.units')
            w, rows, bad = ruled(), {}, {}
            for u in focus['units']:
                try:
                    r = w.moves(u) if name == 'moves' else w.reach(u, req.get('legs'))
                    rows[u] = r['result']
                    last = r
                except PerceptionError as e:
                    bad[u] = e.as_dict()['error']
            need(rows, 'not_covered', '焦点里的算子都无法计算', units=bad)
            last = dict(last, result=dict(units=rows, failed=bad))
            last['evidence'] = dict(last['evidence'], basis=dict(units='derived', failed='unknown'))
            return last
        if name == 'supply':
            return ruled().supply(side)
        if name == 'air':
            return ruled().air(side, focus.get('hexes'))
        if name == 'traffic':
            return traffic.analyse(ruled(), side)
        raise PerceptionError('bad_request', '未知分节 ' + name)

    sections, unavailable = {}, {}
    for name in names:
        try:
            sections[name] = _trim(section(name))
        except PerceptionError as e:
            unavailable[name] = e.as_dict()['error']
    out = dict(protocol=PROTOCOL, ok=True, level=level, side=side,
               snapshot=dict(sha256=snap['source']['sha256'], phase=snap['clock']['phase']), pack=pack.stamp(),
               sections=sections, unavailable=unavailable, omitted=[], oversize=False)
    budget = req.get('budget')
    size = lambda: len(json.dumps(out, ensure_ascii=False, separators=(',', ':')))
    if budget:
        for name in reversed(names):
            if size() <= budget:
                break
            if name in sections and name not in HARD:
                del sections[name]
                out['omitted'].append(name)
        out['oversize'] = size() > budget
    out['chars'] = size()
    return out


def from_instruction(instruction, side, **extra):
    """由调度器的 MODEL 指令生成请求骨架。level 直接沿用；focus 为 L3:方向号 时带上方向。"""
    level = instruction.get('level')
    need(level in LEVELS, 'unknown_level', '指令里的 level 不在协议内', level=level)
    req = dict(protocol=PROTOCOL, level=level, side=side)
    focus = str(instruction.get('focus') or '')
    if focus.startswith('L3:'):
        req['focus'] = dict(direction=focus[3:])
    req.update(extra)
    return req
