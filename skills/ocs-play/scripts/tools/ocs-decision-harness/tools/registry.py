"""OCS harness 工具注册表。Python 3.6+，标准库加可选的 jsonschema。

读取工具目录、按 ToolSpec 和分级规则校验、按层级/阶段/权限/模组筛选、导出各登记表。
本模块只读文件，不调用任何工具；调用见 invoke.py。
"""
import copy
import csv
import json
import os
import re
import zipfile
import xml.etree.ElementTree as ET
from collections import OrderedDict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SIDE = ['read', 'compute', 'simulate', 'plan_write', 'execute']
PERM = ['none', 'plan_only', 'execute']
SOP_TABLE = ROOT / 'memory-design' / 'sop.csv'

try:
    import jsonschema
except ImportError:  # 另一套 Python 没装 jsonschema 时退回内置校验
    jsonschema = None


def read(path):
    return json.loads(Path(path).read_text('utf-8-sig'), object_pairs_hook=OrderedDict)


# JSON Schema 校验 ---------------------------------------------------------
# 目录里的 Schema 只允许用下面这些关键字，保证有无 jsonschema 结论一致。
CHECKS = {'type', 'enum', 'const', 'required', 'properties', 'additionalProperties', 'items', 'minItems', 'maxItems',
          'minLength', 'maxLength', 'pattern', 'minimum', 'maximum', 'oneOf', 'anyOf', '$ref', 'definitions'}
NOTES = {'title', 'description', 'default', 'examples', '$schema', '$id'}
TYPES = {'object': dict, 'array': list, 'string': str, 'boolean': bool, 'null': type(None)}


def is_type(v, t):
    if t == 'integer':
        return isinstance(v, int) and not isinstance(v, bool)
    if t == 'number':
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    return isinstance(v, TYPES[t])


def mini(v, s, path, root, out):
    if '$ref' in s:
        ref = s['$ref']
        if not ref.startswith('#/definitions/') or ref[14:] not in root.get('definitions', {}):
            out.append(dict(path=path, message='无法解析 ' + ref))
            return
        s = root['definitions'][ref[14:]]
    t = s.get('type')
    if t is not None and not any(is_type(v, x) for x in (t if isinstance(t, list) else [t])):
        out.append(dict(path=path, message='类型应为 {}'.format(t)))
        return
    if 'const' in s and v != s['const']:
        out.append(dict(path=path, message='应等于 {}'.format(json.dumps(s['const'], ensure_ascii=False))))
    if 'enum' in s and v not in s['enum']:
        out.append(dict(path=path, message='应取 {} 之一'.format(json.dumps(s['enum'], ensure_ascii=False))))
    for key in ('oneOf', 'anyOf'):
        if key in s:
            hits = 0
            for sub in s[key]:
                errs = []
                mini(v, sub, path, root, errs)
                hits += not errs
            if hits == 0 or (key == 'oneOf' and hits > 1):
                out.append(dict(path=path, message='不符合 {} 的任何一种写法'.format(key) if hits == 0
                                else '同时符合 oneOf 的多种写法'))
    if isinstance(v, str):
        if len(v) < s.get('minLength', 0):
            out.append(dict(path=path, message='不能为空' if s['minLength'] == 1 else '长度不足'))
        if 'maxLength' in s and len(v) > s['maxLength']:
            out.append(dict(path=path, message='超过最大长度'))
        if 'pattern' in s and not re.search(s['pattern'], v):
            out.append(dict(path=path, message='不符合格式 ' + s['pattern']))
    if is_type(v, 'number'):
        if 'minimum' in s and v < s['minimum']:
            out.append(dict(path=path, message='不能小于 {}'.format(s['minimum'])))
        if 'maximum' in s and v > s['maximum']:
            out.append(dict(path=path, message='不能大于 {}'.format(s['maximum'])))
    if isinstance(v, list):
        if len(v) < s.get('minItems', 0):
            out.append(dict(path=path, message='至少 {} 项'.format(s['minItems'])))
        if 'maxItems' in s and len(v) > s['maxItems']:
            out.append(dict(path=path, message='至多 {} 项'.format(s['maxItems'])))
        if isinstance(s.get('items'), dict):
            for i, x in enumerate(v):
                mini(x, s['items'], '{}/{}'.format(path, i), root, out)
    if isinstance(v, dict):
        for k in s.get('required', []):
            if k not in v:
                out.append(dict(path=path, message='缺少必填字段 ' + k))
        props = s.get('properties', {})
        extra = s.get('additionalProperties', True)
        for k, x in v.items():
            if k in props:
                mini(x, props[k], '{}/{}'.format(path, k), root, out)
            elif extra is False:
                out.append(dict(path=path, message='不认识的字段 ' + k))
            elif isinstance(extra, dict):
                mini(x, extra, '{}/{}'.format(path, k), root, out)


