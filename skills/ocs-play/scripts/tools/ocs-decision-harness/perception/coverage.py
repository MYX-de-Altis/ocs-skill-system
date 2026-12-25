"""04.20 覆盖与缺项清单：数据包实际覆盖到哪里，哪些能力可用、部分可用或不可用。"""
from pathlib import Path

from . import base

RULED = ('control', 'moves', 'reach', 'supply', 'air', 'strength', 'traffic')
TOOLS = ('read', 'counters', 'hexes', 'weather') + RULED + ('transport', 'directions', 'calendar', 'diff', 'triggers', 'query')


def datasets(pack, snap=None):
    out = {}
    c, hx, tec, w, t, cal = (pack.get(k) for k in ('counters', 'hexes', 'terrain', 'weather', 'transport', 'calendar'))
    if c:
        out['counters'] = dict(types=len(c['types']), registered=len(c['counters']), by_name=len(c.get('by_name', {})),
                               lineage=c.get('lineage', {}).get('note'))
    if hx:
        out['hexes'] = dict(hexes=len(hx['hexes']), edges=len(hx['edges']), region=hx['region'])
    if tec:
        cols = sorted({col for row in tec['movement'].values() for col in row})
        out['terrain'] = dict(movement_rows=len(tec['movement']) + len(tec['roads']) + len(tec['rivers']),
                              combat_rows=len(tec['combat']['hex']) + len(tec['combat']['edge']), weather_columns=cols,
                              verified=tec['source']['verified'])
    if w:
        boxes = w['track']['ground_boxes']
        points = w['track']['month_points'] + w['track']['turn_points']
        out['weather'] = dict(states=len(w['states']), table_rows=len(w['table']['rows']),
                              ground_boxes=len(boxes), ground_boxes_verified=sum(b['verified'] for b in boxes),
                              date_points=len(points), date_points_verified=sum(p['verified'] for p in points))
    if t:
        out['transport'] = dict(zones=len(t['track']['zones']), markers=len(t['track']['markers']), network=False)
    if cal:
        out['calendar'] = dict(arrival_patterns=len(cal['arrival_maps']), withdrawals=cal['withdrawals'] is not None,
                               supply_arrivals=cal['supply_arrivals'] is not None, resolution='month')
    if snap:
        main = pack.meta['maps']['main']
        here = [p for p in snap['pieces'] if p['map'] == main]
        tiles = set(hx['hexes']) if hx else set()
        occupied = {p['hex'] for p in here if p['hex'] and p['category'] in ('ground', 'air', 'supply', 'transport')}
        board = dict(sha256=snap['source']['sha256'], on_main_map=len(here))
        for cat in ('ground', 'air'):
            units = [p for p in here if p['category'] == cat]
            board[cat] = dict(total=len(units), printed=sum('printed' not in p['unknown'] for p in units))
        units = [p for p in here if p['category'] in ('ground', 'air', 'supply', 'transport')]
        board['units_with_hex'] = sum(p['hex'] is not None for p in units)
        board['units_without_hex'] = sum(p['hex'] is None for p in units)
        board['occupied_hexes'] = len(occupied)
        board['occupied_hexes_with_terrain'] = len(occupied & tiles)
        board['unknown'] = snap['unknown']
        out['board'] = board
    return out


def capabilities(pack, snap=None, error=None):
    """每个工具的状态：ok、partial、missing，附范围和原因。"""
    rows = {}
    if pack is None:
        for name in TOOLS:
            rows[name] = dict(status='missing', reason='这个模组没有数据包')
        rows['read'] = dict(status='partial', reason='只能读出名称、所在图、像素坐标、堆和图层值；阵营、类别、格号、状态含义未知')
        rows['diff'] = dict(status='partial', reason='能比较位置和图层值的变化；不分阵营，不识别占据和阵亡')
        return rows
    have = lambda *keys: all(pack.get(k) for k in keys)
    ruled = pack.meta.get('adapter') == 'vassal_gbii' and have('counters', 'terrain', 'hexes', 'rules', 'weather')
    region = pack.get('hexes')['region'] if have('hexes') else None
    rows['read'] = dict(status='partial' if pack.meta.get('grid', {}).get('note') else 'ok',
                        reason=pack.meta.get('grid', {}).get('note', ''))
    rows['counters'] = dict(status='partial' if have('counters') else 'missing',
                            reason='只登记了个别算子的印刷数值' if have('counters') else '没有算子主数据')
    rows['hexes'] = dict(status='partial' if region and not region['complete'] else 'ok' if region else 'missing',
                         reason=region['note'] if region else '没有格与格边数据')
    rows['weather'] = dict(status='partial' if have('weather') else 'missing',
                           reason='记录板部分格位未经存档验证；专规特殊效果未建模' if have('weather') else '没有天气资料')
    for name in RULED:
        if not ruled:
            rows[name] = dict(status='missing', reason='缺规则计算适配器或地形、格、算子资料')
        elif error:
            rows[name] = dict(status='missing', reason='这份存档不能做规则计算：' + error)
        else:
            rows[name] = dict(status='partial', scope=region['name'],
                              reason='只在有地形数据的区域内、对登记了印刷数值的算子有效')
    rows['transport'] = dict(status='partial' if have('transport') else 'missing',
                             reason='有运力点数、车辆和补给堆；没有铁路公路网络' if have('transport') else '没有运输资料')
    rows['directions'] = dict(status='partial', reason='数量、补给、运输按存档统计；战力和步数只含登记了印刷数值的算子，其余按番号估算规模')
    rows['calendar'] = dict(status='partial' if have('calendar') else 'missing',
                            reason='到达表精确到月份；撤回和补给到达未数字化' if have('calendar') else '没有到达表资料')
    rows['diff'] = dict(status='ok', reason='')
    rows['triggers'] = dict(status='partial' if ruled else 'ok',
                            reason='直接读数类事实全图可用；stack_re、odds、reachable、supplied 只在有地形数据的区域内可用')
    rows['query'] = dict(status='partial', reason='各层的可用内容取决于上面各项')
    return rows


def modules(folder, limit=200):
    """扫描一个目录里的 VMOD，逐个说明有没有数据包。"""
    out = []
    for path in sorted(Path(folder).glob('*.vmod'))[:limit]:
        info = base.module_info(path)
        pack = base.find_pack(info) if info else None
        exact = bool(pack and pack.meta['module'].get('version') == info.get('version'))
        out.append(dict(file=path.name, name=info and info['name'], version=info and info['version'],
                        pack=pack.id if pack else None,
                        status='unreadable' if not info else 'no_pack' if not pack else 'pack' if exact else 'pack_other_version'))
    return out


def report(pack, snap=None, vmods=None, error=None):
    caps = capabilities(pack, snap, error)
    data = dict(module=snap['module'] if snap else (pack.meta['module'] if pack else None),
                datasets=datasets(pack, snap) if pack else {}, capabilities=caps,
                gaps=(pack.get('gaps') or {}).get('gaps', []) if pack else
                [dict(id='no-pack', area='pack', what='这个模组没有数据包', impact='除原始读取和差异外全部不可用',
                      fill='在 perception/packs/ 下按 README 建立数据包')],
                modules=modules(vmods) if vmods else None)
    basis = dict(module='observed', datasets='module_data', capabilities='derived', gaps='module_data', modules='observed')
    return base.result('coverage', data, basis, snap, pack, files=base.FILES, rules=['perception/README.md 的覆盖判定'],
                       assumptions=['partial 表示只在列明范围内可用；missing 表示不可用，不得按默认值代替'],
                       gaps=[g['what'] for g in data['gaps']])
