"""模型请求与答复：组装、校验、读点比对、转成调度器报回。

请求以调度器 MODEL 指令为核心。答复的业务字段就是调度器接受的报回字段；
信封字段（schema、id、read_point、basis、query）只在本层使用，报回前剥掉。
"""
import json
from pathlib import Path

import jsonschema

from . import toolset
from .core import HERE, SKILL, canon, digest, limits, need, read

REQUEST, REPLY = 'ocs.model.request/1', 'ocs.model.reply/1'
PAYLOAD = ('candidate', 'proposal', 'batch', 'done', 'escalate', 'wait', 'rulings', 'watch', 'input', 'cache_review',
           'delegation')
ENVELOPE = ('schema', 'id', 'read_point', 'basis', 'query')
PENDING_SKIP = ('evidence', 'watch', 'rejected')
KIND = dict(plan='plan', act='item', choice='choice')
_schemas = {}


def schema(name):
    if name not in _schemas:
        _schemas[name] = read(HERE / (name + '.schema.json'))
    return _schemas[name]


def target_kind(ins):
    return KIND.get(str(ins['question']['ident']['item']).split(':')[0], 'item')


def ours(state):
    """本环节是否由本方行动。先手未定或按规则双方参与的节点算本方可用。"""
    clock = state['clock']
    row = state['sop'][clock['sop']]
    if row['segment_actor'] == 'per_rule' or clock.get('first') is None:
        return True
    other = next(x for x in state['sides'] if x != clock['first'])
    return (clock['first'] if row['segment_actor'] == 'first' else other) == state['side']


# 读点 ------------------------------------------------------------------
def plan_versions(state):
    return {k: [p['status'], p['version']] for k, p in sorted(state['plans'].items())}


def read_point(ins, memory=None, plans=None):
    """这次请求所依据的版本：指令、盘面、时点、相关事实和上级计划版本，接了记忆库时加上它的读点。

    计划层的上级版本已在 question.facts 里（plan:键）。行动事项的提问不带上级版本，
    所以另记当时全部计划的状态和版本（plans），任何一份上级计划变了都算过期。
    """
    q = ins['question']
    rp = dict(instruction=ins['id'], snapshot=ins.get('snapshot'), clock=ins.get('clock'),
              facts=dict(q.get('facts') or {}), question=digest(q['ident']))
    if plans is not None:
        rp['plans'] = plans
    if memory:
        rp['memory'] = {k: memory[k] for k in ('seq', 'snapshot', 'rules_rev') if k in memory}
    rp['digest'] = digest(rp)
    return rp


def live_facts(state, ins):
    """按调度器取值的方式，从当前状态重取这次提问登记的事实。"""
    out = {}
    for k in ins['question'].get('facts') or {}:
        if k.startswith('plan:'):
            out[k] = state['plans'].get(k[5:], {}).get('version', 0)
        elif k == 'pending' and ins['question'].get('target') == 'pending':
            p = state.get('pending')
            out[k] = digest({a: b for a, b in p.items() if a not in PENDING_SKIP}) if p else None
        else:
            out[k] = state['facts'].get(k)
    return out


def stale(request, state, memory=None):
    """请求发出后有什么变了。返回差异列表，空表示答复仍对得上当前局面。"""
    rp, ins = request['read_point'], request['instruction']
    cur = state.get('open') or {}
    diff = []

    def cmp(field, was, now):
        if was != now:
            diff.append(dict(field=field, was=was, now=now))
    cmp('instruction', rp['instruction'], cur.get('id'))
    cmp('snapshot', rp['snapshot'], state.get('snapshot'))
    cmp('clock', rp['clock'], state.get('clock'))
    now = live_facts(state, ins)
    for k, was in sorted(rp['facts'].items()):
        cmp('fact:' + k, was, now.get(k))
    if 'plans' in rp:
        cur_plans = plan_versions(state)
        for k in sorted(set(rp['plans']) | set(cur_plans)):
            cmp('plan:' + k, rp['plans'].get(k), cur_plans.get(k))
    if 'memory' in rp:
        if memory is None:
            diff.append(dict(field='memory', was=rp['memory'], now=None, unchecked=True))
        else:
            for k, was in sorted(rp['memory'].items()):
                cmp('memory.' + k, was, memory.get(k))
    return diff