def validate(value, schema, engine=None):
    """返回 [{path, message}]，空表示通过。engine 取 mini 可强制用内置校验。"""
    if jsonschema is None or engine == 'mini' or os.environ.get('OCS_TOOLS_VALIDATOR') == 'mini':
        out = []
        mini(value, schema, '', schema, out)
        return out
    out = []
    for e in sorted(jsonschema.Draft7Validator(schema).iter_errors(value), key=lambda e: list(map(str, e.absolute_path))):
        out.append(dict(path=''.join('/' + str(p) for p in e.absolute_path), message=e.message))
    return out


def unknown_keywords(schema, found=None):
    """列出 Schema 里内置校验不支持的关键字。"""
    found = set() if found is None else found
    if isinstance(schema, dict):
        for k, v in schema.items():
            if k in ('properties', 'definitions'):
                for sub in (v.values() if isinstance(v, dict) else []):
                    unknown_keywords(sub, found)
            elif k in ('items', 'additionalProperties'):
                unknown_keywords(v, found)
            elif k in ('oneOf', 'anyOf'):
                for sub in v:
                    unknown_keywords(sub, found)
            elif k not in CHECKS and k not in NOTES:
                found.add(k)
    return found


# 目录 --------------------------------------------------------------------
def merge(base, over):
    """对象逐层合并，其余（含数组）整体替换。"""
    out = copy.deepcopy(base)
    for k, v in over.items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else copy.deepcopy(v)
    return out


def sop_segments(table=None):
    """时序表：节点号 → segment。时序表可替换，只要求有 sop 和 segment 两列。"""
    with Path(table or SOP_TABLE).open(encoding='utf-8-sig', newline='') as f:
        return OrderedDict((int(r['sop']), r['segment']) for r in csv.DictReader(f))


