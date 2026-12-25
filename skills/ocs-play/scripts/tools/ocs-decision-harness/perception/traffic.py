"""04.13 交通与侧翼分析：瓶颈、突破口、侧翼风险。只在有地形数据的区域内有效。"""
from . import world as W
from .base import need


def _spread(adj, sources, without=None, cut=None):
    seen = set(h for h in sources if h != without)
    todo = list(seen)
    while todo:
        h = todo.pop()
        for v in adj.get(h, ()):
            if v == without or v in seen or (cut and (h, v) in cut):
                continue
            seen.add(v)
            todo.append(v)
    return seen


def analyse(world, side, mob='truck', sources=None, legs=(1,)):
    need(mob in W.MOBS, 'bad_request', 'mob 取 ' + '、'.join(W.MOBS))
    side = world.side(side)
    foe = world.pack.other(side)
    f = world.field
    legs = list(legs)
    need(legs and len(legs) <= 4 and all(isinstance(x, (int, float)) and 0 < x <= 1 for x in legs), 'bad_request',
         'legs 为 1 到 4 段的 MA 比例')
    net = f.supply_net(side)
    if sources is None:
        sources = net['trace_sources'] or sorted({d['hex'] for d in net['dumps'].values()})
    sources = world.inside(sources)
    need(sources, 'bad_request', '没有登记追补给线源点或补给堆，请用 sources 指定交通起点')
    held = {h: f.control(h, world.limit) for h in world.tiles}
    blocked = {h for h, c in held.items() if c['units'][foe]}
    adj = {h: [v for v in f.edges[h] if v not in blocked and W.passable(world, h, v, mob, side)]
           for h in world.tiles if h not in blocked}
    reach = _spread(adj, sources)
    own = {h for h, c in held.items() if c['units'][side]}

    # 瓶颈格：去掉它以后，哪些原本连通的格与起点断开。
    choke = []
    for h in sorted(reach - set(sources)):
        lost = reach - _spread(adj, sources, without=h) - {h}
        if lost:
            choke.append(dict(hex=h, cuts=sorted(lost), cuts_own=sorted(lost & own),
                              cuts_units=sorted(k for x in lost & own for k in held[x]['units'][side]),
                              holder=held[h]['holder'], enemy_zoc=bool(held[h]['zoc_by'][foe])))
    # 瓶颈格边：桥、渡口等单一通道。
    edges, done = [], set()
    for a in sorted(reach):
        for b in adj.get(a, ()):
            if (b, a) in done or b not in reach:
                continue
            done.add((a, b))
            lost = reach - _spread(adj, sources, cut={(a, b), (b, a)})
            if lost:
                kind = [k for x, y, k in world.profile['edges'] if {x, y} == {a, b}][0]
                edges.append(dict(edge=[a, b], kind=kind, cuts=sorted(lost), cuts_own=sorted(lost & own)))

    # 突破口：与本方相邻的敌占格，按局部战力比排序；另列没有敌 ZOC 的空格通道。
    front = []
    for h in sorted(blocked):
        if not any(o in own for o in f.edges[h]):
            continue
        loc = f.local(h, side)
        behind = sorted(v for v in f.edges[h] if v not in own and v not in blocked)
        front.append(dict(hex=h, defenders=loc['defenders'], defense=loc['defense'], attack=loc['attack'],
                          ratio=loc['ratio'], line=loc['line'], fort=loc['fort'], from_hexes=sorted({r['hex'] for r in loc['attackers']}),
                          open_behind=[v for v in behind if not held[v]['zoc_by'][foe]], unmapped_neighbours=loc['unmapped_neighbours']))
    front.sort(key=lambda r: -(r['ratio'][1] if r['ratio'] else 0))
    lanes = sorted(h for h, c in held.items() if c['status'] in ('open', 'zoc') and not c['zoc_by'][foe]
                   and any(v in blocked for v in f.edges[h]))

    # 侧翼风险：敌方地面单位在 legs 段内能占到或以 ZOC 压到的本方交通线格。
    line = reach & (own | set(sources) | {h for c in choke for h in [c['hex']]} |
                    {h for row in net['units'].values() for h in [row['hex']]})
    for k, row in net['units'].items():     # 各单位到补给堆的实际取补路径
        for d in row['direct'][:1]:
            link = f.link(row['hex'], net['dumps'][d]['hex'], side, 'truck', 5)
            if link:
                line.update(link['path'])
    threats = {}
    for k, t in sorted(f.profiles.items()):
        if t['side'] != foe or t['kind'] not in W.GROUND or f.loc(k) not in world.tiles:
            continue
        if k in world.profile.get('stationary', []):
            continue
        st = f.stats(k)
        try:
            got = f.reach(k, legs, None, world.limit)
        except ValueError:
            continue
        for h, v in got.items():
            exerts = st['zoc'] if v['leg'] == 0 else t.get('capable', True)
            hits = [(h, 'occupy')] if v['leg'] > 0 and h in line and h not in own else []
            if exerts:
                hits += [(x, 'zoc') for x in f.edges[h] if x in line]
            for x, how in hits:
                row = threats.setdefault(x, dict(hex=x, by=[], earliest=None, own_units=held[x]['units'][side],
                                                 chokepoint=any(c['hex'] == x for c in choke)))
                if not any(b['unit'] == k and b['how'] == how for b in row['by']):
                    row['by'].append(dict(unit=k, how=how, leg=v['leg'], via=h))
                row['earliest'] = v['leg'] if row['earliest'] is None else min(row['earliest'], v['leg'])
    risks = sorted(threats.values(), key=lambda r: (r['earliest'], not r['chokepoint'], r['hex']))
    open_flank = sorted(h for h in own if any(v not in own and v not in blocked and not held[v]['zoc_by'][side]
                                              for v in f.edges[h]))
    unknown_flank = sorted(h for h in own if set(world.ring(h)) - set(world.tiles))
    complete = bool(world.pack.get('hexes')['region'].get('complete'))
    data = dict(side=side, mobility=mob, weather=world.state, sources=sources, complete=complete, connected=sorted(reach),
                cut_off=sorted(own - reach), chokepoints=choke, choke_edges=edges, front=front, lanes=lanes,
                flank=dict(legs=legs, line=sorted(line), threats=risks, open=open_flank, unknown=unknown_flank))
    basis = dict(side='observed', mobility='observed', weather=world.state_basis, sources='module_data',
                 complete='module_data', connected='derived',
                 cut_off='derived', chokepoints='derived', choke_edges='derived', front='derived', lanes='derived',
                 flank='derived')
    return world.wrap('traffic', data, basis, ['ocs:4.5a', 'ocs:6.2', 'ocs:12.3a', 'ocs:9.4'],
                      ['连通性按该移动类型在当前天气下可通行的格边计，敌占格不可通过，不计 MP 上限',
                       'complete 为 false 时区域数据不完整：瓶颈只在已数字化的格边内成立，区外可能另有绕行路线',
                       '突破口的战力比口径同 strength：相邻单位全部投入，不含奇袭、支援和补给',
                       '侧翼风险按敌方单位当前模式和 MA、legs 给出的段数计，本方不动；flank.threats 的 leg 为 0 表示现在就压着',
                       'flank.unknown 是邻接无地形数据格的本方格：那一侧的威胁无法判断，不等于安全'])
