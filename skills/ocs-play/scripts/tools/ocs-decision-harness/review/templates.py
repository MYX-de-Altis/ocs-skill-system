"""复盘答复的证据检查（11.06 失败归因、11.07 资产配置、11.16 经验提取）。Python 3.6+。

模板正文在 templates/ 下。这里只检查答复是否满足证据要求，不判断结论对错。
引用写成 “类别:编号”：ledger 决策账问题键、journal 序号、event 事件号、fact 事实名、receipt 回执所在指令 id、
plan 计划键、batch 批次指纹、memory 记忆库记录号。给了调度器库时，前四类逐个核对是否存在。
"""
from common import need

CAUSES = ('planning', 'intel', 'execution', 'random')
# 每类原因需要的两组证据：决定当时的依据，和事后的对照
REQUIRED = dict(
    planning=(('ledger:', 'plan:'), ('fact:', 'memory:', 'journal:')),
    intel=(('memory:', 'fact:'), ('event:', 'journal:', 'receipt:')),
    execution=(('ledger:', 'batch:', 'plan:'), ('receipt:', 'journal:', 'event:')),
    random=(('ledger:', 'plan:'), ('event:', 'receipt:')))
EFFECTS = ('decisive', 'useful', 'idle', 'wasted', 'misplaced')
KNOWN = ('ledger:', 'journal:', 'event:', 'fact:', 'receipt:', 'plan:', 'batch:', 'memory:', 'experiment:')


def refs_ok(refs):
    return isinstance(refs, list) and refs and all(isinstance(r, str) and r.startswith(KNOWN) and
                                                   r.split(':', 1)[1] for r in refs)


def missing_refs(refs, d):
    """在调度器库里找不到的引用。d 为 common.load 的结果。"""
    if d is None:
        return []
    keys = {q['key'] for q in d['questions']}
    seqs = {str(j['n']) for j in d['journal']}
    events = set(d['state'].get('seen_events', []))
    ids = {st['ins'].get('id') for st in d['steps']}
    plans = set(d['state'].get('plans', {}))
    facts = set(d['state'].get('facts', {}))
    pool = {'ledger': keys, 'journal': seqs, 'event': events, 'receipt': ids, 'plan': plans, 'fact': facts}
    out = []
    for r in refs:
        kind, value = r.split(':', 1)
        if kind in pool and value.split('#')[0] not in pool[kind]:
            out.append(r)
    return out


def check_attribution(reply, d=None):
    """11.06。返回问题列表，空表示合格。"""
    bad = []
    if not isinstance(reply, dict):
        return ['答复须为对象']
    for k in ('target', 'result', 'causes', 'undetermined'):
        if k not in reply:
            bad.append('缺 ' + k)
    causes = reply.get('causes')
    if not isinstance(causes, list) or not isinstance(reply.get('undetermined', []), list):
        return bad + ['causes 和 undetermined 须为列表']
    if not causes and not reply.get('undetermined'):
        bad.append('既没有归因也没有列出未能判定的事项')
    total = 0.0
    for i, c in enumerate(causes):
        tag = '第 {} 条归因'.format(i + 1)
        if not isinstance(c, dict) or c.get('type') not in CAUSES:
            bad.append(tag + '：type 取 ' + '、'.join(CAUSES))
            continue
        if not c.get('claim') or not c.get('counterfactual'):
            bad.append(tag + '：须写 claim 和 counterfactual（换一种做法或换一个骰结果会怎样）')
        refs = c.get('evidence')
        if not refs_ok(refs):
            bad.append(tag + '：evidence 须为“类别:编号”的引用列表')
            continue
        before, after = REQUIRED[c['type']]
        if not any(r.startswith(before) for r in refs):
            bad.append(tag + '：缺决定当时的依据（' + ' 或 '.join(before) + '）')
        if not any(r.startswith(after) for r in refs):
            bad.append(tag + '：缺事后的对照（' + ' 或 '.join(after) + '）')
        if c['type'] == 'random':
            p = c.get('p')
            if not (isinstance(p, (int, float)) and not isinstance(p, bool) and 0 < p < 1):
                bad.append(tag + '：随机结果须给出该结果的事前概率 p（0 到 1 之间）')
        if c['type'] == 'planning' and c.get('known_at_decision') is not True:
            bad.append(tag + '：规划错误须确认所依据的信息在决定当时已可见（known_at_decision 为 true），否则属于情报问题')
        w = c.get('weight')
        if not (isinstance(w, (int, float)) and not isinstance(w, bool) and 0 < w <= 1):
            bad.append(tag + '：weight 取 0 到 1')
        else:
            total += w
        gone = missing_refs(refs, d)
        if gone:
            bad.append(tag + '：引用在调度器库里找不到 ' + '、'.join(gone))
    if total > 1.0001:
        bad.append('各条 weight 合计不得超过 1')
    types = {c.get('type') for c in causes if isinstance(c, dict)}
    if 'planning' in types and reply.get('samples', 1) < 2 and 'random' not in types and \
            not reply.get('ruled_out_random'):
        bad.append('只有一个样本就判为规划错误：须同时评估随机因素（给出 random 归因，或在 ruled_out_random 写明为何排除）')
    return bad


