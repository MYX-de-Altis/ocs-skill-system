"""无法由程序判定的验收项：给确认人的请示、对答复的校验、对模型复核意见的校验。

裁决只能来自请示里写明的确认人（缺省玩家）。模型可以整理一份复核意见供确认人参考，
但意见不是裁决，也不能引用方案提出者的自述当证据。Python 3.6+。
"""
from evaluate import MET, UNMET

VERDICTS = (MET, UNMET, 'defer')
RECOMMEND = (MET, UNMET, 'insufficient')
FORBIDDEN = ('verdict', 'approve', 'approved', 'confirmed', 'decision', 'by')
SELF_REPORT = ('proposal:', 'model:', 'claim:', 'candidate:', 'report:')
EFFECT = {
    MET: '该项记为达成。其余各项也达成时目标转为 achieved',
    UNMET: '该项记为未达成。目标按期限和其余各项继续，到期记部分达成或到期未达',
    'defer': '暂不裁决，目标保持 awaiting。须写 wake，说明什么事件或时点后再问',
}


def need(ok, why):
    if not ok:
        raise ValueError(why)


def ask(request):
    """把 goal.step 给出的请示整理成发给确认人的内容。"""
    out = {k: request[k] for k in ('token', 'goal', 'goal_rev', 'level', 'title', 'criterion', 'text', 'why',
                                   'snapshot', 'at', 'required', 'decide_by', 'evidence')}
    out.update(
        to=request['to'],
        question='验收项“{}”是否已经达成？'.format(request['text']),
        program_cannot='这一项写成了要人判断的条件' if request['why'] == 'informal'
        else '缺少事实：' + '、'.join(request['missing']),
        known=request['known'], missing=request['missing'],
        options=[dict(verdict=v, effect=EFFECT[v]) for v in request['options']],
        reply=dict(token=request['token'], verdict='met | unmet | defer', by=request['to'][0],
                   note='依据，可空', wake='verdict 为 defer 时必填'))
    return out


def accept_reply(request, reply):
    """校验确认人的答复。合格则返回可交给 goal.step 的确认；defer 返回带 wake 的挂起记录。"""
    need(isinstance(reply, dict), '答复须是对象')
    need(reply.get('token') == request['token'], '口令不符：答复针对的不是这次请示（目标版本、验收项或盘面已变）')
    need(reply.get('by') in request['to'], '只有 {} 可以确认这一项，{} 无权'.format(
        '、'.join(request['to']), reply.get('by')))
    need(reply.get('verdict') in VERDICTS, 'verdict 取 ' + '、'.join(VERDICTS))
    if reply['verdict'] == 'defer':
        need(reply.get('wake'), 'defer 须写 wake')
        return dict(deferred=True, criterion=request['criterion'], wake=reply['wake'], by=reply['by'],
                    token=request['token'])
    return dict(criterion=request['criterion'], verdict=reply['verdict'], by=reply['by'],
                token=request['token'], note=reply.get('note', ''))


def as_confirm(accepted):
    """把若干条已校验的确认整理成 goal.step 的 confirm 参数。"""
    return {a['criterion']: a for a in accepted if not a.get('deferred')}


def check_review(request, memo):
    """校验模型写的复核意见。返回缺陷列表，空表示可以附在请示后交给确认人。

    memo = {token, recommend: met|unmet|insufficient, for: [{ref, note}], against: [{ref, note}],
            unknowns: [事实引用或说明]}
    """
    if not isinstance(memo, dict):
        return ['复核意见须是对象']
    bad = []
    if memo.get('token') != request['token']:
        bad.append('口令不符：复核针对的不是这次请示')
    over = [k for k in FORBIDDEN if k in memo]
    if over:
        bad.append('越权：复核意见不能带 {}，裁决归 {}'.format('、'.join(over), '、'.join(request['to'])))
    if memo.get('recommend') not in RECOMMEND:
        bad.append('recommend 取 ' + '、'.join(RECOMMEND))
    known = set(request['known'])
    for side in ('for', 'against'):
        rows = memo.get(side, [])
        if not isinstance(rows, list):
            bad.append(side + ' 须是列表')
            continue
        for row in rows:
            ref = row.get('ref', '') if isinstance(row, dict) else ''
            if ref.startswith(SELF_REPORT):
                bad.append('不能引用方案提出者的自述：' + ref)
            elif ref not in known:
                bad.append('引用不在本次请示给出的证据里：' + (ref or '（空）'))
    if memo.get('recommend') == MET and not memo.get('for'):
        bad.append('证据不足：建议达成却没有列出支持的证据')
    if memo.get('recommend') == UNMET and not memo.get('against'):
        bad.append('证据不足：建议未达成却没有列出反面证据')
    listed = memo.get('unknowns', [])
    for m in request['missing']:
        if m not in listed:
            bad.append('没有交代缺失的事实：' + m)
    return bad
