"""Deterministic queries against the same local OCS calculator as the frozen studies."""
from collections import Counter
import math
import re
from . import ocs_crt_calculator as crt


def check(value, message):
    if not value:
        raise ValueError(message)


def number(n):
    check(type(n) in (int, float) and math.isfinite(n) and n >= 0, 'expected a finite nonnegative number')
    return n


def integer(n):
    check(type(n) is int, 'expected integer')
    return n


def flag(value):
    check(type(value) is bool, 'expected boolean')
    return value


def fields(d, allowed):
    check(isinstance(d,dict),'expected object')
    extra=set(d)-set(allowed.split())
    check(not extra,'unexpected parameters '+', '.join(sorted(extra)))


def force(d, side, ar):
    if side+'_units' not in d:
        check(ar+'_adjustment' not in d,'totals require the adjusted AR')
        return number(d[side]), integer(d[ar])
    rows = d[side+'_units']
    check(side not in d and ar not in d, 'supply either units or totals')
    check(isinstance(rows,list) and rows,'supply at least one unit')
    for u in rows:
        fields(u,'id strength factor rating guide')
        check(isinstance(u['id'],str) and u['id'].strip(),'expected unit id')
    ratings = [integer(u['rating']) for u in rows]
    guides = [r for r,u in zip(ratings,rows) if flag(u.get('guide',False))]
    check(len(guides)<=1,'multiple leaders')
    strength = sum(number(u['strength'])*number(u.get('factor',1)) for u in rows)
    rating = guides[0] if guides else max(ratings)
    return number(strength), rating+integer(d.get(ar+'_adjustment',0))


def column(a,d,t):
    check(t in crt.TERRAIN_ROWS, 'unknown terrain')
    if a==d==0:
        a=d=1
    col=crt.terrain_crt_column(a,d,t)[1] if d else crt.CRT_COLUMNS[-1]
    return col or crt.CRT_COLUMNS[0]


def distribution(ways,total):
    check(total>0 and sum(ways.values())==total, 'incomplete distribution')
    return dict(ways=dict(ways),denominator=total,probability={key:v/total for key,v in ways.items()})


def ground(d):
    fields(d,'table event joint mode att def ar_a ar_d terrain hedgehog surprise_def_bonus '
             'combat_def_bonus att_units def_units ar_a_adjustment ar_d_adjustment in_exploitation')
    mode=d.get('mode','regular')
    check(mode in ('regular','overrun'),'expected regular or overrun')
    a,ra=force(d,'att','ar_a')
    b,rb=force(d,'def','ar_d')
    ids=[u['id'] for side in ('att_units','def_units') for u in d.get(side,[])]
    check(len(set(ids))==len(ids),'duplicate unit id')
    terrain=d['terrain']
    level=integer(d.get('hedgehog',0))
    check(0<=level<=4,'hedgehog outside 0..4')
    check(not ('hedgehog' in d and ('surprise_def_bonus' in d or 'combat_def_bonus' in d)),
          'use hedgehog or separate modifiers')
    sb=integer(d.get('surprise_def_bonus',int(level>0)))
    cb=integer(d.get('combat_def_bonus',level))
    col=column(a,b,terrain)
    cases,n,surprise=crt.outcome_probabilities_with_surprise(col,ra,rb,mode=='regular',sb,cb)
    result=distribution(cases,n)
    result.update(mode=mode,att=a,ar_a=ra,ar_d=rb,defense=b,terrain=terrain,crt_column=col,
                  odds=crt.TERRAIN_ROWS[terrain][crt.CRT_COLUMNS.index(col)],
                  surprise_drm=ra-rb-sb,combat_drm=ra-rb-cb,surprise=distribution(surprise,36))
    for side,points,mandatory in (
            ('attacker',crt.attacker_result_points,crt.attacker_mandatory_result_points),
            ('defender',crt.defender_result_points,crt.defender_mandatory_result_points)):
        totals,losses=Counter(),Counter()
        for row,w in cases.items():
            totals[points(row)]+=w
            losses[mandatory(row)]+=w
        result[side]=dict(result_points=distribution(totals,n),mandatory_losses=distribution(losses,n),
                          expected_points=sum(k*v for k,v in totals.items())/n,
                          expected_mandatory=sum(k*v for k,v in losses.items())/n,
                          p_mandatory=(n-losses[0])/n)
        if side=='defender':
            result[side]['lower_tail_points']={str(f):crt.defender_favorable_tail_expected_points(totals,n,f)
                                                for f in (.8,.66,.5,.33,.2)}
    # The chart also contains "Ao1 e4", separate from the "Ae4" spelling.
    can_exploit=not flag(d.get('in_exploitation',False)) and mode=='regular'
    result['exploitation_by_ar']={
        str(ar):sum(w for row,w in cases.items() if can_exploit and
                    any(int(x)<=ar for x in re.findall(r'e([234])\b',row)))/n
        for ar in (2,3,4,5)}
    if not can_exploit:
        effective=Counter()
        for row,w in cases.items():
            effective[re.sub(r'A?e[234]\b','',row).strip().replace('  ',' ') or '-']+=w
        result['effective_results']=distribution(effective,n)
    return result


def calculate(d):
    check(isinstance(d,dict),'expected a calculator object')
    table=d.get('table','crt')
    check(table in ('crt','barrage','air_barrage'),'unsupported table')
    check(not {'dice','roll','event','action','pending'}.intersection(d),'only fixed-input queries are allowed')
    if table=='crt':
        check('joint' not in d,'use probability for joint CRT tables')
        check('shift' not in d and 'drm' not in d,'supply AR and defensive modifiers before surprise')
        return ground(d)
    from .probability import evaluate
    return evaluate(dict({k:v for k,v in d.items() if k!='table'},
                         event='bombing' if table=='air_barrage' else 'barrage'))