def check_assets(reply, d=None):
    """11.07。"""
    bad = []
    if not isinstance(reply, dict) or not isinstance(reply.get('assets'), list) or not reply['assets']:
        return ['须给出 assets 列表']
    for k in ('scope', 'as_of'):
        if not reply.get(k):
            bad.append('缺 ' + k)
    seen = set()
    for i, a in enumerate(reply['assets']):
        tag = '第 {} 项资产'.format(i + 1)
        if not isinstance(a, dict) or not a.get('id'):
            bad.append(tag + '：缺 id')
            continue
        if a['id'] in seen:
            bad.append(tag + '：重复')
        seen.add(a['id'])
        for k in ('assigned_to', 'planned_use', 'actual_use'):
            if not a.get(k):
                bad.append(tag + '：缺 ' + k)
        if a.get('effect') not in EFFECTS:
            bad.append(tag + '：effect 取 ' + '、'.join(EFFECTS))
        if not refs_ok(a.get('evidence')):
            bad.append(tag + '：evidence 须为“类别:编号”的引用列表')
        else:
            gone = missing_refs(a['evidence'], d)
            if gone:
                bad.append(tag + '：引用在调度器库里找不到 ' + '、'.join(gone))
        if a.get('effect') in ('idle', 'wasted', 'misplaced'):
            alt = a.get('alternative')
            if not (isinstance(alt, dict) and alt.get('use') and refs_ok(alt.get('known_then'))):
                bad.append(tag + '：判为闲置、浪费或错配时须给 alternative.use，并用 known_then 引用当时已可见的依据')
        if a.get('holder_source') in (None, '', 'map_position'):
            bad.append(tag + '：holder_source 须指向管理记录，不能从地图位置推断归属')
    return bad


def check_lesson(draft):
    """11.16。草稿须能作为候选直接入库。"""
    import lessons
    if not isinstance(draft, dict):
        return ['草稿须为对象']
    bad = []
    try:
        lessons.validate(draft)
    except ValueError as e:
        bad.append(str(e))
        return bad
    if draft['status'] != 'candidate':
        bad.append('提取出的经验只能是 candidate')
    if not any(e['kind'] == 'support' for e in draft['evidence']):
        bad.append('至少一个支持样本')
    if not draft['counterexamples'] and not any(e['kind'] == 'counter' for e in draft['evidence']) and \
            not draft.get('proposed_change'):
        bad.append('没有反例时须在 proposed_change 写明下一步怎样检验')
    if not (draft['applies'].get('tags') or draft['applies'].get('levels')):
        bad.append('applies 至少给 tags 或 levels，否则无法检索')
    return bad


CHECKS = dict(attribution=check_attribution, assets=check_assets, lesson=lambda r, d=None: check_lesson(r))


def check(kind, reply, d=None):
    need(kind in CHECKS, '模板取 ' + '、'.join(sorted(CHECKS)))
    bad = CHECKS[kind](reply, d)
    return dict(template=kind, ok=not bad, problems=bad)
