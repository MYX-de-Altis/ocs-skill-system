"""上下文摘要：必留字段由程序从请求和账里取出，模型只写 notes。

摘要用来替换一次决策里已经变长的对话历史，不替换请求本身。keep 里的内容必须与来源逐字相同，
notes 只能在 summary_chars 以内补充局面概括、比较过的方案和未解问题。
"""
import json

from .core import digest, limits

SCHEMA = 'ocs.model.summary/1'
NOTES = ('situation', 'considered', 'open_questions')
FAILED = ('rejected', 'repeat', 'revoked')
# 记忆库输入包里可以舍弃的部分，按先后顺序。其余字段（规则、约束、待决、缺口、事实）不得删。
DROP = ('related_memory', 'notes', 'estimates', 'support')


def keep(request, attempts=None, context=None):
    """必留字段。attempts 是决策账里这个问题的尝试记录，context 是记忆库组装的输入包，都可没有。"""
    ins = request['instruction']
    out = dict(
        id=request['id'], read_point=request['reply']['read_point'], level=ins['level'], focus=ins['focus'],
        target=request['target']['kind'], question=ins['question']['ident'],
        why=dict(grounds=ins['grounds'], changed=ins['changed'], new_evidence=ins['new_evidence'],
                 remaining=ins['remaining']),
        escalations=ins['escalations'], rulings=ins['rulings'],
        must_not=request['role']['must_not'], reply=request['reply'], limits=request['limits'],
        tool_results=[dict(tool=t['tool'], args=t['args'], status=t['status'], result=t['result'])
                      for t in request['turn'].get('tool_results', [])],
        failed=[dict(candidate=a.get('params'), reasons=a.get('reasons')) for a in attempts or []
                if a.get('outcome') in FAILED])
    if context:
        out['context'] = dict(read_point=digest(context.get('read_point')), result=context.get('result'),
                              missing=context.get('missing', []), pending=context.get('pending'),
                              source_revisions=context.get('source_revisions', {}))
    return out


def skeleton(request, attempts=None, context=None):
    """给模型填写的摘要底稿。keep 已填好，不得改；notes 待写。"""
    return dict(schema=SCHEMA, of=request['id'], keep=keep(request, attempts, context),
                notes=dict(situation='', considered=[], open_questions=[]))


def check(summary, request, pol, attempts=None, context=None):
    """核对摘要。返回错误列表：必留字段缺失或被改写、notes 超长或夹带其他字段。"""
    errs = []
    if not isinstance(summary, dict) or summary.get('schema') != SCHEMA:
        return ['不是摘要：schema 须为 ' + SCHEMA]
    if summary.get('of') != request['id']:
        errs.append('摘要不属于这次请求')
    want, got = keep(request, attempts, context), summary.get('keep') or {}
    for k in sorted(want):
        if k not in got:
            errs.append('必留字段缺失：' + k)
        elif got[k] != want[k]:
            errs.append('必留字段被改写：' + k)
    for k in sorted(set(got) - set(want)):
        errs.append('keep 里多出字段：' + k)
    notes = summary.get('notes')
    if not isinstance(notes, dict) or set(notes) - set(NOTES):
        errs.append('notes 只含 ' + '、'.join(NOTES))
    else:
        size = len(json.dumps(notes, ensure_ascii=False, separators=(',', ':')))
        cap = limits(pol, request['instruction']['level'])['summary_chars']
        if size > cap:
            errs.append('notes 共 {} 字符，超过 {}'.format(size, cap))
    for k in sorted(set(summary) - {'schema', 'of', 'keep', 'notes'}):
        errs.append('摘要里多出字段：' + k)
    return errs


def fit(packet, budget, drop=DROP):
    """把一个输入包压到 budget 字符以内。只按 drop 的顺序舍弃软信息；还放不下就标 oversize，硬信息一律不动。"""
    def size(p):
        return len(json.dumps(p, ensure_ascii=False, separators=(',', ':')))
    out = dict(packet)
    trimmed = list(out.get('trimmed') or [])
    for k in drop:
        if size(out) <= budget:
            break
        if out.get(k):
            out[k] = type(out[k])()
            trimmed.append(k)
    if trimmed:
        out['trimmed'] = trimmed
    if size(out) > budget:
        out['oversize'] = True
    return out