# 请求 ------------------------------------------------------------------
def build(ins, state, roles, pol, order=None, catalog=None, used=None, turn=None):
    """由调度器 MODEL 指令和当前状态组装请求。order 是 wire.order 的备料结果，可没有。"""
    need(ins and ins.get('kind') == 'MODEL', '只有 MODEL 指令才组装模型请求')
    level = ins['level']
    need(level in roles['levels'], '职责表没有层级 ' + str(level))
    role = roles['levels'][level]
    need(role['profile'] == ins['profile'], '指令的 profile 与职责表不符：{} / {}'.format(ins['profile'], role['profile']))
    kind = target_kind(ins)
    order = order or {}
    files = {k: str(v) for k, v in (order.get('files') or {}).items()}
    mat = dict(folder=order.get('folder'), files=files)
    for k in ('context_profile', 'context_error', 'note'):
        if order.get(k):
            mat[k] = order[k]
    memory, chars = None, 0
    ctx = files.get('context')
    if ctx and Path(ctx).is_file():
        packet = read(ctx)
        memory = packet.get('read_point')
        chars = len(json.dumps(packet, ensure_ascii=False, separators=(',', ':')))
        mat.update(context_result=str(packet.get('result')), context_missing=list(packet.get('missing') or []))
    lim = limits(pol, level)
    mat['chars'] = chars
    if chars > lim['context_chars']:
        mat.update(oversize=True, advice='输入超过 context_chars。先按摘要模板压缩，或用记忆库 context 的 --budget 重新组装；'
                                         '硬约束、待决和规则缺口不得删')
    rp = read_point(ins, memory, plan_versions(state) if kind == 'item' else None)
    tools = []
    final_only = bool(turn and turn.get('final_only'))
    if catalog is not None and not final_only:
        tools = toolset.select(catalog, role, level, state['clock']['sop'], state['permission'], pol,
                               state.get('module'), ours(state))[0]
    modes = ['decide', 'escalate', 'wait'] + (['query'] if tools else [])
    cite = sorted(ins['changed']) if ins['grounds'] == 'fact' else \
        list(ins['new_evidence']) if ins['grounds'] == 'counterexample' else []
    fields = list(role['outputs'])
    if 'cache_review' not in ins and 'cache_review' in fields:
        fields.remove('cache_review')
    req = dict(
        schema=REQUEST, id=ins['id'],
        scope=dict(game=state['game'], side=state['side'], sides=list(state['sides']), branch=state['branch'],
                   permission=state['permission'], module=state.get('module'), scenario=state.get('scenario'),
                   trial=bool(state.get('links', {}).get('trial')), plans=sorted(state['plans'])),
        instruction=ins,
        role=dict(level=level, profile=role['profile'], skill=role['skill'], template=str(SKILL / role['template']),
                  decides=role['decides'], reads=role.get('reads', []), must_not=role['must_not'],
                  outputs=role['outputs'], escalate_to=role.get('escalate_to', '')),
        target=dict(focus=ins['focus'], kind=kind, item=state['items'].get(ins['focus']) if kind == 'item' else None,
                    pending=state.get('pending') if kind == 'choice' else None),
        why=dict(grounds=ins['grounds'], changed=ins['changed'], new_evidence=ins['new_evidence'],
                 reason=ins['reason'], remaining=ins['remaining'], last_attempt=ins['remaining'] <= 1),
        materials=mat, tools=tools,
        limits=dict(max={k: lim[k] for k in ('tool_rounds', 'tool_calls', 'requests', 'tokens', 'seconds')},
                    used=dict(used or {})),
        reply=dict(schema=REPLY, id=ins['id'], read_point=rp['digest'], modes=modes, fields=fields,
                   owed_rulings=[e['id'] for e in ins['escalations']], needs_batch=kind == 'item',
                   must_cite=[str(x) for x in cite]),
        read_point=rp,
        turn=dict(turn or dict(purpose='first', round=0, final_only=False)))
    jsonschema.validate(req, schema('request'))
    return req


