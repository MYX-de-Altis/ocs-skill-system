"""目标验收：按验收说明和事实快照推进目标状态，给出结构化证据。

step 是纯函数：(验收说明, 旧状态, 事实快照) → 新状态、证据、事件、待确认事项。
目标的状态只由这里和有权方的命令改变，不采信提出方案的模型对结果的说法。Python 3.6+。
"""
import copy
import json
from pathlib import Path

from evaluate import MET, UNMET, UNKNOWN, digest, evaluate, gaps, refs

HERE = Path(__file__).resolve().parent
VERSION = '0.1'
EVIDENCE_SCHEMA = 'ocs-acceptance/evidence/1'


def read(name):
    return json.loads((HERE / name).read_text('utf8'))


LIFE = read('lifecycle.json')
LEVELS = read('levels.json')
TERMINAL = tuple(LIFE['terminal'])
_VALIDATORS = {}


def need(ok, why):
    if not ok:
        raise ValueError(why)


def validator(name):
    if name not in _VALIDATORS:
        from jsonschema import Draft7Validator
        _VALIDATORS[name] = Draft7Validator(read(name))
    return _VALIDATORS[name]


def schema_errors(name, obj):
    out = []
    for e in sorted(validator(name).iter_errors(obj), key=lambda e: [str(p) for p in e.absolute_path]):
        out.append('/'.join(str(p) for p in e.absolute_path) + '：' + e.message[:200])
    return out


def tkey(p, default='end'):
    return (p['turn'], p['sop'], 1 if p.get('point', default) == 'end' else 0)


def crit_sha(c):
    """验收实质：改措辞（text）不算改条件。"""
    return digest({k: c[k] for k in ('condition', 'mode', 'hold', 'at', 'by', 'required', 'latch') if k in c})


def authority(spec):
    return spec.get('authority') or sorted({'player', spec.get('issued_by', 'player')})


def token(spec, cid, snapshot):
    """一次确认只对一个目标版本、一项条件、一个盘面有效。"""
    return digest([spec['id'], spec['rev'], cid, snapshot])


# 09.01 / 09.06–09.09　验收说明的校验 --------------------------------------
def validate_spec(spec, parent=None, levels=None):
    """返回缺陷列表，空表示合格。parent 给出时一并检查上级指定的条件（09.02）。"""
    bad = schema_errors('goal.schema.json', spec)
    if bad:
        return bad
    rule = (levels or LEVELS)['levels'].get(spec['level'], {})
    win = spec.get('window', {})
    dl = tkey(win['deadline']) if 'deadline' in win else None
    ids = [c['id'] for c in spec['criteria']]
    bad += ['验收项 id 重复：' + i for i in sorted(set(i for i in ids if ids.count(i) > 1))]
    for c in spec['criteria']:
        mode = c.get('mode', 'instant')
        if mode == 'hold' and 'hold' not in c:
            bad.append('{}：hold 须写 hold.until'.format(c['id']))
        if mode == 'at' and 'at' not in c:
            bad.append('{}：at 须写复查时点'.format(c['id']))
        for name, p in (('hold.until', c.get('hold', {}).get('until')), ('at', c.get('at')), ('by', c.get('by'))):
            if p and dl and tkey(p) > dl:
                bad.append('{}：{} 晚于目标期限'.format(c['id'], name))
    if 'from' in win and dl and tkey(win['from'], 'start') > dl:
        bad.append('window.from 晚于期限')
    for cid in spec.get('reopen', {}).get('watch', []):
        if cid not in ids:
            bad.append('reopen.watch 引用了不存在的验收项 ' + cid)
    if rule.get('need_parent') and 'parent' not in spec:
        bad.append('{} 目标须写上级 parent'.format(spec['level']))
    if rule.get('need_deadline') and dl is None:
        bad.append('{} 目标须写期限 window.deadline'.format(spec['level']))
    if rule.get('same_turn') and 'from' in win and dl and win['from']['turn'] != win['deadline']['turn']:
        bad.append('{} 目标的窗口须在同一游戏回合内'.format(spec['level']))
    if rule.get('need_milestone'):
        ms = [c for c in spec['criteria'] if c.get('milestone')]
        if not ms:
            bad.append('{} 目标至少要有一项里程碑（milestone）'.format(spec['level']))
        bad += ['里程碑 {} 须写期限 by，或目标写 window.deadline'.format(c['id']) for c in ms
                if 'by' not in c and dl is None]
    if rule.get('issuers') and spec.get('issued_by') not in rule['issuers']:
        bad.append('{} 的验收条件须由 {} 确定'.format(spec['level'], '、'.join(rule['issuers'])))
    if parent is not None:
        if rule.get('parent_levels') and parent['level'] not in rule['parent_levels']:
            bad.append('{} 的上级须是 {}'.format(spec['level'], '、'.join(rule['parent_levels'])))
        bad += check_inheritance(parent, spec)
    return bad


