"""04.01 盘面读取器 / 04.15 可见与未知状态。

把一份 VSAV 读成统一快照：全部算子的 ID、名称、所在图、坐标、格号、阵营、类别、原生状态和可见性。
读法只依赖 VASSAL 存档的通用编码；阵营、类别、格号换算、状态图层含义全部来自数据包。
没有数据包时仍能读出原始字段，其余标为未知。
"""
from pathlib import Path
import re
import zipfile

from . import base
from .base import PerceptionError, need

SCHEMA = 'ocs-perception/snapshot/1'
BS = chr(92)


def _segment():
    from native import segment   # ocs-vassal-turn/scripts/segment.py，经 vassal/native.py 引入
    return segment


def traits(row):
    """把一枚算子的类型串和状态串按 trait 对齐。返回 (trait 列表, 状态列表)，对不齐返回 None。"""
    body = row.split('/', 2)[2].replace(BS + '/', '%')
    if 'piece;' not in body:
        return None
    definition, face = body.rsplit('piece;', 1)
    if '/' not in face:
        return None
    parts = definition.split('\t')
    vals = face.split('/', 1)[1].split('\t')
    if len(parts) != len(vals):
        return None
    return [p.split(';') for p in parts[:-1]], [v.rstrip(BS) for v in vals[:-1]]


def inventory(g, segment):
    """全部算子及其所在堆。与 segment.inventory 的字段相同，但接受空堆和任意图层号的堆。"""
    parents = {}
    for uid, row in g.items():
        if segment.stack(row):
            parts = segment.state(row).split(';')
            if not parts[-1].startswith('@@'):
                raise ValueError('unsupported stack ' + uid)
            for n, p in enumerate(parts[3:-1]):
                parents[p] = (uid, n)
    for uid, row in g.items():
        if segment.stack(row) or 'piece;' not in row:
            continue
        face = row.rsplit('piece;', 1)[1].replace(BS + '/', '\x00').split('/', 1)[0].replace('\x00', '/').split(';')
        parent, level = parents.get(uid, (None, None))
        yield dict(id=uid, location=segment.position(row), stack=parent, bottom_index=level,
                   name=face[-1], base_art=face[-2] if len(face) > 1 else None)


def piece_view(row):
    """通用 trait 解读：遮蔽、隐藏、归属方、图层值和属性。不依赖任何模组。"""
    out = dict(masked_by=None, hidden_by=None, owners=[], layers={}, props={}, parsed=True)
    pair = traits(row)
    if pair is None:
        out['parsed'] = False
        return out
    for t, raw in zip(*pair):
        kind = t[0].lstrip(BS)
        if kind == 'obs':
            access = next((x for x in t if x.startswith('sides:')), '')
            out['owners'] = [x for x in access.split(':')[1:] if x]
            who = raw.split(';')[0]
            if who not in ('null', ''):
                out['masked_by'] = who
        elif kind == 'hide':
            access = next((x for x in t if x.startswith('sides:')), '')
            out['owners'] = out['owners'] or [x for x in access.split(':')[1:] if x]
            who = raw.split(';')[0]
            if who not in ('null', ''):
                out['hidden_by'] = who
        elif kind == 'emb2' and len(t) > 16:
            m = re.match(r'-?\d+', raw)
            if m:
                out['layers'][t[4]] = dict(value=int(m.group()), images=[x.replace('%', '/') for x in t[16].split(',')])
        elif kind == 'PROP' and len(t) > 1 and t[1]:
            out['props'][t[1].replace('%', '/')] = raw
    return out


def grid(pack):
    """按数据包声明的换算方式返回 (map, x, y) -> 格号 的函数。未声明或不认识的换算方式返回 None。"""
    g = (pack.meta.get('grid') if pack else None) or {}
    if g.get('adapter') != 'gbii_abc':
        return None
    from board import printed
    box = g.get('calibrated', {})

    def locate(name, x, y):
        if name != g.get('map'):
            return None
        if box and not (box['x'][0] <= x < box['x'][1] and box['y'][0] <= y < box['y'][1]):
            return None
        return printed((name, x, y))
    return locate


