"""按层级、阶段和权限给出本次请求可用的工具。

数据来源是工具目录（模块 05 在 tools/ 维护）。这里只定义读取接口：目录是一个 JSON，
顶层为列表或 {"tools": [...]}，每项至少有名称和副作用等级。字段别名在 policy.json 的 catalog 里配置。
认不出等级的工具一律不给。
"""
from .core import need, read


def _pick(entry, names):
    for n in names:
        if n in entry:
            return entry[n]
    return None


def _sop(spec):
    """sop 可写 [7, 8]、["7-9", 12] 或单个数字。返回集合；None 表示不限。"""
    if spec is None:
        return None
    out = set()
    for x in spec if isinstance(spec, list) else [spec]:
        if isinstance(x, str) and '-' in x:
            lo, hi = x.split('-', 1)
            out.update(range(int(lo), int(hi) + 1))
        else:
            out.add(int(x))
    return out


def _list(x):
    return None if x is None else list(x) if isinstance(x, (list, tuple)) else [x]


def load(source, pol):
    """读目录并归一化。source 是路径、列表或带 tools 的字典。"""
    doc = read(source) if isinstance(source, str) or hasattr(source, 'is_file') else source
    rows = doc.get('tools') if isinstance(doc, dict) else doc
    need(isinstance(rows, list), '工具目录须是列表或 {"tools": [...]}')
    cfg = pol['catalog']
    alias = {a: k for k, names in cfg['effects'].items() for a in names}
    out, seen = [], set()
    for e in rows:
        need(isinstance(e, dict), '工具目录的每一项须是对象')
        name = _pick(e, cfg['fields']['name'])
        need(isinstance(name, str) and name, '工具缺名称')
        need(name not in seen, '工具名重复 ' + name)
        seen.add(name)
        f = {k: _pick(e, names) for k, names in cfg['fields'].items()}
        out.append(dict(name=name, effect=alias.get(f['effect']), raw_effect=f['effect'],
                        levels=_list(f['levels']), sop=_sop(f['sop']),
                        permission=f['permission'] or 'plan_only', callers=_list(f['callers']) or ['model'],
                        status=f['status'] or 'available', modules=_list(f['modules']),
                        summary=f['summary'] or '', args=f['args']))
    return out


def select(catalog, role, level, sop, permission, pol, module=None, ours=True):
    """返回 (可用工具, 排除清单)。排除清单逐个写明原因，便于核对。"""
    order = ('plan_only', 'execute')
    need(permission in order, 'permission 取 execute 或 plan_only')
    offered, excluded = [], []
    for t in catalog:
        why = None
        if t['effect'] is None:
            why = 'unknown_effect'
        elif t['status'] != 'available':
            why = 'unavailable'
        elif 'model' not in t['callers']:
            why = 'caller'
        elif t['effect'] not in role['tool_effects']:
            why = 'role'
        elif t['levels'] is not None and level not in t['levels']:
            why = 'level'
        elif t['sop'] is not None and sop not in t['sop']:
            why = 'phase'
        elif order.index(t['permission']) > order.index(permission):
            why = 'permission'
        elif t['modules'] is not None and module not in t['modules']:
            why = 'module'
        elif not ours and t['effect'] not in pol['catalog']['opponent_segment']:
            why = 'not_our_segment'
        if why:
            excluded.append(dict(name=t['name'], why=why))
        else:
            offered.append({k: t[k] for k in ('name', 'effect', 'summary', 'args') if t[k] not in (None, '')})
    return offered, excluded