# 09.02　上级指定下级验收条件 ----------------------------------------------
def delegated(parent, child_id):
    return [d for d in parent.get('delegates', []) if d['to'] == child_id]


def inherit(parent, draft):
    """把上级指定的条件并进下级草案。同 id 的以上级为准，下级自己的条件保留。"""
    out = copy.deepcopy(draft)
    out.update(parent=parent['id'], parent_rev=parent['rev'])
    for d in delegated(parent, draft['id']):
        for field in ('criteria', 'fail_when'):
            given = [dict(copy.deepcopy(c), source='parent') for c in d.get(field, [])]
            names = {c['id'] for c in given}
            rest = [c for c in out.get(field, []) if c['id'] not in names]
            if given or rest:
                out[field] = given + rest
        if 'deadline' in d:
            win = out.setdefault('window', {})
            if 'deadline' not in win or tkey(win['deadline']) > tkey(d['deadline']):
                win['deadline'] = copy.deepcopy(d['deadline'])
    return out


def check_inheritance(parent, child):
    """下级只能加条件，不能删、不能放宽、不能推迟上级指定的条件。"""
    bad = []
    if child.get('parent') != parent['id']:
        return ['parent 应为 ' + parent['id']]
    ds = delegated(parent, child['id'])
    if ds and child.get('parent_rev') != parent['rev']:
        bad.append('上级目标已是第 {} 版，须重新继承（现为 {}）'.format(parent['rev'], child.get('parent_rev')))
    for d in ds:
        for field in ('criteria', 'fail_when'):
            mine = {c['id']: c for c in child.get(field, [])}
            for c in d.get(field, []):
                got = mine.get(c['id'])
                if got is None:
                    bad.append('缺少上级指定的{} {}'.format('验收项' if field == 'criteria' else '失败条件', c['id']))
                elif crit_sha(got) != crit_sha(c):
                    bad.append('上级指定的 {} 被改动'.format(c['id']))
                elif got.get('source') != 'parent':
                    bad.append('{} 须标明 source 为 parent'.format(c['id']))
        if 'deadline' in d:
            dl = child.get('window', {}).get('deadline')
            if dl is None or tkey(dl) > tkey(d['deadline']):
                bad.append('期限不得晚于上级指定的时点')
    return bad


# 状态 ---------------------------------------------------------------------
def blank():
    return dict(status='pending', latched=False, held_since=None, breaks=0, gaps=0)


def new_state(spec, clock=None):
    return dict(goal=spec['id'], rev=spec['rev'], level=spec['level'], status=spec.get('initial', 'active'),
                since=clock, criteria={c['id']: blank() for c in spec['criteria']}, reopened=0,
                termination=None, history=[], lost=[])


def move(state, to, event, clock, evidence=None, by='program'):
    """按转换表改状态。表里没有的转换一律拒绝。"""
    src = state['status']
    need(to in LIFE['transitions'].get(src, {}).get(event, []),
         '不允许的状态转换：{} --{}--> {}'.format(src, event, to))
    state['status'] = to
    state['history'].append(dict(at=clock, event=event, by=by, evidence=evidence, **{'from': src, 'to': to}))
    return dict(goal=state['goal'], event=event, to=to, at=clock, by=by, **{'from': src})


