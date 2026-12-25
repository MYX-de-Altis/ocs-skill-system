"""只需要快照和数据包的汇总：04.09 运输容量、04.12 分方向资源、04.14 增援及撤回日历。"""
import re

from . import base, weather
from .base import need


def _inside(box, x, y):
    return box[0] <= x < box[2] and box[1] <= y < box[3]


def _main(snap, pack):
    name = pack.meta['maps']['main']
    return [p for p in snap['pieces'] if p['map'] == name]


# ---- 04.09 运输容量 ----

def transport(snap, pack):
    t = pack.get('transport') if pack else None
    need(t, 'not_covered', '数据包没有运输资料')
    track, gaps = t['track'], []
    caps = {s: dict(rail={}, sea={}) for s in pack.sides}
    for p in snap['pieces']:
        spec = track['markers'].get(p['name']) if p['map'] == track['map'] else None
        if not spec:
            continue
        zone = [z for z in track['zones'] if _inside(z['box'], p['x'], p['y'])]
        level = p['layers'].get(spec['layer'], 1) if spec['layer'] else 1
        if len(zone) != 1 or not 1 <= level <= len(spec['levels']):
            gaps.append('容量标志 %s 的位置或图层读不出（%d,%d）' % (p['name'], p['x'], p['y']))
            continue
        sector, bonus = spec['levels'][level - 1]
        row = caps[spec['side']][spec['kind']].setdefault(sector, dict(points=0, markers=[]))
        row['points'] += zone[0]['points'] + bonus
        row['markers'].append(dict(id=p['id'], zone=zone[0]['name'], bonus=bonus))
    per = t['vehicles']['t_per_point']
    vehicles = {s: dict(count=0, points=0, capacity_T=0, loaded_T=0, unknown_load=0, by_hex={}) for s in pack.sides}
    dumps = {s: dict(count=0, T=0, by_hex={}) for s in pack.sides}
    railheads = []
    for p in _main(snap, pack):
        if p['name'] is None:
            continue
        if re.search(t['railhead_name'], p['name']):
            railheads.append(dict(id=p['id'], name=p['name'], hex=p['hex'], x=p['x'], y=p['y']))
        if p['side'] not in pack.sides:
            continue
        where = p['hex'] or '%s:%d,%d' % (p['map'], p['x'], p['y'])
        if p['category'] == 'transport':
            v = vehicles[p['side']]
            points = p['state'].get(t['vehicles']['points_state'])
            load = p['state'].get(t['vehicles']['load_state'])
            cap = points * per if points else per if load is not None else None
            v['count'] += 1
            v['points'] += points or (1 if load is not None else 0)
            v['capacity_T'] += cap or 0
            if load is None:
                v['unknown_load'] += 1
            else:
                v['loaded_T'] += load
            h = v['by_hex'].setdefault(where, dict(count=0, capacity_T=0, loaded_T=0))
            h['count'] += 1
            h['capacity_T'] += cap or 0
            h['loaded_T'] += load or 0
        elif p['category'] == 'supply':
            d = dumps[p['side']]
            d['count'] += 1
            d['T'] += p['state'].get('T') or 0
            d['by_hex'][where] = d['by_hex'].get(where, 0) + (p['state'].get('T') or 0)
    for s in pack.sides:
        vehicles[s]['free_T'] = vehicles[s]['capacity_T'] - vehicles[s]['loaded_T']
        if vehicles[s]['unknown_load']:
            gaps.append('%s 有 %d 枚运输算子读不出载货量（多为延补队），未计入容量' % (s, vehicles[s]['unknown_load']))
    gaps.append('铁路和公路网络未数字化：只给运力点数、车辆和 Railhead 标志位置，不算可达范围和多线减半')
    data = dict(capacity=caps, vehicles=vehicles, dumps=dumps, railheads=railheads, network=None)
    return base.result('transport', data, dict(capacity='derived', vehicles='observed', dumps='observed',
                                               railheads='observed', network='unknown'),
                       snap, pack, files=('transport',), rules=t['rules'],
                       assumptions=['容量点数 = 标志落格数值 + 图层加值；每点运 1 SP 或 1 RE（13.3a）',
                                    '车辆容量按每运输点 %dT 计' % per], gaps=gaps)


# ---- 04.12 分方向资源汇总 ----

