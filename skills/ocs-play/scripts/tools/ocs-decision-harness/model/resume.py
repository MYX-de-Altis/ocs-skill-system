"""会话恢复资料包：换会话、换模型或进程重启后，凭这一份 JSON 接着做同一条指令。

资料包只是读出来的现状，不是事实来源。事实来源仍是调度器的库、决策账、用量库和备料目录。
使用前必须用 verify 对一遍；对不上就重新生成，不得照旧包继续。
"""
from pathlib import Path

from . import protocol
from .core import digest, need

SCHEMA = 'ocs.model.resume/1'
RULES = [
    '先用 verify 核对资料包仍是当前状态，再动手',
    '同一条指令接着做，不换 id、不新开问题；换会话不构成重新评估的理由',
    '已执行的工具查询不重做，结果在 usage.tool_results 里',
    'stage 为 ready_to_report 时直接报回已存的答复，不再问模型',
    '上次失败的候选和原因在 question.attempts 里，不得原样再提',
    '已付款、原骰和待决对象不重做、不改写',
]
NEXT = dict(
    new='组装首个请求并发给模型',
    ready_to_send='取下一份请求（续问、重试或最后一问）并发给模型',
    awaiting_reply='上一份请求发出后没有收回。取请求时会记为中断并按重试规则重发',
    tools_pending='先执行 usage.pending_tools 里的查询并报结果，再取续问',
    ready_to_report='把已通过校验的答复报回调度器',
    closed='这次决策已结束，向调度器取下一条指令')


def _attempts(sch, ins):
    try:
        h = sch.ledger.history(ident=ins['question']['ident'])
    except ValueError:
        return None
    return dict(key=h['key'], status=h['status'], used=h['used'], budget=h['budget'], wake=h['wake'],
                attempts=[dict(step=a['step'], grounds=a['grounds'], outcome=a['outcome'], reasons=a['reasons'],
                               candidate=a['candidate'], params=a['params'], note=a['note']) for a in h['attempts']])


def pack(sch, session):
    """从调度器和用量库读出续接所需的全部内容。只读。"""
    s = sch.s
    need(s, '尚未建立对局')
    ins = s['open']
    out = dict(
        schema=SCHEMA,
        scope=dict(game=s['game'], side=s['side'], sides=s['sides'], branch=s['branch'], permission=s['permission'],
                   module=s.get('module'), scenario=s.get('scenario'), trial=bool(s['links'].get('trial'))),
        scheduler=dict(db=str(Path(sch.path).resolve()), seq=sch.seq, clock=s['clock'], snapshot=s['snapshot'],
                       frozen=bool(s['frozen']), stopped=s['stopped'], confirm=s['confirm'] and s['confirm']['kind'],
                       pending=s['pending']),
        plans={k: dict(status=p['status'], version=p['version']) for k, p in s['plans'].items()},
        items={k: dict(status=i['status'], level=i.get('level'), sop=i.get('sop')) for k, i in s['items'].items()
               if i['status'] not in ('done', 'dropped', 'expired')},
        escalations=[dict(id=e['id'], source=e['source'], to=e['to'], status=e['status'], request=e['request'],
                          answer=e['answer'], delivered=e['delivered']) for e in s['escalations'].values()
                     if e['status'] == 'open' or not e['delivered']],
        links={k: s['links'].get(k) for k in ('memory', 'plan', 'work') if s['links'].get(k)},
        usage_db=str(Path(session.u.path).resolve()),
        instruction=ins, rules=RULES)
    if not ins:
        out.update(stage='no_instruction', next='向调度器取下一条指令')
    elif ins['kind'] != 'MODEL':
        out.update(stage='not_model', next='当前指令是 {}，不由模型办理'.format(ins['kind']))
    else:
        did = ins['id']
        stage = session.stage(did)
        out.update(stage=stage, next=NEXT[stage], question=_attempts(sch, ins))
        d = session.u.decision(did)
        if d:
            tools = session.u.calls(did, 'tool')
            reqs = session.u.calls(did, 'request')
            out['usage'] = dict(
                used=session.u.state(did), max=session.maxima(did, ins['level']), granted=session.u.granted(did),
                read_point=d['request']['read_point'], materials=d['request']['materials'],
                role=d['request']['role'],
                requests=[dict(n=c['n'], purpose=c['purpose'], status=c['status'],
                               errors=(c['detail'] or {}).get('errors', [])) for c in reqs],
                tool_results=[dict(tool=c['name'], args=c['detail']['args'], status=c['status'], result=c['result'])
                              for c in tools if c['status'] in ('ok', 'error')],
                pending_tools=[dict(call=c['n'], tool=c['name'], args=c['detail']['args'])
                               for c in tools if c['status'] == 'open'])
            if stage == 'ready_to_report':
                out['usage']['report'] = session.ready(did)['detail']['report']
            out['stale'] = [x for x in protocol.stale(d['request'], s) if not x.get('unchecked')]
            if 'memory' in d['request']['read_point']:
                out['recheck'] = ['记忆库读点须另行核对：' + str(d['request']['read_point']['memory'])]
    out['digest'] = digest(out)
    return out


def verify(packet, sch, session):
    """资料包是否仍是当前状态。返回问题列表，空表示可以照它继续。"""
    if packet.get('schema') != SCHEMA:
        return ['不是会话恢复资料包']
    body = {k: v for k, v in packet.items() if k != 'digest'}
    if digest(body) != packet.get('digest'):
        return ['资料包内容被改动，指纹不符']
    now = pack(sch, session)
    out = []
    if now['scope'] != packet['scope']:
        out.append('对局、阵营、分支或权限不同')
    if now['scheduler']['seq'] != packet['scheduler']['seq']:
        out.append('调度器已从第 {} 步走到第 {} 步'.format(packet['scheduler']['seq'], now['scheduler']['seq']))
    if (now['instruction'] or {}).get('id') != (packet['instruction'] or {}).get('id'):
        out.append('当前指令已不是 ' + str((packet['instruction'] or {}).get('id')))
    if now.get('usage') != packet.get('usage') or now['stage'] != packet['stage']:
        out.append('用量库里这次决策已有新的调用记录')
    if now.get('stale'):
        out.append('请求底稿的读点已过期：' + '、'.join(x['field'] for x in now['stale']))
    return out
