"""Deterministic context assembly. Returned packets are never executor requests."""
import hashlib
import json
from pathlib import Path
from rules import DESIGN,table,resolve,check,sha,join_unique,stale
import store

PROFILES={r['profile']:r for r in table(DESIGN/'profiles.csv')}
SOP={int(r['sop']):r for r in table(DESIGN/'sop.csv')}


def clock(cp):
    first=cp.get('first')
    phase=cp.get('phase')
    row=SOP.get(phase,{})
    sides={'first':first,'second':next((x for x in store.SIDES if x!=first),None) if first in store.SIDES else None}
    actor=sides.get(row.get('segment_actor'))
    return dict(phase=phase,segment=row.get('segment'),first=first,
                turn_owner=sides.get(row.get('turn_owner')),segment_actor=actor,
                decision_actor=(cp.get('pending') or {}).get('actor',actor),
                required_state=row.get('required_state'))


def handoff(s,viewer):
    cp=s['checkpoint']
    p=cp.get('pending') or {}
    check(viewer in store.SIDES and viewer==p.get('actor'),'当前无该方的公开待决事项')
    return dict(viewer=viewer,time=clock(cp),pending={k:p[k] for k in ('actor','choice','combat') if k in p},
                result='ANSWER_REQUIRED',allowed_executor_actions=[])


def select(rec,profile,focus):
    selected=set()
    def up(k):
        if k in selected:
            return
        check(k in rec,'没有有效记录 '+k)
        selected.add(k)
        for n in store.parents(rec[k]):
            up(n)
    if focus:
        up(focus)
    wide=profile in ('organization','grand_strategy','turn_plan','review')
    for k,r in rec.items():
        if r['kind'] in ('campaign','rules','directive'):
            up(k)
        if wide and r['kind'] not in ('execution','estimate'):
            up(k)
        if profile=='direction' and k in selected and r['kind']=='direction':
            up(r['data']['strategy_id'])
    if profile in ('direction','tactical'):
        for kind in ('strategy','turn','task','estimate'):
            for k,r in rec.items():
                if r['kind']!=kind:
                    continue
                if kind=='estimate':
                    if selected.intersection(r['links']):
                        up(k)
                elif profile=='direction' and selected.intersection(store.parents(r)):
                    up(k)
    for k in list(selected):
        if rec[k]['kind']=='task':
            for n in rec[k]['links']:
                if n in rec and rec[n]['kind']=='estimate' and profile=='tactical':
                    up(n)
    return {k:r for k,r in rec.items() if k in selected}


def issues(s):
    cp=s['checkpoint']
    out=[]
    if s['simulation_only']:
        out.append('试算或样例，不可用于正式提交')
    if not s['batches'] and not s.get('origin',{}).get('vsav'):
        out.append('无完整已核批次')
    elif not s['batches']:
        for field in ('vsav','module'):
            path=Path(s['origin'][field])
            if not path.is_file() or sha(path)!=cp[field]:
                out.append('起点资料已变化 '+field)
    else:
        b=s['batches'][-1]
        for field,name in [('vsav','turn.vsav'),('vlog','turn.vlog'),('request','request.json'),('checkpoint','checkpoint.json')]:
            path=Path(b['root'])/name
            if not path.is_file() or sha(path)!=b[field]:
                out.append('批次文件已变化或缺失 '+name)
    if cp.get('first') not in store.SIDES or cp.get('phase') not in SOP:
        out.append('先手或阶段待核')
    return out


def stamp(s,docs):
    return dict(scope=s['scope'],viewer=s['viewer'],seq=s['seq'],snapshot=s['snapshot'],
                ruleset=s['ruleset'],rules_rev=s['records'][s['ruleset']]['rev'],
                library={k:d['sha256'] for k,d in docs.items()},
                config={k:sha(DESIGN/k) for k in ('sop.csv','profiles.csv','record.schema.json')},
                state=hashlib.sha256(json.dumps(s,sort_keys=True).encode()).hexdigest())


