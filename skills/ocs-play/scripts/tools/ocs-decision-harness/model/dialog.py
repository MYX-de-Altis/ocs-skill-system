"""一次决策内的对话管理：多轮查询、终止、额度、失败重试和断点续接。

本层不调用模型，也不执行工具。调用方按返回的 action 动手：
  send     把 request 发给模型，随后调 sent / received 或 failed
  tools    执行 calls 里的查询，逐个调 tool_result，再调 request 取续问
  retry    按 how（resend 原样重发、repair 带错误修复、rebuild 重新组装）再调 request
  report   把 report 交调度器的 report，成功后调 reported
  suspend  不再发请求。指令保持未结，交玩家追加额度或处理；suggested_report 是可选的挂起报回
全部状态都在用量库里，进程中断后从同一个库接着走。
"""
import json

from . import protocol
from .core import digest, limits, need
from .usage import FAILURES, LIMITED

STATUS = dict(format='malformed', schema='invalid', incomplete='invalid', evidence='invalid',
              self_check='overreach', overreach='overreach', stale='stale')
ORDER = ('stale', 'overreach', 'malformed', 'invalid')


class Session:
    def __init__(self, usage, roles, pol, catalog=None):
        self.u, self.roles, self.pol, self.catalog = usage, roles, pol, catalog

    # 取下一份请求 ---------------------------------------------------------
    def request(self, ins, state, order=None):
        """当前 MODEL 指令的下一步。新决策组装首个请求；进行中的按用量库的记录决定续问、重试或停下。"""
        need(ins and ins.get('kind') == 'MODEL', '当前指令不是 MODEL')
        did = ins['id']
        d = self.u.decision(did)
        if not d:
            base = protocol.build(ins, state, self.roles, self.pol, order, self.catalog)
            d = self.u.open(base)
        need(d['closed'] is None, '这次决策已结束：' + str(d['outcome']))
        for c in self.u.calls(did, 'request'):
            if c['status'] == 'open':  # 发出后没有收到答复就断了
                self.u.end(c['n'], 'interrupted')
        base = d['request']
        st = self.u.state(did)
        mx = self.maxima(did, ins['level'])
        reqs = self.u.calls(did, 'request')
        last = reqs[-1] if reqs else None
        stored = self.ready(did)
        if stored:
            return self.finish(did, stored, state)
        pending = [c for c in self.u.calls(did, 'tool') if c['status'] == 'open']
        if pending:
            return dict(action='tools', decision=did, refused=[],
                        calls=[dict(call=c['n'], tool=c['name'], args=c['detail']['args']) for c in pending])
        turn = dict(purpose='first', round=st['tool_rounds'], final_only=False)
        if last and last['status'] in FAILURES:
            kind = last['status']
            rule = self.pol['retry'][kind]
            if st['failures'][kind] > rule['max']:
                return self.suspend(did, 'retry:' + kind, st, mx)
            turn['purpose'] = rule['action']
            if rule['action'] != 'resend':
                turn['errors'] = (last['detail'] or {}).get('errors', [])
            if rule['action'] == 'rebuild':
                base = protocol.build(ins, state, self.roles, self.pol, order, self.catalog)
                self.u.rebase(did, base)
        for what in ('requests', 'tokens', 'seconds'):
            if st[what] >= mx[what]:
                return self.suspend(did, what, st, mx)
        done_tools = [c for c in self.u.calls(did, 'tool') if c['status'] in ('ok', 'error')]
        final = self.final_reason(did, st, mx)
        if final:
            turn.update(final_only=True, why_final=final)
            if turn['purpose'] in ('first', 'followup'):
                turn['purpose'] = 'final'
        elif turn['purpose'] == 'first' and st['tool_rounds']:
            turn['purpose'] = 'followup'
        if done_tools:
            turn['tool_results'] = [dict(tool=c['name'], args=c['detail']['args'], round=c['detail']['round'],
                                         status=c['status'], result=c['result']) for c in done_tools]
        req = dict(base)
        req['turn'] = turn
        req['limits'] = dict(max=mx, used={k: st[k] for k in LIMITED})
        if turn['final_only']:
            req['tools'] = []
            req['reply'] = dict(base['reply'], modes=[m for m in base['reply']['modes'] if m != 'query'])
        return dict(action='send', decision=did, request=req)

    def maxima(self, did, level):
        mx = {k: v for k, v in limits(self.pol, level).items() if k in LIMITED}
        for k, v in self.u.granted(did).items():
            mx[k] += v
        return mx

    def final_reason(self, did, st, mx):
        """多轮查询的终止条件。命中任何一条，下一份请求不再提供工具，只接受决定、上报或等待。"""
        ex = self.pol['exhaust']
        for what in ('tool_rounds', 'tool_calls'):
            if st[what] >= mx[what] and ex[what] == 'final_only':
                return what
        reqs = [c for c in self.u.calls(did, 'request') if c['status'] == 'query']
        if reqs and ex['no_progress'] == 'final_only':
            rnd = st['tool_rounds']
            tools = [c for c in self.u.calls(did, 'tool') if c['detail']['round'] == rnd]
            if tools and all(c['status'] in ('refused', 'error') for c in tools):
                return 'no_progress'
        return None

    def suspend(self, did, why, st, mx):
        note = '模型调用在这次决策内停止（{}）。这只说明搜索停止，不说明任务不可达'.format(why)
        return dict(action='suspend', decision=did, why=why, to='player', used=st, max=mx, note=note,
                    how='玩家可用 grant 追加额度后继续；或把 suggested_report 报回调度器，由调度器转玩家处理',
                    suggested_report=dict(id=did, wait=dict(reason=note, wake=dict(events=['model-budget:' + did]))))

    # 发出与收回 -----------------------------------------------------------
    def sent(self, request):
        text = json.dumps(request, ensure_ascii=False, separators=(',', ':'))
        return self.u.start(request['id'], 'request', request['turn']['purpose'], dig=digest(request),
                            chars=len(text), detail=dict(round=request['turn']['round'],
                                                         final_only=request['turn']['final_only'],
                                                         request=request))

    def failed(self, call, kind, seconds=None):
        """超时或中断。记一次失败，返回下一步。"""
        need(kind in ('timeout', 'interrupted'), 'kind 取 timeout 或 interrupted')
        c = self.u.end(call, kind, seconds=seconds)
        return self.after_failure(c['decision'], kind, [])

    def after_failure(self, did, kind, errs):
        d = self.u.decision(did)
        st = self.u.state(did)
        rule = self.pol['retry'][kind]
        n = st['failures'][kind]
        if n > rule['max']:
            return self.suspend(did, 'retry:' + kind, st, self.maxima(did, d['level']))
        waits = rule.get('wait_seconds') or [0]
        return dict(action='retry', decision=did, how=rule['action'], failure=kind, attempt=n, max=rule['max'],
                    wait_seconds=waits[min(n - 1, len(waits) - 1)], errors=errs)

    def received(self, call, raw, state, tokens_in=None, tokens_out=None, seconds=None, memory=None):
        """收到模型原文。依次做：解析、字段与职责校验、读点比对。"""
        c = self.u.call(call)
        need(c['kind'] == 'request' and c['status'] == 'open', '这次请求已有结果')
        request, did = c['detail']['request'], c['decision']
        chars = len(raw) if isinstance(raw, str) else len(json.dumps(raw, ensure_ascii=False))
        usage = dict(tokens_in=tokens_in, tokens_out=tokens_out, seconds=seconds, chars=chars)
        reply, err = protocol.parse(raw)
        errs = [dict(code='format', field='', text=err)] if err else protocol.validate(reply, request, self.roles)
        if not errs:
            diff = protocol.stale(request, state, memory)
            errs = [dict(code='stale', field=x['field'], text='请求发出后已变化：{} → {}'.format(x['was'], x['now']))
                    for x in diff if not x.get('unchecked')]
            unchecked = [x['field'] for x in diff if x.get('unchecked')]
        if errs:
            kind = min((STATUS[e['code']] for e in errs), key=ORDER.index)
            self.u.end(call, kind, detail=dict(errors=errs), **usage)
            return self.after_failure(did, kind, errs)
        if 'query' in reply:
            return self.queries(call, reply, request, usage)
        report = protocol.to_report(reply)
        self.u.end(call, 'final', detail=dict(report=report, basis=reply.get('basis', []), unchecked=unchecked),
                   **usage)
        out = dict(action='report', decision=did, report=report, basis=reply.get('basis', []))
        if unchecked:
            out['unchecked'] = unchecked
        return out

    def queries(self, call, reply, request, usage):
        did = request['id']
        rnd = self.u.state(did)['tool_rounds'] + 1
        st = self.u.state(did)
        left = self.maxima(did, request['role']['level'])['tool_calls'] - st['tool_calls']
        seen = {c['digest']: c for c in self.u.calls(did, 'tool') if c['status'] in ('ok', 'error', 'open')}
        self.u.end(call, 'query', detail=dict(query=reply['query']), **usage)
        calls, refused = [], []
        for q in reply['query']:
            dig = digest([q['tool'], q['args']])
            detail = dict(args=q['args'], why=q['why'], round=rnd)
            why = None
            if dig in seen:
                why = 'duplicate'  # 同一查询在这次决策里已经做过，结果已在 tool_results 里
            elif left <= 0:
                why = 'tool_calls'
            n = self.u.start(did, 'tool', 'query', q['tool'], dig, detail=detail)
            if why:
                self.u.end(n, 'refused', detail=dict(refused=why))
                refused.append(dict(tool=q['tool'], args=q['args'], why=why))
            else:
                left -= 1
                seen[dig] = True
                calls.append(dict(call=n, tool=q['tool'], args=q['args']))
        if not calls:
            return dict(action='retry', decision=did, how='final', refused=refused, wait_seconds=0, errors=[])
        return dict(action='tools', decision=did, calls=calls, refused=refused)

    def tool_result(self, call, result=None, error=None, seconds=None):
        """工具由调用方执行。这里只记结果。出错也要报，错误原文会交回模型。"""
        c = self.u.call(call)
        need(c['kind'] == 'tool', '不是工具调用')
        return self.u.end(call, 'error' if error is not None else 'ok', seconds=seconds,
                          result=dict(error=str(error)) if error is not None else result)

    # 报回 ---------------------------------------------------------------
    def ready(self, did):
        """已通过校验但还没报回的答复。断点续接时直接取它，不再问模型。"""
        reqs = self.u.calls(did, 'request')
        return reqs[-1] if reqs and reqs[-1]['status'] == 'final' else None

    def finish(self, did, call, state):
        request = call['detail']['request']
        diff = [x for x in protocol.stale(request, state) if not x.get('unchecked') and x['field'] != 'memory']
        if diff:
            # 存下的答复已对不上当前局面：作废，按 stale 重新组装
            self.u.db.execute("update call set status='stale' where n=?", (call['n'],))
            return self.after_failure(did, 'stale', [dict(code='stale', field=x['field'], text='已变化') for x in diff])
        return dict(action='report', decision=did, report=call['detail']['report'], basis=call['detail']['basis'],
                    resumed=True)

    def reported(self, did, accepted=True, note=''):
        """调度器收下报回后结束这次决策。调度器拒收时不结束，按格式错误走修复。"""
        if accepted:
            self.u.close(did, 'reported')
            return dict(action='closed', decision=did)
        call = self.ready(did)
        need(call, '没有待报回的答复')
        errs = [dict(code='schema', field='', text='调度器拒收：' + str(note))]
        self.u.db.execute("update call set status='invalid', detail=? where n=?",
                          (json.dumps(dict(call['detail'], errors=errs), ensure_ascii=False), call['n']))
        return self.after_failure(did, 'invalid', errs)

    def abandon(self, did, why):
        """指令已被调度器收回或换掉（例如另一进程已报回），结束记录但不计入决策次数。"""
        self.u.close(did, 'abandoned:' + str(why))
        return dict(action='closed', decision=did)

    def stage(self, did):
        """这次决策走到哪一步，供续接资料包使用。"""
        d = self.u.decision(did)
        if not d:
            return 'new'
        if d['closed'] is not None:
            return 'closed'
        if any(c['status'] == 'open' for c in self.u.calls(did, 'request')):
            return 'awaiting_reply'
        if any(c['status'] == 'open' for c in self.u.calls(did, 'tool')):
            return 'tools_pending'
        return 'ready_to_report' if self.ready(did) else 'ready_to_send'
