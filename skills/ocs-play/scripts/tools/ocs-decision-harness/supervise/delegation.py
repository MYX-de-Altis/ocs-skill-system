"""执行委托：读入、校验、批次解析。Python 3.6+。

委托结构见 delegation.schema.json。批次由执行器定义，这里只按 scope.fields 的字段映射
读出动作名、涉及的单位、区域和预计费用，不解释它们的规则含义。
"""
import hashlib
import json
from pathlib import Path

import cond

HERE = Path(__file__).resolve().parent
SCHEMA = 'ocs-delegation/1'
RANK = ['L4', 'ORG', 'L3', 'L2', 'L1', 'L0']
VERDICTS = ('continue', 'wait', 'takeover', 'escalate', 'blocked')
FIELDS = dict(actions=['actions'], action=['action', 'type', 'kind'], units=['unit', 'units', 'piece', 'pieces'],
              areas=['to', 'hex', 'area', 'target'], cost=['cost'],
              ignore=['id', 'event', 'note', 'comment', 'label', 'text'])


def canon(x):
    return json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def digest(x):
    """与 loop/ledger.py 的 digest 相同：规范化 JSON 的 SHA-256 前 16 位。"""
    return hashlib.sha256(canon(x).encode('utf8')).hexdigest()[:16]


def read(name):
    with open(str(HERE / name), encoding='utf-8') as f:
        return json.load(f)


def stop_table(path=None):
    t = read('stop_events.json') if path is None else json.load(open(str(path), encoding='utf-8'))
    ids = [e.get('id') for e in t.get('events', [])]
    cond.need(t.get('schema') == 'ocs-stop-events/1' and all(ids) and len(set(ids)) == len(ids),
              '中止事件表须为 ocs-stop-events/1，条目 id 不重复')
    for e in t['events']:
        cond.check(e.get('when'), '中止事件 ' + e['id'] + ' 的 when')
        cond.need(e.get('verdict') in VERDICTS, '中止事件 ' + e['id'] + ' 的 verdict 取 ' + '、'.join(VERDICTS))
    return t


def authority(path=None):
    t = read('authority.json') if path is None else json.load(open(str(path), encoding='utf-8'))
    cond.need(t.get('schema') == 'ocs-authority/1' and isinstance(t.get('owners'), dict), '权限表须为 ocs-authority/1')
    return t


def fields(d):
    f = {k: list(v) for k, v in FIELDS.items()}
    f.update((d.get('scope') or {}).get('fields') or {})
    return f


def actions(batch, f):
    """把批次读成 [{action, units, areas, cost, raw}]。认不出动作名时 action 为 None。"""
    if isinstance(batch, dict):
        inner = next((batch[k] for k in f['actions'] if isinstance(batch.get(k), list)), None)
        batch = inner if inner is not None else [batch]
    if not isinstance(batch, list):
        batch = [batch]
    out = []
    for a in batch:
        row = dict(action=None, units=[], areas=[], cost={}, raw=a)
        if isinstance(a, str):
            row['action'] = a
        elif isinstance(a, dict):
            row['action'] = next((a[k] for k in f['action'] if isinstance(a.get(k), str)), None)
            for name in ('units', 'areas'):
                for k in f[name]:
                    v = a.get(k)
                    row[name] += [str(x) for x in (v if isinstance(v, list) else [v])
                                  if isinstance(x, (str, int)) and not isinstance(x, bool)]
            for k in f['cost']:
                if isinstance(a.get(k), dict):
                    row['cost'].update({n: v for n, v in a[k].items() if isinstance(v, (int, float))})
        out.append(row)
    return out


def substance(batch, f):
    """批次的实质内容：去掉编号、备注等不影响执行的键后再取指纹。动作顺序保留。"""
    def strip(x):
        if isinstance(x, dict):
            return {k: strip(v) for k, v in x.items() if k not in f['ignore']}
        if isinstance(x, list):
            return [strip(v) for v in x]
        return x.strip() if isinstance(x, str) else x
    return digest(strip(batch))


def asset_ids(d):
    return {a['id'] for a in d.get('assets') or [] if isinstance(a, dict) and a.get('id')}


def conds(d):
    """委托里的全部条件及其位置。"""
    out = []
    for n, c in enumerate((d.get('objective') or {}).get('criteria') or []):
        out.append(('objective.criteria[%d]' % n, c))
    for p in d.get('protect') or []:
        if 'keep' in p:
            out.append(('protect ' + str(p.get('id')) + '.keep', p['keep']))
    for s in (d.get('stops') or {}).get('extra') or []:
        out.append(('stops.extra ' + str(s.get('id')) + '.when', s.get('when')))
    for m in d.get('progress') or []:
        if 'cond' in (m.get('source') or {}):
            out.append(('progress ' + str(m.get('id')) + '.source.cond', m['source']['cond']))
    for name in ('expect', 'premises'):
        for e in d.get(name) or []:
            out.append(('{} {}.check'.format(name, e.get('id')), e.get('check')))
    for c in d.get('contingencies') or []:
        if 'when' in c:
            out.append(('contingencies ' + str(c.get('id')) + '.when', c['when']))
        for n, r in enumerate(c.get('requires') or []):
            out.append(('contingencies {}.requires[{}]'.format(c.get('id'), n), r))
    return out