class Registry(object):
    def __init__(self, extra=None, root=None, discover=True):
        self.root = Path(root or ROOT)
        self.rules = read(HERE / 'rules.json')
        self.modules = read(HERE / 'modules.json')
        self.schema = read(HERE / 'toolspec.schema.json')
        self.levels = OrderedDict((x['level'], x) for x in self.rules['side_effects'])
        self.codes = [e['code'] for e in self.rules['errors']]
        self.tools = OrderedDict()
        self.origin = {}
        self.problems = []
        self.files = []
        for f in self.catalog_files(extra, discover):
            self.add_file(f)

    def catalog_files(self, extra, discover):
        files = []
        if discover:
            files += sorted((HERE / 'catalog').glob('*.json'))
            files += [f for f in sorted(self.root.glob('*/toolspec.json')) if f.parent.resolve() != HERE]
            files += [Path(p) for p in os.environ.get('OCS_TOOL_CATALOGS', '').split(os.pathsep) if p]
        for p in ([extra] if isinstance(extra, (str, Path)) else list(extra or [])):
            p = Path(p)
            files += sorted(p.glob('*.json')) if p.is_dir() else [p]
        return files

    def add_file(self, path):
        path = Path(path)
        self.files.append(str(path))
        try:
            data = read(path)
            if not (isinstance(data, dict) and isinstance(data.get('tools'), list)):
                raise ValueError('目录文件须是带 tools 数组的对象')
            if not isinstance(data.get('defaults', {}), dict):
                raise ValueError('defaults 须是对象')
        except (OSError, ValueError) as e:
            self.problems.append(dict(file=str(path), tool=None, errors=[str(e)]))
            return
        for raw in data['tools']:
            name = raw.get('name') if isinstance(raw, dict) else None
            if not isinstance(raw, dict):
                self.problems.append(dict(file=str(path), tool=None, errors=['登记项须是对象']))
                continue
            spec = self.complete(merge(data.get('defaults', {}), raw))
            errors = self.check(spec)
            if not errors and name in self.tools:
                errors = ['工具名重复，已由 {} 登记'.format(self.origin[name])]
            if errors:
                self.problems.append(dict(file=str(path), tool=name, errors=errors))
            else:
                self.tools[name] = spec
                self.origin[name] = str(path)

    def complete(self, spec):
        """按副作用级别补默认策略。"""
        level = self.levels.get(spec.get('side_effect'))
        if level and isinstance(spec.get('policy', {}), dict):
            base = dict(level['policy'], idempotent=spec.get('side_effect') in ('read', 'compute'),
                        concurrency=dict(mode='parallel'))
            spec['policy'] = merge(base, spec.get('policy', {}))
        return spec

    def check(self, spec):
        """一份完整登记项的全部问题。先过 ToolSpec，再过分级规则和引用检查。"""
        errors = ['{} {}'.format(e['path'] or '/', e['message']) for e in validate(spec, self.schema)]
        if errors:
            return errors
        level = self.levels[spec['side_effect']]
        scopes = sorted(set(w['scope'] for w in spec['writes']) - set(level['allowed_scopes']))
        if scopes:
            errors.append('{} 级别不允许写入范围 {}'.format(spec['side_effect'], '、'.join(scopes)))
        if spec['dice'] not in level['allowed_dice']:
            errors.append('{} 级别不允许 dice={}'.format(spec['side_effect'], spec['dice']))
        perms = spec['permissions']
        if PERM.index(perms['min_permission']) < PERM.index(level['min_permission']):
            errors.append('{} 级别的 min_permission 至少为 {}'.format(spec['side_effect'], level['min_permission']))
        policy = spec['policy']
        if spec['side_effect'] == 'execute':
            if policy['retries']:
                errors.append('execute 级别不得自动重试，retries 必须为 0')
            if perms['approval'] != 'player':
                errors.append('execute 级别的 approval 必须为 player')
        if policy['retries'] and not (policy['idempotent'] and level['auto_retry']):
            errors.append('只有幂等且级别允许的工具才能设 retries')
        errors += ['retry_on 里有未知错误码 ' + c for c in policy.get('retry_on', []) if c not in self.codes]
        schema = spec['input']['schema']
        props = schema.get('properties', {})
        if schema.get('type') != 'object':
            errors.append('input.schema 顶层 type 必须是 object')
        for where in ('input', 'output'):
            sch = spec[where].get('schema')
            if sch is None:
                continue
            bad = unknown_keywords(sch)
            if bad:
                errors.append('{}.schema 用了不支持的关键字 {}'.format(where, '、'.join(sorted(bad))))
            elif jsonschema is not None:
                try:
                    jsonschema.Draft7Validator.check_schema(sch)
                except jsonschema.SchemaError as e:
                    errors.append('{}.schema 不是合法的 JSON Schema：{}'.format(where, e.message))
        if 'example' in spec['input'] and not errors:
            errors += ['input.example {} {}'.format(e['path'] or '/', e['message'])
                       for e in validate(spec['input']['example'], schema)]

        def known(param, where):
            if param not in props:
                errors.append('{} 引用了 input.schema 里没有的参数 {}'.format(where, param))
        inv = spec['invoke']
        if inv['kind'] == 'cli':
            if not (self.root / inv['script']).is_file():
                errors.append('找不到脚本 ' + inv['script'])
            for a in inv['argv']:
                if isinstance(a, dict):
                    known(a['param'], 'invoke.argv')
                else:
                    for p in re.findall(r'\{(\w+)\}', a):
                        known(p, 'invoke.argv')
            if 'stdin' in inv:
                known(inv['stdin'], 'invoke.stdin')
        elif inv['kind'] == 'python':
            if not (self.root / inv.get('sys_path', '.')).is_dir():
                errors.append('找不到目录 ' + inv.get('sys_path', '.'))
            if inv['pass'] != 'kwargs':
                known(inv['pass'], 'invoke.pass')
        if not (self.root / spec['source']['path']).exists():
            errors.append('找不到实现文件 ' + spec['source']['path'])
        for w in spec['writes']:
            if w['target'].startswith('param:'):
                known(w['target'][6:], 'writes.target')
        conc = policy['concurrency']
        if conc['mode'] == 'serial':
            if not conc.get('key'):
                errors.append('serial 并发须给 key')
            for k in conc.get('key', []):
                known(k, 'policy.concurrency.key')
        for k in spec.get('scheduler', {}).get('args', {}):
            known(k, 'scheduler.args')
        ids = set(m['id'] for m in self.modules['modules']) | {'*'}
        errors += ['compat.modules 里有未建档的模组 ' + m['module'] for m in spec['compat']['modules']
                   if m['module'] not in ids]
        rules = set(r['id'] for r in self.modules['rulesets']) | {'*'}
        errors += ['compat.rules 里有未建档的规则集 ' + r for r in spec['compat']['rules'] if r not in rules]
        return errors

    # 模组 ----------------------------------------------------------------
    def module_profile(self, module):
        """module 可以是档案 id、VMOD 路径，或 {name, version}。认不出返回 None。"""
        if isinstance(module, dict):
            name, version = module.get('name'), module.get('version')
        elif str(module).lower().endswith('.vmod'):
            with zipfile.ZipFile(str(module)) as z:
                meta = ET.fromstring(z.read('moduledata'))
            name, version = meta.findtext('name'), meta.findtext('version')
        else:
            return next((m for m in self.modules['modules'] if m['id'] == module), None)
        return next((m for m in self.modules['modules'] if m['name'] == name and m['version'] == version), None)

    def module_status(self, spec, module):
        """工具在该模组上的状态：verified、declared、unsupported 或 None（没有登记）。"""
        profile = self.module_profile(module)
        rows = spec['compat']['modules']
        hit = next((m for m in rows if profile and m['module'] == profile['id']), None) or \
            next((m for m in rows if m['module'] == '*'), None)
        return hit['status'] if hit else None

    # 筛选 ----------------------------------------------------------------
    def why_not(self, spec, level=None, role=None, segment=None, sop=None, sop_table=None, permission=None,
                module=None, rules=None, max_side_effect=None, side_effect=None, group=None, status=('available',),
                text=None, verified_only=False, callable_only=False):
        """返回该工具被筛掉的原因列表；空表示保留。没给的条件不参与筛选。"""
        why = []
        perms = spec['permissions']
        if role and role not in perms['roles']:
            why.append('role')
        if level and perms['levels'] != '*' and level not in perms['levels']:
            why.append('level')
        if permission and PERM.index(perms['min_permission']) > PERM.index(permission):
            why.append('permission')
        if sop is not None and segment is None:
            segment = sop_segments(sop_table).get(int(sop), '?')
        if segment and spec['phases']['segments'] != '*' and segment not in spec['phases']['segments']:
            why.append('phase')
        if module:
            st = self.module_status(spec, module)
            if st in (None, 'unsupported') or (verified_only and st != 'verified'):
                why.append('module')
        if rules and '*' not in spec['compat']['rules'] and rules not in spec['compat']['rules']:
            why.append('rules')
        if max_side_effect and SIDE.index(spec['side_effect']) > SIDE.index(max_side_effect):
            why.append('side_effect')
        if side_effect and spec['side_effect'] not in ([side_effect] if isinstance(side_effect, str) else side_effect):
            why.append('side_effect')
        if group and spec['group'] != group:
            why.append('group')
        if status and 'all' not in status and spec['status'] not in status:
            why.append('status')
        if callable_only and spec['invoke']['kind'] == 'manual':
            why.append('not_callable')
        if text and text.lower() not in (spec['name'] + spec['title'] + spec['summary']).lower():
            why.append('text')
        return why

    def select(self, fmt='brief', explain=False, **criteria):
        """筛选器。返回可直接输出的 JSON 对象。"""
        for key, allowed in (('level', self.rules['levels']), ('role', list(self.rules['roles'])),
                             ('permission', PERM), ('max_side_effect', SIDE)):
            if criteria.get(key) and criteria[key] not in allowed:
                raise ValueError('{} 应取 {}'.format(key, '、'.join(allowed)))
        if criteria.get('module') and not self.module_profile(criteria['module']):
            note = '模组未建档，只保留不依赖模组的工具'
        else:
            note = None
        kept, dropped = [], []
        for spec in self.tools.values():
            why = self.why_not(spec, **criteria)
            if why:
                dropped.append(dict(name=spec['name'], reasons=why))
            else:
                kept.append(self.render(spec, fmt, criteria.get('module')))
        out = OrderedDict(criteria=OrderedDict((k, v) for k, v in sorted(criteria.items()) if v is not None and v is not False),
                          count=len(kept), tools=kept)
        if note:
            out['note'] = note
        if explain:
            out['excluded'] = dropped
        if self.problems:
            out['catalog_problems'] = len(self.problems)
        return out

    def render(self, spec, fmt='brief', module=None):
        if fmt == 'full':
            return spec
        if fmt == 'names':
            return spec['name']
        if fmt == 'model':
            text = spec['summary']
            if spec['limits']:
                text += ' 限制：' + '；'.join(spec['limits'])
            return OrderedDict(name=spec['name'], description=text, input_schema=spec['input']['schema'])
        if fmt != 'brief':
            raise ValueError('format 取 brief、model、full、names')
        out = OrderedDict(name=spec['name'], version=spec['version'], title=spec['title'], summary=spec['summary'],
                          group=spec['group'], status=spec['status'], side_effect=spec['side_effect'],
                          dice=spec['dice'], writes=sorted(set(w['scope'] for w in spec['writes'])),
                          min_permission=spec['permissions']['min_permission'],
                          approval=spec['permissions']['approval'], segments=spec['phases']['segments'],
                          preconditions=[p['text'] for p in spec['phases']['preconditions']],
                          verification=spec['verification']['method'], limits=spec['limits'],
                          callable=spec['invoke']['kind'] != 'manual')
        if module:
            out['module_status'] = self.module_status(spec, module)
        return out

    # 登记表 --------------------------------------------------------------
    def table(self, kind):
        rows = []
        if kind == 'side_effects':
            return [OrderedDict((k, x[k] if not isinstance(x[k], list) else '、'.join(x[k]))
                                for k in ('level', 'title', 'rule', 'allowed_scopes', 'allowed_dice', 'min_permission',
                                          'auto_retry')) for x in self.rules['side_effects']]
        if kind == 'errors':
            return [OrderedDict(e) for e in self.rules['errors']]
        if kind == 'modules':
            return [OrderedDict(id=m['id'], name=m['name'], version=m['version'], rules='、'.join(m['rules']),
                                evidence=m['evidence']) for m in self.modules['modules']]
        for s in self.tools.values():
            n = s['name']
            if kind == 'audit':
                mods = ['任意' if m['module'] == '*' else m['module'] for m in s['compat']['modules']
                        if m['status'] != 'unsupported']
                rows.append(OrderedDict([
                    ('工具', '`{}`'.format(n)), ('能力', s['title']),
                    ('副作用', self.levels[s['side_effect']]['title']),
                    ('写入范围', '、'.join(sorted(set(w['scope'] for w in s['writes']))) or '无'),
                    ('适用模组', '、'.join(mods)), ('核验', s['verification']['method']),
                    ('状态', s['status'])]))
            elif kind == 'catalog':
                rows.append(OrderedDict(name=n, version=s['version'], status=s['status'], side_effect=s['side_effect'],
                                        title=s['title'], source=s['source']['path'], summary=s['summary']))
            elif kind == 'compat':
                for m in s['compat']['modules']:
                    rows.append(OrderedDict(name=n, rules='、'.join(s['compat']['rules']), module=m['module'],
                                            status=m['status'], runtime='、'.join(s['compat']['runtime']),
                                            note=m.get('note', '')))
            elif kind == 'phases':
                seg = s['phases']['segments']
                rows.append(OrderedDict(name=n, segments=seg if seg == '*' else '、'.join(seg),
                                        preconditions='；'.join('{}（{}）'.format(p['text'], p['checked_by'])
                                                               for p in s['phases']['preconditions'])))
            elif kind == 'permissions':
                p = s['permissions']
                rows.append(OrderedDict(name=n, roles='、'.join(p['roles']),
                                        levels=p['levels'] if p['levels'] == '*' else '、'.join(p['levels']),
                                        min_permission=p['min_permission'], approval=p['approval']))
            elif kind == 'writes':
                for w in s['writes'] or [dict(scope='', target='', mode='')]:
                    rows.append(OrderedDict(name=n, side_effect=s['side_effect'], dice=s['dice'], scope=w['scope'],
                                            target=w['target'], mode=w['mode'], note=w.get('note', '')))
            elif kind == 'verification':
                v = s['verification']
                rows.append(OrderedDict(name=n, method=v['method'], detail=v['detail'], command=v.get('command', ''),
                                        evidence=v.get('evidence', '')))
            elif kind == 'limits':
                rows.append(OrderedDict(name=n, limits='；'.join(s['limits']),
                                        uncovered='；'.join(s.get('uncovered', []))))
            elif kind == 'policy':
                p = s['policy']
                c = p['concurrency']
                rows.append(OrderedDict(name=n, timeout_s=p['timeout_s'], retries=p['retries'],
                                        idempotent=p['idempotent'],
                                        concurrency=c['mode'] + (':' + ','.join(c['key']) if c.get('key') else '')))
            else:
                raise ValueError('未知的表 ' + kind)
        return rows

    def source_problems(self):
        """登记的命令行子命令是否还在实现里。返回 [{script, registered_missing, unregistered}]。"""
        import subprocess
        import sys
        scripts = OrderedDict()
        for s in self.tools.values():
            inv = s['invoke']
            if inv['kind'] != 'cli' or inv['runtime'] != 'python' or s['status'] == 'external':
                continue
            first = next((x for x in inv['argv'] if isinstance(x, str)), '')
            if re.match(r'^[a-z][a-z0-9_]*$', first):
                scripts.setdefault(inv['script'], set()).add(first)
        out = []
        for script, mine in scripts.items():
            env = dict(os.environ, PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1')
            p = subprocess.run([sys.executable, '-B', str(self.root / script), '-h'], stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, env=env, timeout=60)
            m = re.search(r'\{([a-z0-9_,\s]+)\}', p.stdout.decode('utf8', 'replace'))
            actual = set(x.strip() for x in m.group(1).split(',')) if m else set()
            if not actual:
                out.append(dict(script=script, error='读不到子命令列表'))
            elif actual != mine:
                out.append(dict(script=script, registered_missing=sorted(mine - actual),
                                unregistered=sorted(actual - mine)))
        return out


def markdown(rows):
    if not rows:
        return ''
    cols = list(rows[0])
    def cell(v):
        return str(v).replace('|', '\\|').replace('\n', ' ')
    lines = ['| ' + ' | '.join(cols) + ' |', '|' + '---|' * len(cols)]
    lines += ['| ' + ' | '.join(cell(r[c]) for c in cols) + ' |' for r in rows]
    return '\n'.join(lines)


_default = None


def default():
    """进程内共用的注册表。目录文件改动后调用 reload()。"""
    global _default
    if _default is None:
        _default = Registry()
    return _default


def reload():
    global _default
    _default = None
    return default()