def native_state(pack, row, name):
    """原生状态字段。含义表在 vassal/board.py（GBII 的图层标签），只在数据包声明该适配器时使用。"""
    if not pack or pack.meta.get('adapter') != 'vassal_gbii':
        return None
    from board import fields, face_values
    try:
        return face_values(fields(row, name))
    except (ValueError, IndexError, KeyError):
        return None


def classify(pack, name, state):
    for rule in pack.meta.get('categories', []):
        if 'name' in rule and not re.search(rule['name'], name):
            continue
        if 'state' in rule and rule['state'] not in (state or {}):
            continue
        return rule['category']
    return 'other'


def side_of(pack, owners, name):
    """归属方先看算子自身的可见权限，其次看名称规则。返回 (阵营, 依据)。"""
    for side, d in pack.meta['sides'].items():
        if set(owners) & set(d.get('owners', [])):
            return side, 'owners'
    for side, d in pack.meta['sides'].items():
        if name == d.get('supply') or (d.get('name') and re.search(d['name'], name)):
            return side, 'name'
    return None, None


def master(pack):
    """算子主数据索引：按 ID 和按名称。"""
    c = (pack.get('counters') if pack else None) or {}
    by_id = {e['id']: (alias, e) for alias, e in c.get('counters', {}).items()}
    return by_id, c.get('by_name', {}), c.get('types', {})


def read_save(path, pack='auto', viewer=None):
    """读一份 VSAV。pack 可为 Pack、目录、id、'auto' 或 None。viewer 给出本方时，对方遮蔽的算子只留位置。"""
    path = Path(path)
    need(path.exists(), 'unreadable', '存档不存在', path=str(path))
    segment = _segment()
    try:
        rows = segment.read(str(path))[1]
    except (ValueError, KeyError, zipfile.BadZipFile, OSError) as e:
        raise PerceptionError('unreadable', '不是可读的 VASSAL 存档：' + str(e), path=str(path))
    need(not any(r.startswith('LOG\t') for r in rows), 'unreadable', '这是 VLOG，请给 VSAV', path=str(path))
    info = base.module_info(path)
    if not isinstance(pack, base.Pack):
        pack = base.open_pack(pack, path)
    need(viewer is None or (pack and viewer in pack.sides), 'bad_request', 'viewer 须为数据包里的阵营')
    try:
        g = segment.index(rows)
        units = list(inventory(g, segment))
    except (ValueError, IndexError) as e:
        raise PerceptionError('unreadable', '存档的堆编码不受支持：' + str(e), path=str(path))
    locate = grid(pack)
    by_id, by_name, _ = master(pack)
    main = pack.meta.get('maps', {}).get('main') if pack else None
    phase = None
    prefix = (pack.meta.get('clock') or {}).get('row_prefix') if pack else None
    if prefix:
        tr = [r for r in rows if r.startswith(prefix)]
        if len(tr) == 1:
            m = re.match(r'(\d+)', tr[0][len(prefix):])
            phase = int(m.group(1)) if m else None
    pieces, hidden = [], 0
    for u in units:
        row = g[u['id']]
        view = piece_view(row)
        name = u['name']
        unknown = []
        try:
            loc, x, y = u['location']
            where, x, y = loc.replace(BS + '/', '/'), int(x), int(y)
        except ValueError:
            where, x, y = None, None, None
            unknown.append('position')
        state = native_state(pack, row, name)
        if state is None:
            state = {}
            unknown.append('state')
        side, side_basis = side_of(pack, view['owners'], name) if pack else (None, None)
        category = classify(pack, name, state) if pack else 'unclassified'
        visibility = 'hidden' if view['hidden_by'] else 'masked' if view['masked_by'] else 'visible'
        if viewer and visibility == 'hidden' and side != viewer:
            hidden += 1      # 对方隐藏的算子在本方视角下不存在，只计数
            continue
        hexname = locate(where, x, y) if locate else None
        if hexname is None and (where == main or not pack):
            unknown.append('hex')
        if not pack:
            unknown += ['side', 'category']
        elif side is None and category in ('ground', 'air', 'transport', 'supply'):
            unknown.append('side')
        known = u['id'] in by_id or name in by_name
        if pack and category in ('ground', 'air') and not known:
            unknown.append('printed')
        p = dict(id=u['id'], name=name, art=u['base_art'], map=where, x=x, y=y, hex=hexname, side=side,
                 side_basis=side_basis, owners=view['owners'], category=category, stack=u['stack'],
                 stack_index=u['bottom_index'], state=state, layers={k: v['value'] for k, v in view['layers'].items()},
                 visibility=visibility, unknown=unknown)
        if known:
            p['alias'] = by_id[u['id']][0] if u['id'] in by_id else None
            p['type'] = by_id[u['id']][1]['type'] if u['id'] in by_id else by_name[name]
        if viewer and visibility == 'masked' and side != viewer:
            # 对方遮蔽：只知道那里有一枚算子，身份和状态未知。
            p.update(name=None, art=None, state={}, layers={}, category='masked', unknown=['identity', 'state', 'printed'])
            p.pop('alias', None)
            p.pop('type', None)
        pieces.append(p)
    stamp = pack.stamp() if pack else None
    if stamp:
        stamp['module_version'] = pack.meta['module']['version']
        stamp['save_version'] = (info or {}).get('version')   # 存档可能由旧版模组保存
    snap = dict(schema=SCHEMA, source=dict(path=str(path), sha256=base.sha(path)), module=info,
                pack=stamp, viewer=viewer,
                clock=dict(phase=phase, source='module turn tracker' if phase is not None else None),
                pieces=pieces)
    snap['unknown'] = unknown_summary(snap, hidden)
    return snap