def check_facts(facts):
    bad = schema_errors('facts.schema.json', facts)
    need(not bad, '事实快照不合格：' + '；'.join(bad[:5]))


# 09.11　单项条件：即时、保持、定时复查 ------------------------------------
def judge(c, cs, facts, now, confirm, notes):
    """更新一项验收条件的状态，返回本次求值结果（已锁定的不再求值，返回 None）。"""
    clock = facts['clock']
    mode = c.get('mode', 'instant')
    if cs['latched']:
        return None
    if mode == 'at' and now < tkey(c['at']):
        cs['status'] = 'pending'
        return None
    r = evaluate(c['condition'], facts)
    s = r['status']
    if s == UNKNOWN and c['id'] in confirm:
        s = confirm[c['id']]['verdict']
        r['confirmed'] = confirm[c['id']]
    if mode == 'instant':
        cs['status'] = s
        if s == MET:
            cs.update(latched=c.get('latch', True), met_at=clock)
    elif mode == 'at':
        cs['status'] = s
        if s != UNKNOWN:
            cs.update(status=MET if s == MET else 'missed', latched=True, decided_at=clock,
                      late=now > tkey(c['at']))
    else:
        over = now >= tkey(c['hold']['until'])
        if s == MET:
            if not cs['held_since']:
                cs['held_since'] = clock
                notes.append(dict(note='hold_started', criterion=c['id']))
            cs['status'] = 'holding'
            if over:
                cs.update(status=MET, latched=True, met_at=clock)
        elif s == UNMET:
            if cs['held_since']:
                cs['breaks'] += 1
                cs['held_since'] = None
                notes.append(dict(note='hold_broken', criterion=c['id']))
            cs['status'] = UNMET
            if over:
                cs.update(status='missed', latched=True)
        else:
            if cs['held_since']:
                cs['gaps'] += 1
                notes.append(dict(note='hold_unverified', criterion=c['id']))
            cs['status'] = 'holding' if cs['held_since'] and not over else UNKNOWN
    if 'by' in c and now >= tkey(c['by']) and cs['status'] in (UNMET, 'pending'):
        cs.update(status='missed', latched=True)
    if cs['status'] == 'missed':
        notes.append(dict(note='criterion_missed', criterion=c['id'], milestone=bool(c.get('milestone'))))
    return r


def progress(spec, state):
    total = sum(c.get('weight', 1) for c in spec['criteria'])
    got = sum(c.get('weight', 1) for c in spec['criteria'] if state['criteria'][c['id']]['status'] == MET)
    return round(got / float(total), 4)


def summary(spec, state, facts, final):
    cs = state['criteria']
    out = dict(progress=progress(spec, state),
               met=[c['id'] for c in spec['criteria'] if cs[c['id']]['status'] == MET],
               open=[c['id'] for c in spec['criteria'] if cs[c['id']]['status'] != MET])
    ms = [dict(id=c['id'], status=cs[c['id']]['status'], by=c.get('by')) for c in spec['criteria']
          if c.get('milestone')]
    if ms:
        out['milestones'] = ms
    if spec.get('outcomes'):
        out['outcome'] = dict(name=None, provisional=not final, results=[])
        for o in spec['outcomes']:
            r = evaluate(o['condition'], facts)
            out['outcome']['results'].append(dict(name=o['name'], status=r['status'], result=r))
            if r['status'] == MET:
                out['outcome']['name'] = o['name']
            if r['status'] != UNMET:
                break
        if out['outcome']['name'] is None and out['outcome']['results'][-1]['status'] == UNKNOWN:
            out['outcome']['undetermined'] = True
    return out


def confirmations(spec, facts, given):
    """只采用口令对得上当前目标版本和盘面、由该项指定的确认人作出的确认。"""
    ok, stale = {}, []
    crits = {c['id']: c for c in spec['criteria']}
    for cid, c in sorted((given or {}).items()):
        want = token(spec, cid, facts['snapshot'])
        who = asked(crits[cid]) if cid in crits else None
        if cid in crits and c.get('token') == want and c.get('by') in who and c.get('verdict') in (MET, UNMET):
            ok[cid] = dict(verdict=c['verdict'], by=c['by'], token=want, note=c.get('note', ''))
        else:
            stale.append(cid)
    return ok, stale


