"""OCS 2.1 host bridge. Store adjudications and scheduling changes in one SQLite transaction."""
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent/'tools/ocs-decision-harness/acceptance'))
import goal
import notify

def validate(entries):
    goal.need(isinstance(entries,list),'goals must be a list')
    specs={g['id']:g for g in entries}
    goal.need(len(entries)==len(specs),'Duplicate acceptance goal')
    items=set()
    for gid,g in specs.items():
        errors=goal.validate_spec(g,specs.get(g.get('parent')))
        goal.need(not errors,'Invalid goal {}: {}'.format(gid,errors[:3]))
        item=g.get('bind',{}).get('item')
        if item:
            goal.need(item not in items,'Multiple goals for item '+item)
            items.add(item)
    return specs

def bound(state,item):
    return next((g for g in state.get('goals',{}).values()
                 if g.get('bind',{}).get('item')==item),None)

def adjudicate(s,ins):
    state=s.s
    specs=state['goals']
    fp=state['snapshot']
    path=Path(s.path).resolve().parents[1]/'index'/(fp+'.sqlite')
    # The index comes exclusively from the side-filtered VSAV reader, never from a model report.
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        meta=json.loads(db.execute('select data from meta').fetchone()[0])
        goal.need(meta['source']['sha256']==fp==ins['snapshot'],'Wrong acceptance snapshot')
        units={}
        for uid,body in db.execute('select id,body from pieces'):
            row=json.loads(body)
            if row.get('visibility')=='visible':
                units[uid]=row
    clock=dict(ins['clock'],point='end' if ins['kind']=='CLOSE' else 'start')
    facts=dict(snapshot=fp,viewer=state['side'],provider='vsav-index',clock=clock,units=units)
    # Missing pieces, ownership, hidden counters and events are never inferred as absent.
    if ins['kind']=='TOOL':
        spec=bound(state,ins['item'])
        goal.need(spec is not None,'No verified binding')
        # Evaluate bound task only. Other missions cannot expire during this check.
        specs={spec['id']:spec}
    states=state.setdefault('goal_states',{})
    results=goal.step_all(specs,states,facts)
    frag=notify.to_scheduler(ins['kind'],specs,results,ins)
    goal.need(all(k in s.required() for k in frag.get('invalidate',[])),'Unknown parent for replan')
    s.db.execute('create table if not exists acceptance_evidence(id text primary key, goal text, body text)')
    for gid,result in results.items():
        ev=result['evidence']
        s.db.execute('insert or ignore into acceptance_evidence values (?,?,?)',
                     (ev['id'],gid,json.dumps(ev,ensure_ascii=False)))
        states[gid]=result['state']
        state.setdefault('adjudications',{})[gid]=dict(
            status=result['state']['status'],rev=specs[gid]['rev'],snapshot=fp,
            evidence=ev['id'],requests=result['requests'])
    return frag

def close(s,ins,report):
    for key in ('facts','events'):
        goal.need(not any(x.startswith('accept:') for x in report.get(key,[])),
                  'Acceptance facts and events belong to the checker')
    if ins['kind']=='CLOSE' and s.s.get('goals'):
        frag=adjudicate(s,ins)
        for item,outcome in frag.get('resolve',{}).items():
            goal.need(report.get('resolve',{}).get(item,outcome)==outcome,
                      'Conflicting resolution for '+item+'. Leave bound items to the checker.')
        report=notify.merge(report,frag)
    return report