def recheck(s,packet,docs):
    check(packet.get('read_point')==stamp(s,docs),'读点已变，重新生成输入')
    check(not stale(docs),'规则原件已变化')
    check(not issues(s) and not packet['missing'] and not s['checkpoint'].get('pending'),
          '尚有待决、来源缺失或未核事项')
    check(packet['profile']=='execute' and packet['result']=='REVIEW_ACTION','此上下文不适用于执行审查')
    return dict(read_point_current=True,requires_legality_check=True)


def assemble(s,docs,profile,focus=None,topics=(),tags=(),budget=None,viewer=None,depth=0,assets=()):
    check(profile in PROFILES,'未知调用职责')
    if viewer and viewer!=s['viewer']:
        return handoff(s,viewer)
    cp=s['checkpoint']
    p=cp.get('pending')
    executing=profile in ('execute','resume')
    if p and executing:
        profile='resume'
    if not focus and (executing or profile in ('tactical','direction','review')):
        focus=s.get('focus')
    rec=store.active(s)
    if profile in ('direction','tactical') and focus in rec:
        if rec[focus]['kind']=='execution':
            focus=rec[focus]['data']['task']
        if profile=='direction' and rec[focus]['kind']=='task':
            focus=rec[focus]['data']['owner']
    chosen=select(rec,profile,focus)
    role=PROFILES[profile]
    tm=clock(cp)
    m0=chosen.get(focus,{})
    action=m0['data'] if m0.get('kind')=='execution' else {}
    problems=issues(s)
    if executing and not action:
        problems.append('缺 M0 进行中行动')
    if profile=='resume' and not p:
        problems.append('本检查点没有待决项')
    if profile in ('direction','tactical') and not focus:
        problems.append('需指定方向或任务')
    requested=['sequence']+role['rule_topics'].split('|')
    if tm['phase'] in SOP:
        requested+=SOP[tm['phase']]['rule_topics'].split('|')
    requested+=list(topics)
    if p and p.get('choice') in ('defender_supply','reaction','interception','retreat','loss'):
        requested.append(p['choice'])
    if action:
        requested+=action['rule_topics']
        if action['action'] not in requested:
            requested.append(action['action'])
        if action['step'] in ('defender_supply','attacker_supply','retreat','surprise','capture','loss','advance'):
            requested.append(action['step'])
    if profile=='tactical' and not topics:
        problems.append('需指定拟议行动主题')
    ruleset=rec[s['ruleset']]['data']
    check(s.get('library')==stamp(s,docs)['library'],'规则版本不符，请使用当时绑定的 --index')
    evidence=resolve(docs,requested,ruleset,s['cards'],tm['phase'],tags,depth)
    problems+=evidence['gaps']
    problems+=['原件已变化，需重建索引 '+key for key in stale(docs)]
    if executing and not s['simulation_only'] and action and s['bindings'].get(focus)!=s['snapshot']:
        problems.append('M0 未绑定本次盘面，请重核后绑定')
    cam=next(r['data'] for r in rec.values() if r['kind']=='campaign')
    if executing and cam['side_permissions'].get(s['viewer'])!='execute':
        problems.append('当前权限未开放执行')
    if executing and tm['decision_actor']!=s['viewer']:
        problems.append('当前选择不属于本方')
    if p:
        problems.append('存在待决事项，先核对答复')
        if action and (action.get('resume_event') not in cp['events'] or
                       cp['events'][action['resume_event']]['action']!='checkpoint'):
            problems.append('M0 与检查点暂停事件不符')
        if action and action['step']!=p.get('choice'):
            problems.append('M0 与检查点步骤不符')
        if action and action['step']=='defender_supply' and tm['segment_actor'] in store.SIDES and p.get('actor')==tm['segment_actor']:
            problems.append('守方与攻击方冲突')
        if action and p.get('attacker_paid_event') and p['attacker_paid_event'] not in action['completed_events']:
            problems.append('攻方支付事件与 M0 不符')
    if action and action.get('step')=='defender_supply' and not p:
        problems.append('M0 等待守方但检查点无 pending')
    event_ids=join_unique(action.get('completed_events',[])+action.get('roll_events',[])+
                          ([p['attacker_paid_event']] if p and 'attacker_paid_event' in p else []))
    if not action and s['batches']:
        event_ids=list(read_batch_events(s))
        if any(k not in s['actions'] and v['action']=='spend' for k,v in cp['events'].items()):
            problems.append('缺上游批次的付款请求，请从更早的检查点建立记忆')
    events={}
    for k in event_ids:
        if k not in cp.get('events',{}):
            problems.append('缺少已执行事件 '+k)
            continue
        result=cp['events'][k]
        if result['action']=='spend' and k not in s['actions']:
            problems.append('缺原始付款请求 '+k)
        events[k]=dict(result=result,request=s['actions'].get(k))
    balances,shortages=store.resources(s)
    problems+=shortages
    refs=set(assets)|set(action.get('moving',[]))|set(action.get('group_at_phase_start',[]))
    support=[]
    for row in s.get('support',[]):
        if int(row['since'])>s['seq'] or row['until'] and int(row['until'])<=s['seq']:
            continue
        if row.get('snapshot') and row['snapshot']!=s['snapshot']:
            continue
        if row.get('profiles') and profile not in row['profiles'].split('|'):
            continue
        if row['refs'] and not set(row['refs'].split('|')).intersection(chosen):
            continue
        support.append(row)
        if row['type']=='assignment' and row.get('asset_id'):
            refs.add(row['asset_id'])
    for x in s['holdings']:
        refs.add(x['account'])
    local=[x for x in s['visible'] if x['asset_id'] in refs or x.get('loc') in refs]
    summary={}
    for x in s['visible']:
        summary[x['kind']]=summary.get(x['kind'],0)+1
    if refs-{x['asset_id'] for x in local}-{x.get('loc') for x in local}:
        problems.append('部分引用资产未定位')
    if any(x['asset_id'] in action.get('moving',[]) and not x.get('loc') for x in local):
        problems.append('移动单位的格号未校准')
    if not s['visible']:
        problems.append('无可见盘面')
    q=s.get('decisions') or {}
    decision='等待 '+str(p['actor'])+' 决定 '+str(p['choice']) if p else None
    if q:
        decision='需补充 '+', '.join(q['missing']) if q.get('missing') else '答复已记录，按原 pending 核对后交执行器恢复'
    body={k:dict(level=r['level'],kind=r['kind'],title=r['title'],data=r['data'],source=r['source'])
          for k,r in chosen.items() if r['kind']!='estimate'}
    estimates=[r for r in chosen.values() if r['kind']=='estimate' and r['data']['observed_at']<=s['seq']]
    packet=dict(read_point=stamp(s,docs),profile=profile,focus=focus,role=role,time=tm,
                source_revisions={k:r['rev'] for k,r in chosen.items()},memory=body,
                estimates=estimates,support=support,rules=evidence,pending=p,decision=q,next=decision,
                notes={k:v for k,v in s['notes'].items() if k in chosen and not executing},
                facts=dict(events=events,visible=local,asset_count=len(s['visible']),asset_counts=summary,
                           holdings=s['holdings'],accounts={k:v for k,v in balances.items() if k in refs or v['held_T']}),
                missing=join_unique(problems),allowed_executor_actions=[])
    packet['result']='WAIT' if executing and p else (
        'BLOCKED' if executing and problems else 'REVIEW_ACTION' if executing else 'ANALYZE')
    if not executing and focus in chosen and store.ocs_vectors.configured():
        hints=store.recall(s,chosen[focus]['title'],3,exclude=chosen,required=False)
        hints=[h for h in hints if h['score']>=.65]
        if hints:
            packet['related_memory']=hints
    if budget:
        check(budget>0,'上下文预算应为正数')
        def length():
            return len(json.dumps(packet,ensure_ascii=False,separators=(',',':')))
        if length()>budget:
            packet.pop('related_memory',None)
        if length()>budget:
            packet.update(notes={},estimates=[],trimmed=['notes','estimates'])
            # Do not silently lose constraints or change the pending decision.
            if length()>budget:
                packet['oversize']=True
                packet['missing'].append('超过预算，保留必要字段，请拆分本次决策')
                if packet['result']=='REVIEW_ACTION':
                    packet['result']='BLOCKED'
    return packet


def read_batch_events(s):
    for event,action in s['actions'].items():
        if action['action'] in ('roll','spend','refit','transfer','receive'):
            yield event