def asked(c):
    """这项条件可以由谁确认。"""
    who = set()
    def walk(n):
        if 'informal' in n:
            who.add(n.get('ask', 'player'))
        for k in ('all', 'any', 'of'):
            for x in n.get(k, []):
                walk(x)
        if 'not' in n:
            walk(n['not'])
    walk(c['condition'])
    return sorted(who or {'player'})


# 09.13　重开判定 ----------------------------------------------------------
def reopen_check(spec, state, facts):
    """已达成的目标，条件丢失后要不要重新打开。只给判定，不改状态。"""
    if state['status'] != 'achieved':
        return dict(reopen=False, reason='not_achieved')
    rule = spec.get('reopen')
    if not rule:
        return dict(reopen=False, reason='no_rule')
    crits = {c['id']: c for c in spec['criteria']}
    results = {cid: evaluate(crits[cid]['condition'], facts) for cid in rule['watch']}
    lost = [cid for cid in rule['watch'] if results[cid]['status'] == UNMET]
    unsure = [cid for cid in rule['watch'] if results[cid]['status'] == UNKNOWN]
    out = dict(reopen=False, lost=lost, unsure=unsure, results=results, authority=authority(spec))
    until = rule.get('until') or spec.get('window', {}).get('deadline')
    if not lost:
        out['reason'] = 'unverified' if unsure else 'intact'
    elif until and tkey(facts['clock'], 'start') > tkey(until):
        out['reason'] = 'lost_after_window'
    elif state['reopened'] >= rule.get('max', 1):
        out['reason'] = 'limit'
    else:
        out.update(reopen=True, reason='condition_lost')
    return out


# 09.14　证据 --------------------------------------------------------------
def record(spec, state, facts, body):
    rec = dict(schema=EVIDENCE_SCHEMA, goal=spec['id'], goal_rev=spec['rev'], level=spec['level'],
               at=facts['clock'], snapshot=facts['snapshot'], provider=facts['provider'],
               evaluator=dict(name='acceptance', version=VERSION), independent=True,
               inputs=dict(spec=digest(spec), facts=digest(facts)))
    rec.update(body)
    rec['verdict'] = LIFE['verdict'][rec['to']]
    rec['id'] = 'ev-' + digest(rec)
    return rec


def termination(spec, state, cause, clock, **extra):
    cs = state['criteria']
    by = lambda *names: [c['id'] for c in spec['criteria'] if cs[c['id']]['status'] in names]
    out = dict(kind=state['status'], cause=cause, at=clock, met=by(MET), unmet=by(UNMET, 'missed', 'pending', 'holding'),
               unknown=by(UNKNOWN), progress=progress(spec, state),
               carry=[c['id'] for c in spec['criteria'] if c.get('required', True) and cs[c['id']]['status'] != MET])
    out.update(extra)
    return out


