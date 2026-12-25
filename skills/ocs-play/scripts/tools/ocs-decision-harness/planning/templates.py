"""规划提示词模板的答复检查器。

模型按模板交回的 JSON 先过这里，再交调度器或有权方。检查三类问题：
  结构      必填字段、列表项字段、取值范围、互相引用
  核算越权  概率、成本、可用量这类数字必须写成 {"value":数, "source":"tool:…"}，引用工具的输出；
            答复里不得出现 verified、approved、legal 等自行宣布核算或批准结论的字段
  实质差异  备选方案之间至少有一个实质字段不同，只换措辞不算
检查器不判断方案好坏，也不替有权方做决定。
"""
import json
import os

from .plan import need, text

HERE = os.path.dirname(os.path.abspath(__file__))


def spec(path=None):
    with open(path or os.path.join(HERE, 'templates.json'), encoding='utf-8') as f:
        s = json.load(f)
    need(s.get('version') == 'ocs-templates/1', '模板规格格式有误')
    return s


def empty(v):
    return v is None or v == '' or v == [] or v == {}


def walk(obj, path):
    """按 a.b[].c 取值，返回 [(显示路径, 值)]。中途缺失的分支略过。"""
    rows = [('', obj)]
    for part in [p for p in path.split('.') if p]:
        many = part.endswith('[]')
        key = part[:-2] if many else part
        nxt = []
        for where, v in rows:
            if not isinstance(v, dict) or key not in v:
                continue
            here = (where + '.' if where else '') + key
            if many:
                if isinstance(v[key], list):
                    nxt += [('%s[%d]' % (here, n), x) for n, x in enumerate(v[key])]
            else:
                nxt.append((here, v[key]))
        rows = nxt
    return rows


def sourced(v):
    return (isinstance(v, dict) and isinstance(v.get('value'), (int, float)) and not isinstance(v.get('value'), bool)
            and text(v.get('source')) and v['source'].startswith('tool:'))


def scan(obj, s, where, out):
    """全文扫描：禁用字段和必须带工具来源的数字。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            here = (where + '.' if where else '') + k
            if k in s['forbidden_keys']:
                out.append('%s：模型不得自行宣布核算、批准或执行结论，这一项由工具、调度器或有权方给出' % here)
            if k in s['numeric_keys'] or any(k.startswith(p) for p in s['numeric_prefix']):
                if not sourced(v):
                    out.append('%s：概率、成本和可用量须写成 {"value":数,"source":"tool:…"}，引用工具输出' % here)
                continue
            scan(v, s, here, out)
    elif isinstance(obj, list):
        for n, v in enumerate(obj):
            scan(v, s, '%s[%d]' % (where, n), out)


def check(template, reply, s=None):
    """返回 {"ok":bool, "defects":[...]}。可直接登记为调度器的 check 工具的内核。"""
    s = s or spec()
    need(template in s['templates'], '未知模板 %s，可用：%s' % (template, '、'.join(sorted(s['templates']))))
    t = s['templates'][template]
    out = []
    if not isinstance(reply, dict):
        return dict(ok=False, defects=['答复须为 JSON 对象'])
    if reply.get('kind') != t['kind']:
        out.append('kind 须为 %s' % t['kind'])
    for k in t.get('required', []):
        if k not in reply or (empty(reply[k]) and k not in ('unknowns', 'unassigned', 'not_this_turn', 'unaffected',
                                                           'degrade', 'release', 'edges', 'reserve')):
            out.append('缺少 %s' % k)
    if 'evidence' in t.get('required', []) and not (isinstance(reply.get('evidence'), list) and reply.get('evidence')
                                                    and all(text(x) for x in reply['evidence'])):
        out.append('证据不足：evidence 须列出请求、检查点、规则条文或工具输出的编号')
    for path, keys in t.get('required_in', {}).items():
        for where, v in walk(reply, path):
            for k in keys:
                if not isinstance(v, dict) or k not in v:
                    out.append('%s 缺少 %s' % (where, k))
    for path, keys in t.get('each', {}).items():
        for where, v in walk(reply, path + '[]'):
            for k in keys:
                if not isinstance(v, dict) or v.get(k) in (None, ''):          # 空列表、空表是合法的“没有”
                    out.append('%s 缺少 %s' % (where, k))
    for path, n in t.get('min', {}).items():
        rows = walk(reply, path + '[]')
        if len(rows) < n:
            out.append('%s 至少 %d 项，当前 %d 项' % (path, n, len(rows)))
    for path, allowed in t.get('enum', {}).items():
        for where, v in walk(reply, path):
            if v not in allowed:
                out.append('%s 取值须为 %s，当前 %r' % (where, ' / '.join(allowed), v))
    for path in t.get('tool_ref', []):
        for where, v in walk(reply, path):
            if not (text(v) and v.startswith('tool:')):
                out.append('%s 须引用工具输出（tool:…），不能由模型自述' % where)
    for path in t.get('sourced', []):
        for where, v in walk(reply, path):
            if not sourced(v):
                out.append('%s 须写成 {"value":数,"source":"tool:…"}' % where)
    for rule in t.get('when', []):
        for where, v in walk(reply, rule['path']):
            if isinstance(v, dict) and v.get(rule['field']) in rule['is']:
                for k in rule['require']:
                    if empty(v.get(k)):
                        out.append('%s%s 为 %s 时须给出 %s' % (where + '.' if where else '', rule['field'], v[rule['field']], k))
    for path, fields in t.get('distinct', {}).items():
        seen = {}
        for where, v in walk(reply, path + '[]'):
            if not isinstance(v, dict):
                continue
            key = json.dumps([v.get(f) for f in fields], sort_keys=True, ensure_ascii=False)
            if key in seen:
                out.append('%s 与 %s 没有实质差异（%s 全部相同），只换措辞不算备选' % (where, seen[key], '、'.join(fields)))
            else:
                seen[key] = where
    for path, target in t.get('ref', {}).items():
        known = [v for _, v in walk(reply, target)]
        for where, v in walk(reply, path):
            if v not in known:
                out.append('%s 引用了不存在的 %s：%r' % (where, target, v))
    if t['decider'] != t['level'] and reply.get('for_decider') != t['decider'] and 'decider' not in t.get('required', []):
        out.append('这一层只能提建议：for_decider 须写 %s，由其决定是否采纳' % t['decider'])
    scan(reply, s, '', out)
    return dict(ok=not out, defects=out, template=template, kind=t['kind'])