def structure(d):
    """按 JSON Schema 校验。没有 jsonschema 时只查必填项和类型，并在结果里注明。"""
    try:
        import jsonschema
    except ImportError:
        bad = [k for k in read('delegation.schema.json')['required'] if k not in d]
        out = ['缺字段 ' + k for k in bad]
        if d.get('schema') != SCHEMA:
            out.append('schema 须为 ' + SCHEMA)
        return out, False
    schema = read('delegation.schema.json')
    schema.pop('$id', None)  # 相对的 $id 会让本地 $ref 被当成网址去解析
    v = jsonschema.Draft7Validator(schema)
    out = []
    for e in sorted(v.iter_errors(d), key=lambda e: list(e.absolute_path)):
        where = '/'.join(str(x) for x in e.absolute_path) or '(根)'
        out.append('{}：{}'.format(where, e.message[:200]))
    return out, True


def validate(d, table=None):
    """返回 {ok, problems, warnings, full}。full 为假表示本机没有 jsonschema，只做了部分结构检查。"""
    if not isinstance(d, dict):
        return dict(ok=False, problems=['委托须为对象'], warnings=[], full=False)
    problems, full = structure(d)
    warnings = []
    if problems:
        return dict(ok=False, problems=problems, warnings=warnings, full=full)
    for name in ('assets', 'limits', 'protect', 'progress', 'expect', 'premises', 'contingencies'):
        ids = [x['id'] for x in d.get(name) or []]
        dup = sorted({i for i in ids if ids.count(i) > 1})
        if dup:
            problems.append('{} 的 id 重复：{}'.format(name, '、'.join(dup)))
    for where, c in conds(d):
        try:
            cond.check(c, where)
        except ValueError as e:
            problems.append(str(e))
    metric_ids = {m['id'] for m in d.get('progress') or []}
    for where, c in conds(d):
        for m in sorted(_metric_names(c) - metric_ids):
            problems.append('{} 引用了未定义的指标 {}'.format(where, m))
    plans = {c['id'] for c in d.get('contingencies') or []}
    for e in d.get('expect') or []:
        if e.get('covered_by') and e['covered_by'] not in plans:
            problems.append('expect {} 的 covered_by 指向不存在的预案 {}'.format(e['id'], e['covered_by']))
    for m in d.get('progress') or []:
        if m['kind'] == 'reach' and 'target' not in m:
            problems.append('指标 {} 为 reach，须给 target'.format(m['id']))
        for x in m.get('expect') or []:
            if x.get('covered_by') and x['covered_by'] not in plans:
                problems.append('指标 {} 的 covered_by 指向不存在的预案 {}'.format(m['id'], x['covered_by']))
    for lim in d.get('limits') or []:
        if lim.get('reserve', 0) > lim['max']:
            problems.append('额度 {} 的 reserve 大于 max'.format(lim['id']))
        src = lim.get('source') or {}
        if src.get('mode') == 'pool' and 'baseline' not in src:
            problems.append('额度 {} 按池内余额计算，须给 baseline'.format(lim['id']))
    w = d.get('window') or {}
    if w.get('from') and w.get('to') and \
            (w['from']['turn'], w['from']['sop']) > (w['to']['turn'], w['to']['sop']):
        problems.append('window 的 from 晚于 to')
    own = asset_ids(d)
    banned = {u for p in d.get('protect') or [] for u in (p.get('forbid') or {}).get('units') or []}
    if own & banned:
        problems.append('这些资产既在授权清单里又被保护条件禁止动用：' + '、'.join(sorted(own & banned)))
    f = fields(d)
    scope = d.get('scope') or {}
    for c in d.get('contingencies') or []:
        for a in actions(c['batch'], f):
            extra = sorted(set(a['units']) - own)
            if extra:
                problems.append('预案 {} 动用了清单外的资产：{}'.format(c['id'], '、'.join(extra)))
            if scope.get('actions') is not None and a['action'] is not None and a['action'] not in scope['actions']:
                problems.append('预案 {} 的动作 {} 不在 scope.actions 内'.format(c['id'], a['action']))
    known = {e['id'] for e in (table or stop_table())['events']}
    st = d.get('stops') or {}
    for i in (st.get('use') or []) + (st.get('skip') or []):
        if i != '*' and i not in known:
            problems.append('stops 引用了公共表里没有的事件 ' + i)
    if d['issuer'] in ('self', 'issuer'):
        problems.append('issuer 须写上级计划键或层级')
    if not d.get('progress'):
        warnings.append('没有进度指标，停滞只能靠盘面指纹和重复批次判断')
    if not d.get('assets'):
        warnings.append('授权清单为空，任何引用单位的批次都会被拦下')
    if not d.get('objective'):
        warnings.append('没有写任务目标，上报时无法说明等待的代价')
    return dict(ok=not problems, problems=problems, warnings=warnings, full=full)


def _metric_names(c):
    if not isinstance(c, dict):
        return set()
    if 'metric' in c:
        return {c['metric']}
    out = set()
    for sub in (c.get('all') or []) + (c.get('any') or []) + ([c['not']] if 'not' in c else []):
        out |= _metric_names(sub)
    return out