# 主入口 -------------------------------------------------------------------
def step(spec, state, facts, confirm=None, layers=None):
    """验收一次。返回 dict(state, evidence, events, notes, requests)。

    layers 可带同一批次的技术、规则、效果三层结果（见 layers.py），只随证据存档，不影响目标判定。
    """
    check_facts(facts)
    clock = facts['clock']
    now = tkey(clock, 'start')
    st = copy.deepcopy(state) if state else new_state(spec, clock)
    need(st['goal'] == spec['id'] and st['rev'] == spec['rev'], '状态与验收说明的目标或版本不符，改版请用 revise')
    before = st['status']
    ok, stale = confirmations(spec, facts, confirm)
    body = dict(criteria=[], fail_when=[], confirmations=sorted(ok.values(), key=lambda c: c['token']),
                stale_confirmations=stale, notes=[], **{'from': before})
    if layers:
        body['layers'] = layers
    events, cause = [], None
    win = spec.get('window', {})
    deadline = tkey(win['deadline']) if 'deadline' in win else None
    final = deadline is not None and now >= deadline

    if before == 'achieved':
        d = reopen_check(spec, st, facts)
        body['reopen'] = d
        if d['reopen']:
            for cid in d['lost']:
                st['criteria'][cid] = blank()
            st['reopened'] += 1
            st['lost'] = []
            cause = 'reopen'
        elif d.get('lost') and sorted(d['lost']) != st['lost']:
            st['lost'] = sorted(d['lost'])
            body['notes'].append(dict(note='lost', reason=d['reason'], criteria=d['lost']))
        to = 'active' if d['reopen'] else before
    elif before in TERMINAL or before == 'draft':
        body['skipped'] = 'terminal' if before in TERMINAL else 'draft'
        to = before
    elif 'from' in win and now < tkey(win['from'], 'start'):
        body['skipped'] = 'before_window'
        to = before
    else:
        for f in spec.get('fail_when', []):
            r = evaluate(f['condition'], facts)
            body['fail_when'].append(dict(id=f['id'], text=f.get('text', ''), status=r['status'], result=r))
        for c in spec['criteria']:
            cs = st['criteria'][c['id']]
            r = judge(c, cs, facts, now, ok, body['notes'])
            row = dict(id=c['id'], text=c.get('text', ''), required=c.get('required', True),
                       mode=c.get('mode', 'instant'), source=c.get('source', 'own'), status=cs['status'])
            if r is not None:
                row['result'] = r
            body['criteria'].append(row)
        req = [st['criteria'][c['id']]['status'] for c in spec['criteria'] if c.get('required', True)]
        got = progress(spec, st) > 0
        broke = any(n['note'] == 'hold_broken' for n in body['notes'])
        if any(f['status'] == MET for f in body['fail_when']):
            to, cause = 'failed', 'fail_condition'
        elif all(s == MET for s in req):
            to, cause = 'achieved', 'hold_complete' if before == 'holding' else 'met'
        elif 'missed' in req:
            to, cause = ('partial' if got else 'failed'), 'criterion_missed'
        elif final and any(s in (UNMET, 'pending', 'holding') for s in req):
            to, cause = ('partial' if got else 'expired'), 'deadline'
        elif UNKNOWN in req and all(s in (MET, UNKNOWN) for s in req):
            to, cause = 'awaiting', 'insufficient'
        elif 'holding' in req and all(s in (MET, 'holding') for s in req):
            to, cause = 'holding', 'hold_started'
        else:
            to = 'active'
            cause = ('hold_broken' if broke else 'condition_lost') if before == 'holding' else 'resumed'
        if final:
            body['late'] = now > deadline

    body['to'] = to
    body['summary'] = summary(spec, st, facts, final or to in TERMINAL)
    if to != before:
        ev = move(st, to, cause, clock)
        body['event'] = cause
        if to in TERMINAL and to != 'achieved':
            st['termination'] = termination(spec, st, cause, clock, late=bool(body.get('late')))
            body['termination'] = st['termination']
        elif to == 'active':
            st['termination'] = None
    rec = record(spec, st, facts, body)
    st['last_evidence'] = rec['id']
    if to != before:
        st['history'][-1]['evidence'] = rec['id']
        events.append(dict(ev, evidence=rec['id']))
    return dict(state=st, evidence=rec, events=events, notes=body['notes'], requests=requests(spec, st, rec))


def requests(spec, state, rec):
    """无法由程序判定的验收项，整理成给确认人的请示（09.16）。"""
    out = []
    if state['status'] in TERMINAL or state['status'] == 'draft':
        return out
    crits = {c['id']: c for c in spec['criteria']}
    for row in rec['criteria']:
        r = row.get('result')
        if r is None or r['status'] != UNKNOWN or 'confirmed' in r:
            continue
        g = gaps(r)
        c = crits[row['id']]
        out.append(dict(
            token=token(spec, row['id'], rec['snapshot']), goal=spec['id'], goal_rev=spec['rev'],
            level=spec['level'], title=spec['title'], criterion=row['id'], text=row['text'] or '；'.join(g['informal']),
            why='informal' if g['informal'] else 'missing_facts', to=asked(c), snapshot=rec['snapshot'],
            at=rec['at'], required=row['required'], known=refs(r), missing=g['missing'], informal=g['informal'],
            evidence=rec['id'], options=[MET, UNMET, 'defer'],
            decide_by=c.get('by') or c.get('hold', {}).get('until') or spec.get('window', {}).get('deadline')))
    return out


