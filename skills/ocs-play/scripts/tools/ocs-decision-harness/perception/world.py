"""把存档和数据包接到 vassal/field_ops.py 的 Field 上，提供只读规则计算。

04.05 控制与堆叠、04.06 合法移动、04.07 多回合可达、04.08 补给网络、04.10 航程覆盖、04.11 局部战力。
所有地形费用、算子数值和规则参数来自数据包；本文件只做装配和结果封装。
"""
import math

from . import base, reader, weather
from .base import PerceptionError, need

GROUND = ('ground', 'hq', 'gun')
MOBS = ('leg', 'track', 'truck')


def build_profile(pack, snap, state, first=None):
    """按当前天气状态把数据包装配成 Field 使用的区域资料。"""
    tec, hx, ws = pack.get('terrain'), pack.get('hexes'), pack.get('weather')
    need(tec and hx and pack.get('counters') and pack.get('rules'), 'not_covered', '数据包缺地形、格或算子资料')
    need(ws and state in ws['states'], 'bad_request', '未知天气状态 ' + str(state),
         states=sorted(ws['states']) if ws else [])
    w = ws['states'][state]
    column = w['column']

    def feature(name):
        if name in w['frozen'] and name in tec['frozen']:
            return tec['frozen'][name]
        if name in w['ice_pak'] and name in tec['ice_pak']:
            return tec['ice_pak'][name]
        return name

    terrain, tiles = {}, {}
    for h, d in hx['hexes'].items():
        ground, combat = feature(d.get('ground', d['terrain'])), feature(d['terrain'])
        combat = combat if combat in tec['combat']['hex'] else d['terrain']
        need(ground in tec['movement'] and combat in tec['combat']['hex'], 'not_covered', '地形表缺 ' + ground + ' 或 ' + combat)
        need(column in tec['movement'][ground], 'not_covered', '地形 %s 没有 %s 列' % (ground, column))
        key = combat + '/' + ground
        row = dict(tec['combat']['hex'][combat])
        row.update(tec['movement'][ground])
        terrain[key] = row
        tiles[h] = key
    edges_tec, edges = {}, []
    for a, b, spec in hx['edges']:
        river = feature(spec['river']) if spec.get('river') else None
        key = (river or 'plain') + ('+' + spec['road'] if spec.get('road') else '')
        if key not in edges_tec:
            e = dict(extra={m: 0 for m in MOBS})
            if river:
                need(river in tec['rivers'], 'not_covered', '地形表缺河流 ' + river)
                e['extra'] = dict(tec['rivers'][river])
                att = tec['combat']['edge'].get(river, {}).get('attack')
                if att and att != [1, 1, 1]:
                    e['attack'] = att
            if spec.get('road'):
                need(spec['road'] in tec['roads'], 'not_covered', '地形表缺道路 ' + spec['road'])
                e['road'] = tec['roads'][spec['road']]
            edges_tec[key] = e
        edges.append([a, b, key])
    c = pack.get('counters')
    types, counters = dict(c['types']), dict(c['counters'])
    seen = {e['id'] for e in counters.values()}
    for p in snap['pieces']:
        if p['id'] in seen or p['hex'] is None or p['name'] is None:
            continue
        if p['name'] in c.get('by_name', {}):
            counters['u' + p['id']] = dict(id=p['id'], name=p['name'], type=c['by_name'][p['name']])
        elif p['category'] == 'supply' and p['side'] and p['hex'] in tiles:
            types['dump:' + p['side']] = dict(kind='dump', side=p['side'])
            counters['dump' + p['id']] = dict(id=p['id'], name=p['name'], type='dump:' + p['side'])
    return dict(label=pack.id + ' ' + hx['region']['name'] + ' ' + state, weather=column, first=first,
                terrain=terrain, edges_tec=edges_tec, hexes=tiles, edges=edges, types=types, counters=counters,
                trace=hx.get('trace', {}), bases=hx.get('bases', {}), airspace=hx.get('airspace', {}),
                noncombat=hx.get('noncombat', []), dead=hx.get('dead', {}), hip=hx.get('hip', []),
                trainbusting=pack.param('trainbusting'), reserved_T={})