# 答复 ------------------------------------------------------------------
def parse(raw):
    """模型原文转成对象。允许整段包在一个 ```json 代码块里，不做其他猜测。"""
    if isinstance(raw, dict):
        return raw, None
    text = str(raw).strip()
    if text.startswith('```'):
        lines = text.splitlines()
        if len(lines) >= 2 and lines[-1].strip() == '```':
            text = '\n'.join(lines[1:-1])
    try:
        obj = json.loads(text)
    except ValueError as e:
        return None, 'JSON 解析失败：' + str(e)
    if not isinstance(obj, dict):
        return None, '答复须是一个 JSON 对象'
    return obj, None


def _banned(x, rule, path='batch'):
    if isinstance(x, dict):
        for k, v in x.items():
            if k in rule['keys'] or rule.get('prefix') and str(k).startswith(rule['prefix']):
                yield path + '.' + str(k)
            for hit in _banned(v, rule, path + '.' + str(k)):
                yield hit
    elif isinstance(x, list):
        for n, v in enumerate(x):
            for hit in _banned(v, rule, '{}[{}]'.format(path, n)):
                yield hit


def validate(reply, request, roles):
    """核对一份答复。返回错误列表，每条有 code、field、text。空表示可以进入读点比对。

    code：format 不是对象；self_check 自带核验结论；overreach 越出本层职责；schema 字段形状不对；
    stale 答的不是本次请求；incomplete 该给的没给；evidence 依据不足。
    """
    if not isinstance(reply, dict):
        return [dict(code='format', field='', text='答复须是一个 JSON 对象')]
    errs = []

    def bad(code, field, text):
        errs.append(dict(code=code, field=field, text=text))
    level = request['role']['level']
    fields = set(request['reply']['fields']) | set(roles['always'])
    for k in sorted(reply):
        if k in roles['self_check_fields']:
            bad('self_check', k, '模型只交提案，不得自带核验或审批结论')
        elif k in roles['state_fields']:
            bad('overreach', k, '事实、事件、计划状态和待决不能由模型直接写入')
        elif k in PAYLOAD and k not in fields:
            bad('overreach', k, '{} 层的答复不含 {}'.format(level, k))
        elif k not in PAYLOAD and k not in ENVELOPE:
            bad('schema', k, '未定义的字段')
    known = {k: v for k, v in reply.items() if k in PAYLOAD or k in ENVELOPE}
    for e in sorted(jsonschema.Draft7Validator(schema('reply')).iter_errors(known), key=lambda e: list(e.path)):
        bad('schema', '.'.join(str(p) for p in e.path), e.message[:200])
    if errs:
        return errs
    if reply['id'] != request['reply']['id']:
        bad('stale', 'id', '答的不是当前指令 ' + request['reply']['id'])
    if reply['read_point'] != request['reply']['read_point']:
        bad('stale', 'read_point', '答复所依据的读点不是本次请求的读点')
    if errs:
        return errs
    modes = [m for m, on in (('query', 'query' in reply), ('escalate', 'escalate' in reply), ('wait', 'wait' in reply),
                             ('decide', any(k in reply for k in ('proposal', 'batch', 'done', 'cache_review', 'delegation'))))
             if on]
    if len(modes) != 1:
        bad('incomplete', '', '查询、上报、等待、作决定四者必须且只能选一：现为 ' + ('、'.join(modes) or '空'))
        return errs
    mode = modes[0]
    if mode not in request['reply']['modes']:
        bad('overreach', mode, '本次请求不接受 ' + mode + (
            '：查询额度已用完，必须给出决定、上报或等待' if mode == 'query' else ''))
        return errs
    if mode != 'decide':
        for k in sorted(set(reply) & set(PAYLOAD) - {mode, 'candidate'}):
            bad('incomplete', k, mode + ' 不能与 ' + k + ' 同时提交')
    if mode == 'escalate':
        rank, own = roles['rank'], level
        allowed = set(roles['outside']) | {s for s in request['scope']['sides'] if s != request['scope']['side']}
        for t in reply['escalate']['threatens']:
            lv = t.split(':')[0]
            if t in allowed:
                continue
            if lv not in rank or t not in request['scope']['plans']:
                bad('overreach', 'escalate.threatens', '{} 不是现有计划键，也不是 player 或对手'.format(t))
            elif own in rank and rank.index(lv) >= rank.index(own):
                bad('overreach', 'escalate.threatens', '{} 不高于本层 {}，只能向上级上报'.format(t, own))
    if mode == 'decide':
        review = (reply.get('cache_review') or {}).get('verdict')
        if review in ('reuse', 'revise'):
            if 'proposal' in reply:
                bad('incomplete', 'proposal', 'cache_review 为 reuse 或 revise 时不另给 proposal')
            if review == 'revise' and not reply['cache_review'].get('patch'):
                bad('incomplete', 'cache_review.patch', 'revise 须给有实际变化的 patch')
        elif 'proposal' not in reply and not reply.get('done'):
            bad('incomplete', 'proposal', '作决定须给 proposal')
        if request['reply']['needs_batch'] and not reply.get('done') and 'batch' not in reply:
            bad('incomplete', 'batch', '行动事项须给出可交执行器的 batch，或报 done')
        if 'delegation' in reply and ('batch' not in reply or reply['delegation'].get('item') != request['target']['focus']):
            bad('incomplete', 'delegation', '委托只随行动批次提交，且 item 须为当前事项')
        if 'batch' in reply:
            for hit in _banned(reply['batch'], roles['batch_forbidden']):
                bad('overreach', hit, '批次只含公开参数，不得指定骰点、核验结论或执行器私有字段')
        owed = set(request['reply']['owed_rulings'])
        given = set(reply.get('rulings') or {})
        for k in sorted(given - owed):
            bad('overreach', 'rulings.' + k, '这条上报没有送到本层')
        for k in sorted(owed - given):
            bad('incomplete', 'rulings.' + k, '须逐条答复送到本层的上报')
        basis = reply.get('basis') or []
        if not basis:
            bad('evidence', 'basis', '作决定须写明依据')
        cite = request['reply']['must_cite']
        if cite and not any(c in b for c in cite for b in basis):
            bad('evidence', 'basis', '这是复评，依据须点到这次新出现的 ' + '、'.join(cite))
    if mode == 'query':
        offered = {t['name'] for t in request['tools']}
        for n, q in enumerate(reply['query']):
            if q['tool'] not in offered:
                bad('overreach', 'query[{}].tool'.format(n), '{} 不在本次可用工具里'.format(q['tool']))
    return errs


def mode_of(reply):
    return next(m for m in ('query', 'escalate', 'wait') if m in reply) if any(
        m in reply for m in ('query', 'escalate', 'wait')) else 'decide'


def to_report(reply):
    """剥掉信封字段，得到调度器 report 接受的结果。candidate 不给时取 batch，再取 proposal。"""
    need('query' not in reply, '查询不是最终答复，不能报回调度器')
    r = {k: reply[k] for k in PAYLOAD if k in reply}
    r['id'] = reply['id']
    if 'candidate' not in r and mode_of(reply) == 'decide':
        for k in ('batch', 'proposal'):
            if k in r:
                r['candidate'] = r[k]
                break
    return r


def errors_text(errs):
    return '；'.join('[{}] {} {}'.format(e['code'], e['field'], e['text']).replace('  ', ' ') for e in errs)


__all__ = ['REQUEST', 'REPLY', 'PAYLOAD', 'ENVELOPE', 'build', 'parse', 'validate', 'stale', 'read_point',
           'to_report', 'mode_of', 'target_kind', 'errors_text', 'canon']