def _spec(spec, pack):
    """接受方向台方案（ocs-directions/N）或简表 {side, directions:[{id, hexes, cells, box, assets}]}。"""
    need(isinstance(spec, dict) and isinstance(spec.get('directions'), list) and spec['directions'], 'bad_request',
         '须给出 directions 列表')
    side = spec.get('side')
    need(side in pack.sides, 'bad_request', '须给出 side')
    owners = {}
    if str(spec.get('version', '')).startswith('ocs-directions/'):
        for a in spec.get('assets', []):
            if a.get('owner'):
                owners[a['id']] = a['owner']
    rows = []
    for d in spec['directions']:
        need(d.get('id'), 'bad_request', '方向须有 id')
        for i in d.get('assets', []):
            owners[i] = d['id']
        rows.append(dict(id=d['id'], name=d.get('name', d['id']), hexes=set(d.get('hexes', [])),
                         cells=set(d.get('cells', [])), box=d.get('box')))
    return side, rows, owners


def directions(snap, pack, spec, world=None):
    side, rows, owners = _spec(spec, pack)
    foe = pack.other(side)
    cell = pack.meta.get('planning_cells')
    est = (pack.get('counters') or {}).get('estimates', {})

    def area(p):
        hit = []
        for d in rows:
            if p['hex'] and p['hex'] in d['hexes']:
                hit.append(d['id'])
            elif d['cells'] and cell and (p['y'] // cell['size']) * cell['columns'] + p['x'] // cell['size'] in d['cells']:
                hit.append(d['id'])
            elif d['box'] and _inside(d['box'], p['x'], p['y']):
                hit.append(d['id'])
        return hit

    def blank():
        return dict(pieces=0, ground=dict(units=0, printed=0, steps=0, re=0, attack=0, defense=0, unprinted=0,
                                          re_estimate=0, hq=0, no_estimate=0),
                    air=dict(units=0, active=0, inactive=0), supply_T=0,
                    transport=dict(units=0, points=0, loaded_T=0), other=0)

    def add(row, p):
        row['pieces'] += 1
        c = p['category']
        if c == 'ground':
            g = row['ground']
            g['units'] += 1
            if est.get('hq_by_name') and re.search(est['hq_by_name'], p['name'] or ''):
                g['hq'] += 1
            k = world.field.ids.get(p['id']) if world else None
            if k and world.field.profiles[k]['kind'] in ('ground', 'hq', 'gun'):
                st = world.field.stats(k)
                g['printed'] += 1
                g['steps'] += st['steps']
                g['re'] += st['re']
                g['attack'] += st['attack']
                g['defense'] += st['defense']
            else:
                g['unprinted'] += 1
                size = next((n for pattern, n in est.get('re_by_name', []) if re.search(pattern, p['name'] or '')), None)
                if size is None:
                    g['no_estimate'] += 1
                else:
                    g['re_estimate'] += size
        elif c == 'air':
            row['air']['units'] += 1
            row['air']['active' if p['state'].get('active') else 'inactive'] += 1
        elif c == 'supply':
            row['supply_T'] += p['state'].get('T') or 0
        elif c == 'transport':
            row['transport']['units'] += 1
            row['transport']['points'] += p['state'].get('transport_points') or 0
            row['transport']['loaded_T'] += p['state'].get('T') or 0
        else:
            row['other'] += 1

    out = {d['id']: dict(name=d['name'], own=blank(), enemy=blank(), fixed=dict(airbases=0, airbase_levels=0, forts=0, railheads=0))
           for d in rows}
    loose = dict(own=blank(), enemy=blank())
    overlap = 0
    for p in _main(snap, pack):
        if p['category'] in ('marker', 'track', 'masked') and p['side'] is None:
            continue
        hit = area(p)
        overlap += len(hit) > 1
        if p['category'] in ('airbase', 'fort', 'railhead'):
            for d in hit[:1]:
                f = out[d]['fixed']
                if p['category'] == 'airbase':
                    f['airbases'] += 1
                    f['airbase_levels'] += p['state'].get('level') or 0
                else:
                    f[p['category'] + 's'] += 1
            continue
        if p['side'] == side:
            d = owners.get(p['id']) or (hit[0] if hit and not owners else None)
            add(out[d]['own'] if d in out else loose['own'], p)
        elif p['side'] == foe:
            add(out[hit[0]]['enemy'] if hit else loose['enemy'], p)
    for d in out.values():
        g, e = d['own']['ground'], d['enemy']['ground']
        mine, theirs = g['re'] + g['re_estimate'], e['re'] + e['re_estimate']
        d['re_ratio_estimate'] = round(mine / theirs, 2) if theirs else None
    gaps = []
    total = sum(d[k]['ground']['unprinted'] for d in out.values() for k in ('own', 'enemy'))
    if total:
        gaps.append('%d 枚地面算子没有印刷数值：战力、步数未计，规模按番号估算（re_estimate）' % total)
    if world is None:
        gaps.append('规则计算不可用：战力和步数全部未计')
    if overlap:
        gaps.append('%d 枚算子落在多个方向的范围内，按第一个方向计' % overlap)
    data = dict(side=side, directions=out, unassigned=loose,
                assignment='owner' if owners else 'area')
    return base.result('directions', data, dict(side='observed', directions='derived', unassigned='derived',
                                                assignment='observed'),
                       snap, pack, files=('counters',), rules=['ocs:4.8'],
                       assumptions=['本方算子按方案里的归属计（没有归属表时按所在范围），敌方按所在范围计',
                                    're_estimate 与 re_ratio_estimate 是按番号的规模估算，属于推断，不是印刷值',
                                    '只统计主图上的算子，不含场外框和未来到达'], gaps=gaps)


# ---- 04.14 增援及撤回日历 ----

def calendar(snap, pack, year=None, detail=False):
    c = pack.get('calendar') if pack else None
    need(c, 'not_covered', '数据包没有到达表资料')
    months = c['months']
    now = None
    try:
        w = weather.read(snap, pack)
        if w['date']['month'] and year:
            now = (year, w['date']['month'])
    except base.PerceptionError:
        w = None
    sheets = {}
    for p in snap['pieces']:
        for rule in c['arrival_maps']:
            m = re.match(rule['pattern'], p['map'] or '')
            if not m:
                continue
            side = rule['side'][m.group(1)]
            span = [months.get(x[:3]) for x in m.group(2).split('-')]
            need(all(span), 'not_covered', '到达表图名里的月份读不出：' + p['map'])
            y = int(m.group(3))
            s = sheets.setdefault(p['map'], dict(side=side, map=p['map'], year=y, months=span, count=0, by_category={}, pieces=[]))
            s['count'] += 1
            s['by_category'][p['category']] = s['by_category'].get(p['category'], 0) + 1
            s['pieces'].append(dict(id=p['id'], name=p['name'], category=p['category']))
    rows = sorted(sheets.values(), key=lambda s: (s['year'], s['months'][0], s['side']))
    for s in rows:
        first, last = (s['year'], s['months'][0]), (s['year'], s['months'][-1])
        s['status'] = None if now is None else 'past' if last < now else 'future' if first > now else 'current'
        if not detail:
            s.pop('pieces')
    hold = {}
    for kind, sides in c['holding'].items():
        hold[kind] = {side: sum(p['map'] in maps for p in snap['pieces']) for side, maps in sides.items()}
    gaps = ['到达表只精确到月份区间，具体日期、入场地点和条件未数字化',
            '撤回、补充和补给到达表未数字化，withdrawals 与 supply_arrivals 为空不代表没有']
    if now is None:
        gaps.append('没有年份（记录板只有月日），未判断各表是已过、当期还是未来。用 year 指定')
    data = dict(date=dict(year=year, month=w['date']['month'] if w else None, day=w['date']['day'] if w else None),
                arrivals=rows, holding=hold, withdrawals=c['withdrawals'], supply_arrivals=c['supply_arrivals'])
    return base.result('calendar', data, dict(date='observed', arrivals='observed', holding='observed',
                                              withdrawals='unknown', supply_arrivals='unknown'),
                       snap, pack, files=('calendar',), rules=['模组到达表（OOA）'],
                       assumptions=['到达表上的算子是计划到达，属于预测资料，不计入当前可用兵力',
                                    'status 只按月份与当前日期比较'], gaps=gaps)


def support_rows(cal, since, side):
    """把日历转成记忆库 support.csv 的 arrival 行（memory/README.md 的辅助表格式）。只含该方。"""
    rows = []
    for s in cal['result']['arrivals']:
        if s['side'] != side or s['status'] == 'past':
            continue
        label = '%d-%s' % (s['year'], '/'.join('%02d' % m for m in s['months']))
        cats = '，'.join('%s %d' % (k, v) for k, v in sorted(s['by_category'].items()))
        rows.append(dict(id='arr-%s-%s' % (side, label.replace('/', '_')), type='arrival', side=side, refs='',
                         profiles='grand_strategy|direction|turn_plan', since=str(since), until='',
                         snapshot=cal['snapshot']['sha256'], asset_id='', source='perception:calendar ' + s['map'],
                         text='%s 计划到达 %d 枚（%s）。预测资料，具体日期和入场条件见到达表，未到达前不计入可用' % (label, s['count'], cats)))
    return rows