# 09.10 / 09.12　有权方的命令 ----------------------------------------------
def command(spec, state, cmd):
    """activate、cancel、reopen、revise。只有 authority 里的人能下。返回 dict(state, events)。"""
    op, who, clock = cmd.get('op'), cmd.get('by'), cmd.get('at')
    need(op in LIFE['by_authority'], '命令取 ' + '、'.join(LIFE['by_authority']))
    need(who in authority(spec), '{} 无权对目标 {} 下达 {}，有权方：{}'.format(
        who, spec['id'], op, '、'.join(authority(spec))))
    need(isinstance(clock, dict) and 'turn' in clock and 'sop' in clock, '命令须写时点 at')
    need(op == 'activate' or cmd.get('reason'), '须写明原因 reason')
    st = copy.deepcopy(state)
    if op == 'activate':
        ev = move(st, 'active', 'activate', clock, by=who)
    elif op == 'cancel':
        ev = move(st, 'cancelled', 'cancel', clock, by=who)
        st['termination'] = termination(spec, st, 'cancel', clock, by=who, reason=cmd['reason'])
    elif op == 'reopen':
        ev = move(st, 'active', 'reopen', clock, by=who)
        for cid, cs in st['criteria'].items():
            if cs['status'] != MET or cid in cmd.get('reset', []):
                st['criteria'][cid] = blank()
        st.update(termination=None, reopened=st['reopened'] + 1, lost=[])
    else:
        new = cmd.get('spec')
        need(isinstance(new, dict) and new.get('id') == spec['id'] and new.get('rev', 0) > spec['rev'],
             '改版须给同一目标、版本号更大的验收说明')
        bad = validate_spec(new)
        need(not bad, '新验收说明不合格：' + '；'.join(bad[:5]))
        old = {c['id']: crit_sha(c) for c in spec['criteria']}
        ev = move(st, 'draft' if st['status'] == 'draft' else 'active', 'revise', clock, by=who)
        keep = {}
        for c in new['criteria']:
            cs = st['criteria'].get(c['id'])
            same = cs and old.get(c['id']) == crit_sha(c) and cs['status'] == MET and cs['latched']
            keep[c['id']] = cs if same else blank()
        st.update(rev=new['rev'], criteria=keep, termination=None, lost=[])
    st['history'][-1]['reason'] = cmd.get('reason', '')
    return dict(state=st, events=[dict(ev, reason=cmd.get('reason', ''))])


# 09.06–09.09　多层一起验收 ------------------------------------------------
def step_all(specs, states, facts, confirm=None, layers=None):
    """自下而上验收一组目标，上级通过 goal 条件读到下级的验收状态。

    specs、states 以目标 id 为键；confirm 为 {目标 id: {验收项 id: 确认}}。返回 {目标 id: step 的结果}。
    """
    order = LEVELS['order']
    out = {}
    board = {gid: dict(status=s['status'], rev=s['rev']) for gid, s in (states or {}).items()}
    for gid in sorted(specs, key=lambda g: (order.index(specs[g]['level']), g)):
        view = dict(facts, goals=copy.deepcopy(board))
        view['complete'] = sorted(set(facts.get('complete', [])) | {'goals'})
        view['unknown'] = [u for u in facts.get('unknown', []) if u[0] != 'goals']
        res = step(specs[gid], (states or {}).get(gid), view, (confirm or {}).get(gid), (layers or {}).get(gid))
        board[gid] = dict(status=res['state']['status'], rev=res['state']['rev'],
                          progress=res['evidence']['summary']['progress'])
        out[gid] = res
    return out
