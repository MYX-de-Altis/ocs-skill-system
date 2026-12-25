"""Segment builder. Only Python state changes here. No Java, files, rolls or ledger writes."""
from copy import deepcopy
import json
from resolve import Resolver
from actions import Plan
from native import sha, require, segment
from board import Board

def air_boundary(space, operation):
    # Patrol presence is not itself a request for a decision.
    if not space or 'patrol' not in space:
        return 'unknown_airspace'
    if operation=='return':
        return None
    if operation in ('transit','transfer_leg') and operation in space.get('no_check_transit',[]):
        return None
    return 'intercept_or_roll'

def classify(field,t):
    op=t['op']
    if field.actor not in field.auth:
        return 'decision'
    if op!='move':
        if op in ('overrun','regular','supply_check','barrage'):
            return 'interaction_or_roll'
        if op in ('bombing','hip_shoot','trainbusting','port','airbase'):
            return 'mission_resolution'
        return 'unknown_action'
    keys=t['units']
    path=t.get('path') or field.route(keys[0])[t['target']]['path']
    if not path or path[-1]!=t['target'] or t.get('when'):
        return 'route_or_condition'
    units=[field.stats(k) for k in keys]
    for k,u in zip(keys,units):
        if u['kind'] not in ('ground','gun','hq') or u['mobility'] not in ('leg','track','truck'):
            return 'unknown_unit'
        if u['dg'] or u['oos']:
            return 'unit_status'
        if u['mobility']!='leg' and not u['state'].get('fueled') and k not in field.s['fuel']:
            return 'fuel_payment'
    for h in path:
        if h not in field.tiles:
            return 'unknown_hex'
        if any(i not in {u['id'] for u in units} for i in field.index.get(h,[])):
            return 'occupied_or_marker'
        # Same movement types and EZOC stops as Resolver.do_move and Field.routes.
        if field.zoc(h,field.actor,False) and any(u['mobility']=='truck' for u in units):
            return 'effective_ezoc'
    return None

def build(src,profile,order,finish=False):
    fp=sha(src)
    require(order['sha256']==fp,'wrong VSAV for segment')
    prev={}
    cp=src.with_name('checkpoint.json')
    if src.name=='turn.vsav' and cp.is_file():
        prev=json.loads(cp.read_text('utf-8-sig'))
        require(prev['vsav']==fp,'checkpoint mismatch')
    if prev.get('pending') or 'answer' in order:
        return dict(status='CHECKPOINT',reason='pending',order=order,remaining=[])
    data=json.loads(profile.read_text('utf-8-sig'))
    board=Board(segment.read(src)[1])
    plan=Plan(board,([],{}),None,prev)
    model=Resolver(plan,dict(order=deepcopy(order),profile=data,profile_sha=sha(profile)),prev)
    trace=[]
    batch=[]
    deferred=[]
    reason=None
    for idx,raw in enumerate(order['tasks']):
        t=deepcopy(raw)
        try:
            reason=classify(model,t)
            if reason:
                # A known interaction with no pending movement is a single bounded task.
                if not batch and not reason.startswith('unknown') and reason!='route_or_condition':
                    batch.append(raw)
                deferred=order['tasks'][len(batch):]
                break
            model.do_move(t)
            trace.append(dict(target=t['target'],units=t['units'],mp=dict(model.s['mp'])))
            batch.append(raw)
        except (KeyError,ValueError,IndexError,TypeError,AttributeError) as exc:
            reason='uncertain: '+str(exc)
            deferred=order['tasks'][idx:]
            break
    require(sha(src)==fp,'input changed during staging')
    return dict(status=('REVIEW' if not batch else 'CHECKPOINT' if reason or finish else 'CONTINUE'),
                reason=reason or ('handoff' if finish else 'deterministic'),
                order=dict(order,tasks=batch) if batch else None,remaining=deferred,trace=trace)

if __name__=='__main__':
    import sys
    from pathlib import Path
    try:
        req=json.loads(sys.stdin.buffer.read().decode('utf-8-sig'))
        profile=Path(req['profile'])
        if 'air_leg' in req:
            leg=req['air_leg']
            space=json.loads(profile.read_text('utf-8-sig')).get('airspace',{}).get(leg['hex'])
            reason='interaction_or_roll' if any(leg.get(k) for k in ('interaction','roll','uncertain')) else air_boundary(space,leg['operation'])
            result=dict(status='CHECKPOINT' if reason else 'CONTINUE',reason=reason,assessment_only=True)
        else:
            result=build(Path(req['vsav']),profile,req['order'],req.get('finish',False))
        print(json.dumps(result))
    except Exception as exc:
        print(json.dumps(dict(error=str(exc))),file=sys.stderr)
        sys.exit(2)