class World(object):
    """一份存档加一个数据包。构造失败说明规则计算对这份存档不可用，原因在错误码里。"""

    def __init__(self, save, pack='auto', state=None, first=None, snapshot=None):
        self.snap = snapshot or reader.read_save(save, pack)
        self.pack = pack if isinstance(pack, base.Pack) else base.open_pack(pack, save)
        need(self.pack, 'no_pack', '这个模组没有数据包，规则计算不可用', module=self.snap['module'])
        need(self.pack.meta.get('adapter') == 'vassal_gbii', 'adapter', '数据包没有声明可用的规则计算适配器')
        from native import segment
        from board import Board
        from .field_ops import Field, ring, distance
        self.ring, self.distance = ring, distance
        try:
            self.board = Board(segment.read(str(save))[1])
        except ValueError as e:
            raise PerceptionError('adapter', '规则计算读不了这份存档：' + str(e))
        self.observed = weather.read(self.snap, self.pack)
        region = self.pack.get('hexes')['region'].get('weather_region')
        seen = self.observed['ground'].get(region)
        self.state = state or (seen['state'] if seen else None)
        need(self.state, 'not_covered', '读不出当前天气，请用 state 指定', region=region)
        self.state_basis = 'inferred' if state and (not seen or seen['state'] != state) else 'observed'
        self.profile = build_profile(self.pack, self.snap, self.state, first)
        self.field = Field(self.board, self.profile, {}, strict=False)
        self.field.static = True
        self.field.refresh()
        self.limit = self.pack.param('stack_limit_re')
        self.pieces = {p['id']: p for p in self.snap['pieces']}
        self.tiles = self.field.tiles

    # ---- 公共辅助 ----

    def key(self, unit):
        f = self.field
        if unit in f.profiles:
            return unit
        if unit in f.ids:
            return f.ids[unit]
        need(unit in self.pieces, 'bad_request', '盘面上没有这枚算子 ' + str(unit))
        raise PerceptionError('not_covered', '这枚算子没有登记印刷数值，无法计算', unit=unit,
                              name=self.pieces[unit]['name'])

    def inside(self, hexes):
        out = sorted(self.tiles) if hexes is None else list(hexes)
        bad = [h for h in out if h not in self.tiles]
        need(not bad, 'not_covered', '这些格没有地形数据：' + '、'.join(map(str, bad)), hexes=bad,
             region=self.pack.get('hexes')['region'])
        return out

    def side(self, side):
        need(side in self.pack.sides, 'bad_request', '阵营须为 ' + ' 或 '.join(self.pack.sides))
        return side

    def gaps(self, hexes=None):
        """影响计算可信度的缺项：未登记数值的算子、区域外的邻格。"""
        f = self.field
        near = set(self.tiles)
        for h in self.tiles:
            near.update(self.ring(h))
        scope = near if hexes is None else {x for h in hexes for x in [h] + self.ring(h)}
        loose = [p for p in self.snap['pieces'] if p['hex'] in scope and p['category'] in ('ground', 'air', 'masked', 'other')
                 and p['id'] not in f.ids and p['id'] not in self.profile['noncombat']]
        out = []
        if loose:
            out.append('区域内或邻格有 %d 枚算子没有印刷数值，未计入 ZOC、战力和堆叠：%s' % (
                len(loose), '、'.join('%s@%s' % (p['name'] or '遮蔽', p['hex']) for p in loose[:12])
                + ('…' if len(loose) > 12 else '')))
        if f.missing:
            out.append('数据包登记但盘面上不存在或名称不符的算子：' + '、'.join(sorted(f.missing)))
        edge = sorted({x for h in (self.tiles if hexes is None else hexes) for x in self.ring(h)} - set(self.tiles))
        if edge:
            out.append('相邻的 %d 个格没有地形数据，经这些格的路径、ZOC 和进攻未计入' % len(edge))
        if self.state_basis == 'inferred':
            out.append('天气状态 %s 是调用方指定的假设，不是盘面读数' % self.state)
        return out

    def wrap(self, tool, data, basis, rules, assumptions=(), hexes=None, extra=()):
        return base.result(tool, data, basis, self.snap, self.pack, files=('counters', 'terrain', 'hexes', 'rules', 'weather'),
                           rules=rules, assumptions=assumptions, gaps=list(extra) + self.gaps(hexes))

    def names(self, ids):
        return [dict(id=i, name=self.pieces[i]['name'], category=self.pieces[i]['category'])
                for i in ids if i in self.pieces and self.pieces[i]['category'] in ('ground', 'air', 'other', 'masked')]

    def guard(self, fn, *a, **k):
        try:
            return fn(*a, **k)
        except ValueError as e:
            raise PerceptionError('not_covered', '规则计算拒绝：' + str(e))

    # ---- 04.05 ----

    def control(self, hexes=None):
        hexes = self.inside(hexes)
        rows = {}
        for h in hexes:
            c = self.guard(self.field.control, h, self.limit)
            c['unknown'] = self.names(c['unknown'])
            rows[h] = c
        return self.wrap('control', dict(weather=self.state, limit=self.limit, hexes=rows),
                         dict(weather=self.state_basis, limit='module_data', hexes='derived'),
                         ['ocs:4.5', 'ocs:4.8'], ['ZOC 未扣除移动阶段被己方单位抵消的情形（4.5b）'], hexes)

    def unit(self, unit):
        k = self.key(unit)
        return self.wrap('unit', dict(key=k, stats=self.guard(self.field.stats, k), printed=self.field.profiles[k]),
                         dict(key='observed', stats='derived', printed='module_data'), ['ocs:5', 'ocs:12.6'])

    # ---- 04.06 ----

    def moves(self, unit, target=None):
        k = self.key(unit)
        f = self.field
        need(f.profiles[k]['kind'] in GROUND, 'bad_request', '只有地面单位可查移动')
        st = self.guard(f.stats, k)
        ways = self.guard(f.route, k)
        rows = {}
        for h, v in sorted(ways.items()):
            if target and h != target:
                continue
            rows[h] = dict(v, stack_ok=v['stack_re'] <= self.limit, enemy_zoc=bool(f.zoc(h, st['side'], False)),
                           legal_stop=v['stack_re'] <= self.limit)
        data = dict(unit=k, hex=st['hex'], mode=st['mode'], mobility=st['mobility'], ma=st['ma'], mp_left=st['mp_left'],
                    weather=self.state, reachable=rows)
        if target:
            self.inside([target])
            data['target'] = target
            data['target_reachable'] = target in rows
        basis = dict(unit='observed', hex='observed', mode='observed', mobility='module_data', ma='derived',
                     mp_left='derived', weather=self.state_basis, reachable='derived', target='observed',
                     target_reachable='derived')
        return self.wrap('moves', data, {x: basis[x] for x in data}, ['ocs:6.1', 'ocs:6.2', 'ocs:4.5a', 'ocs:4.8'],
                         ['只算机动：不查燃油、补给可付和模式切换', '敌方位置按当前盘面，不含反应和拦截',
                          '未计 6.1c 的最少移动一格',
                          '按静止盘面判 ZOC 抵消（4.5b）：格内有本方战斗单位即视为抵消，不考虑该单位稍后是否移动'])

    # ---- 04.07 ----

    def reach(self, unit, legs=None, mode=None):
        k = self.key(unit)
        f = self.field
        need(f.profiles[k]['kind'] in GROUND, 'bad_request', '只有地面单位可查移动')
        presets = self.pack.get('rules')['legs']
        if isinstance(legs, str):
            need(legs in presets and legs != 'note', 'bad_request', '未知的多段预设 ' + legs,
                 presets=sorted(x for x in presets if x != 'note'))
            legs = presets[legs]
        legs = list(legs or presets['two_turns'])
        need(all(isinstance(x, (int, float)) and 0 < x <= 1 for x in legs) and len(legs) <= 8, 'bad_request',
             'legs 为 1 到 8 段的 MA 比例，每段在 (0,1] 内')
        need(mode in (None, 'combat', 'move'), 'bad_request', 'mode 取 combat 或 move')
        found = self.guard(f.reach, k, legs, mode, self.limit)
        by_leg = {}
        for h, v in found.items():
            by_leg.setdefault(str(v['leg']), []).append(h)
        st = f.stats(k)
        data = dict(unit=k, start=st['hex'], legs=legs, mode=mode or st['mode'], weather=self.state,
                    reachable={h: found[h] for h in sorted(found)}, by_leg={n: sorted(v) for n, v in sorted(by_leg.items())})
        return self.wrap('reach', data, dict(unit='observed', start='observed', legs='inferred', mode='inferred',
                                             weather=self.state_basis, reachable='derived', by_leg='derived'),
                         ['ocs:6.1', 'ocs:6.2', 'ocs:4.5a', 'ocs:4.8', 'ocs:5.7b'],
                         ['legs 是调用方假定的各段可用 MA 比例，不代表这些阶段一定能动',
                          '敌我位置、天气、DG 和补给在各段之间保持当前盘面不变',
                          '首段用当前剩余 MP，之后各段用该面印刷 MA；不查燃油',
                          '段间只能停在不超堆叠的格，leg 为最早到达的段号', '未计 6.1c 的最少移动一格'])

    # ---- 04.08 ----

    def supply(self, side):
        side = self.side(side)
        net = self.guard(self.field.supply_net, side)
        extra = []
        if not net['certified']:
            extra.append('追补给线网络未认证（区域资料没有 trace_complete），trace 结果只说明区域内路径，不得据此判定断补')
        if not net['trace_sources']:
            extra.append('该方没有登记追补给线源点，trace 为未知')
        net['weather'] = self.state
        basis = dict(side='observed', dumps='observed', hqs='derived', trace_sources='module_data', certified='module_data',
                     units='derived', draw_cover='derived', no_on_map='derived', no_trace='derived', weather=self.state_basis)
        return self.wrap('supply', net, basis, ['ocs:12.3a', 'ocs:12.3b', 'ocs:12.3c', 'ocs:12.6', 'ocs:4.5a'],
                         ['补给路径一律按 normal 列计费（Movement TEC 注）', '只算路径可达，不扣预留，不判内部库存',
                          '按静止盘面判 ZOC 抵消（4.5b）：格内有本方战斗单位即视为抵消'],
                         extra=extra)

    # ---- 04.10 ----

    def air(self, side, hexes=None):
        side = self.side(side)
        targets = sorted(self.tiles) if hexes is None else list(hexes)
        for h in targets:
            self.guard(self.distance, h, h)
        cover = self.field.air_cover(side, targets, self.pack.param('patrol_radius'))
        region = self.pack.get('hexes')['region'].get('weather_region')
        cover['flight'] = self.observed['flight'].get(region)
        loose = [p for p in self.snap['pieces'] if p['category'] == 'air' and p['side'] == side
                 and p['map'] == self.pack.meta['maps']['main'] and p['id'] not in self.field.ids]
        extra = []
        if loose:
            extra.append('%d 枚该方航空算子没有印刷航程或没有格号，未计入' % len(loose))
        if cover['flight'] is None:
            extra.append('读不出飞行状态')
        basis = dict(side='observed', planes='derived', cover='derived', patrol='derived', patrol_radius='module_data',
                     flight='observed')
        return self.wrap('air', cover, basis, ['ocs:14.1', 'ocs:14.4c'],
                         ['只按基地到目标的格距与印刷航程比较，不判任务资格、整备、基地容量和拦截'], hexes=[], extra=extra)

    # ---- 04.11 ----

    def strength(self, hex, side):
        side = self.side(side)
        self.inside([hex])
        loc = self.guard(self.field.local, hex, side)
        loc['unknown'] = self.names(loc['unknown'])
        loc['crt'] = None
        if loc['attackers'] and loc['defenders'] and loc['line']:
            from analysis_tools import calculate
            crt = {}
            for name, att in zip(('low', 'high'), loc['attack']):
                r = calculate(dict(att=att, **{'def': loc['defense'], 'ar_a': int(loc['ar_attack']),
                                               'ar_d': int(loc['ar_defense']), 'terrain': loc['line'],
                                               'hedgehog': int(loc['fort'])}))
                crt[name] = dict(odds=r['odds'], attacker_p_mandatory=r['attacker']['p_mandatory'],
                                 defender_p_mandatory=r['defender']['p_mandatory'],
                                 attacker_expected_mandatory=r['attacker']['expected_mandatory'],
                                 defender_expected_mandatory=r['defender']['expected_mandatory'])
            loc['crt'] = crt
        loc['weather'] = self.state
        basis = {k: 'derived' for k in loc}
        basis.update(hex='observed', attacker='observed', defender='observed', terrain='module_data', line='module_data',
                     fort='observed', defenders='observed', unmapped_neighbours='unknown', unknown='unknown',
                     weather=self.state_basis)
        return self.wrap('strength', loc, basis, ['ocs:9.4', 'ocs:9.4e', 'CB/GBII Combat TEC', 'OCS 4.3 CRT'],
                         ['所有相邻可参战单位全部投入，攻防双方都付足补给', '上下限对应守方选格内地形或格边地形',
                          '领队取各方最高 AR；不含奇袭之外的选择、支援火力和空中任务',
                          'crt 由 analysis_tools 按普通战斗给出，只供比较，不是结算'], hexes=[hex])


def passable(world, a, b, mob, side=None):
    """a→b 对该移动类型是否可通行（当前天气，道路可用）。"""
    f = world.field
    full = 1e9
    return math.isfinite(f.cost(a, b, mob, side=side, allmp=full))