def unknown_summary(snap, hidden=0):
    """04.15：哪些信息是未知的，各有多少。数量为零的项也列出，表示已检查。"""
    out = dict(no_pack=snap['pack'] is None, phase=snap['clock']['phase'] is None, hidden_from_viewer=hidden,
               masked=0, no_hex=0, no_side=0, no_state=0, no_printed=0)
    for p in snap['pieces']:
        out['masked'] += p['visibility'] == 'masked'
        out['no_hex'] += 'hex' in p['unknown']
        out['no_side'] += 'side' in p['unknown']
        out['no_state'] += 'state' in p['unknown']
        out['no_printed'] += 'printed' in p['unknown']
    return out


def select(snap, map=None, hex=None, side=None, category=None, name=None, ids=None, limit=None):
    out = []
    for p in snap['pieces']:
        if map and p['map'] != map:
            continue
        if hex and p['hex'] != hex:
            continue
        if side and p['side'] != side:
            continue
        if category and p['category'] != category:
            continue
        if name and (p['name'] is None or name.lower() not in p['name'].lower()):
            continue
        if ids and p['id'] not in ids:
            continue
        out.append(p)
        if limit and len(out) >= limit:
            break
    return out


def summary(snap):
    """各图、各方、各类别的数量，供快速核对。"""
    maps, cats = {}, {}
    for p in snap['pieces']:
        maps[p['map']] = maps.get(p['map'], 0) + 1
        key = (p['side'] or '-') + '/' + p['category']
        cats[key] = cats.get(key, 0) + 1
    return dict(source=snap['source'], module=snap['module'], pack=snap['pack'], clock=snap['clock'],
                pieces=len(snap['pieces']), by_map=maps, by_side_category=cats, unknown=snap['unknown'])


def master_of(pack, piece):
    """04.02：一枚算子的主数据。没有登记返回 None。"""
    by_id, by_name, types = master(pack)
    if piece['id'] in by_id:
        return dict(types[by_id[piece['id']][1]['type']], type=by_id[piece['id']][1]['type'], match='id')
    if piece.get('name') in by_name:
        return dict(types[by_name[piece['name']]], type=by_name[piece['name']], match='name')
    return None
