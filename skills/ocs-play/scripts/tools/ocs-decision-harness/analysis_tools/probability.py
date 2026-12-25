"""Exact L0 distributions. All inputs are fixed before rolling. No game state or RNG."""
from collections import Counter
from math import factorial
from .combat import check, fields, flag, integer, number, distribution, ground, crt


def joint_rows(counts, names, total):
    check(sum(counts.values())==total,'incomplete joint table')
    return [dict(zip(names,keys),ways=w,p=w/total) for keys,w in counts.items() if w]


def battle(d):
    # Apply the current odds column before all shifts, including odds outside the table.
    check(not {'shift','drm'}.intersection(d),'use AR and separate surprise/combat modifiers')
    result=ground(d)
    n=result['denominator']
    joint,final,columns=Counter(),Counter(),Counter()
    for who,count in result['surprise']['ways'].items():
        for shift in range(1,7):
            change={'none':0,'attacker':shift,'defender':-shift}[who]
            col=crt.shift_column(result['crt_column'],change)
            columns[col]+=count
            for dice,ways in crt.DICE_2D6.items():
                raw=crt.CRT[col][crt.clamp_roll(dice+result['combat_drm'])]
                joint[who,col,raw]+=ways*count
                final[raw]+=ways*count
    check(dict(final)==result['ways'],'CRT calculation mismatch')
    result['final_crt_column']=distribution(columns,216)
    odds=dict(zip(crt.CRT_COLUMNS,crt.TERRAIN_ROWS[result['terrain']]))
    result['final_odds']=distribution({odds[k]:w for k,w in columns.items()},216)
    if flag(d.get('joint',False)):
        result['joint']=joint_rows(joint,['surprise','column','result'],n)
        for row in result['joint']:
            row['odds']=odds[row['column']]
    result['boundary']='allocate_losses_and_options'
    return result


def flak(d,full):
    if 'flak_drm' in d:
        check(not set(d).intersection(('enemy_air_level','hq','aa','patrol','fighter')),
              'flak_drm already includes all modifiers')
        return integer(d['flak_drm'])
    level=integer(d.get('enemy_air_level',d.get('target_level',0)))
    if d['event']=='airbase':
        check(level==d['target_level'],'flak must use the target base level')
    aa=integer(d.get('aa',0))
    check(level>=0 and aa>=0,'invalid airbase or AA')
    bonus=level+aa+int(flag(d.get('hq',False)))+int(len(full)>=3)
    if flag(d.get('patrol',False)):
        bonus+=1 if flag(d['fighter']) else 2
        bonus+=int(d['event']=='trainbusting')
    return bonus


def mission(d):
    """One row per loss recipient. Index zero is the no-loss branch."""
    full=d['aircraft']
    back=d['damaged']
    check(isinstance(full,list) and isinstance(back,list) and 1<=len(full)==len(back)<=4,
          'provide paired strengths for 1..4 aircraft')
    check(all(number(y)<=number(x) for x,y in zip(full,back)) and
          (number(sum(full))>=1 or d['event']=='flak'),
          'invalid air strengths')
    if d['event']=='hip_shoot':
        check(len(full)==1 and flag(d.get('spotter',True)), 'Hip Shoot needs one aircraft and observation')
    fields(d.get('tie',{}),'W S')
    check('fighter' not in d or d.get('patrol') is True,'fighter applies only in patrol zone')
    drm=flak(d,full)
    hits=crt.count_2d6_ge(11-drm)
    loss=Counter({0:(36-hits)*6})
    for roll in range(1,7):
        who=crt.MISSION_LOSS_TABLE[len(full)][roll-1]
        if who in ('W','S'):
            value=(min if who=='W' else max)(full)
            options=[i+1 for i,x in enumerate(full) if x==value]
            if len(options)>1 and hits:
                who=integer(d.get('tie',{}).get(who,0))
                check(who in options,'preselect 1-based tie.'+('W' if roll==5 else 'S')+' among '+str(options))
            else:
                who=options[0]
        else:
            who+=1
        loss[who]+=hits
    power={i:sum(full)-(full[i-1]-back[i-1] if i else 0) for i in loss}
    return loss,power,dict(flak_drm=drm,p_flak_hit=hits/36,
        p_aircraft_loss=[loss[i]/216 for i in range(1,len(full)+1)],
        p_no_fire=sum(w for i,w in loss.items() if power[i]<1)/216)


# OCS 4.3, facility chart. Cells give level/hit count, trainbusting and
# the individual air unit loss threshold in that order. 0 means no check.
FACILITY=(
    ('000','000','000','000','000','000','005','105'),
    ('000','000','000','000','000','005','104','104'),
    ('000','000','000','000','005','105','104','104'),
    ('000','000','000','016','115','114','114','214'),
    ('000','006','016','115','114','214','214','213'),
    ('006','015','115','114','114','214','213','213'))


def facility(d,strength):
    check(not d.get('shift',0),'facility table has no shifts')
    target=d['event']
    if target=='airbase':
        planes=integer(d['planes'])
        level=integer(d['target_level'])
        check(0<=planes<=64 and level>=0,'invalid base')
    else:
        planes=0
    damage=integer(d.get('existing_hits',0))
    check(0<=damage<=4,'invalid existing port hits')
    col=sum(strength>=s for s in (2,3,5,11,21,41,81))
    out=Counter()
    for row in FACILITY:
        points,tb,threshold=map(int,row[col]) if strength>=1 else (0,0,0)
        if target=='trainbusting':
            out['trainbusting' if tb else 'miss']+=1
        elif target=='port':
            out['hits_'+str(min(4-damage,points))]+=1
        else:
            hit=7-threshold if threshold else 0
            for n in range(planes+1):
                choose=factorial(planes)//factorial(n)//factorial(planes-n)
                ways=choose*hit**n*(6-hit)**(planes-n)
                if ways:
                    out['levels_%d_air_losses_%d'%(min(max(level-1,0),points),n)]+=ways
    return out,6**(1+planes)


def modifiers(d,air,facility_target):
    # Shifts are applied once, after recomputing actual remaining strength.
    details={'target_re','terrain','hedgehog','strat','short_range','long_range','spotter'}
    if facility_target:
        check(not d.get('shift',0) and not details.intersection(d),'facility target takes no modifiers')
        return 0,False
    if 'shift' in d:
        check(not (details-{'spotter'}).intersection(d),'choose net shift or detailed shifts')
        return integer(d['shift']),False
    shift=0
    if 'target_re' in d:
        re=number(d['target_re'])
        shift=-1 if re<=1 else sum(re>n for n in (3,4,5,6))
    shift+={'open':0,'close':-1,'very close':-1,'extra close':-2}[d.get('terrain','open')]
    h=integer(d.get('hedgehog',0))
    check(0<=h<=4,'invalid hedgehog level')
    shift-=int(h>0)
    if not flag(d.get('spotter',True)):
        shift-=3
    shift+=3*int(flag(d.get('strat',False)))
    check(air or not {'short_range','long_range'}.intersection(d),'range effects require aircraft')
    shift+=int(flag(d.get('short_range',False)))-int(flag(d.get('long_range',False)))
    return shift,h>=3


AIR=' aircraft damaged enemy_air_level hq aa patrol fighter flak_drm tie'


def firing(d):
    event=d['event']
    air=event in ('hip_shoot','bombing','trainbusting') or 'aircraft' in d
    facilities=event in ('airbase','trainbusting','port')
    allowed='event joint'+(AIR if air else ' strength')
    if facilities:
        allowed+={'airbase':' planes target_level','trainbusting':'','port':' existing_hits'}[event]
    else:
        allowed+=' shift target_re terrain hedgehog strat spotter bracket_half_as_dg'
        allowed+=' short_range long_range' if air else ' ship_to_shore'
    fields(d,allowed)
    for key in ('spotter','bracket_half_as_dg'):
        if key in d:
            flag(d[key])
    check(event!='barrage' or not air, 'use bombing for air missions')
    if air:
        check('strength' not in d and not d.get('ship_to_shore'), 'invalid air mission options')
        loss,power,info=mission(d)
    else:
        strength=number(d['strength'])
        check(strength>=1,'insufficient fire strength')
        loss,power,info={0:1},{0:strength},{}
    ship=flag(d.get('ship_to_shore',False))
    shift,fortified=modifiers(d,air,facilities)
    bracket=air or ship or fortified or flag(d.get('bracket_half_as_dg',False)) or not flag(d.get('spotter',True))
    final,joint,table=Counter(),Counter(),Counter()
    for i,weight in loss.items():
        if not weight:
            continue
        strength=power[i]
        if facilities:
            outcomes,denom=facility(d,strength)
        else:
            denom=216
            outcomes=Counter()
            if strength<1:
                raw={'no_fire':36}
            else:
                raw,_,_=crt.barrage_probabilities(strength,shift,bracket,ship)
            for value,count in raw.items():
                table[value]+=weight*count
                if value in ('1/2','[1/2]'):
                    outcomes['DG']+=count*3
                    outcomes['DG+1']+=count*3
                elif value in ('-','no_fire'):
                    outcomes['miss']+=count*6
                elif value=='DG':
                    outcomes['DG']+=count*6
                else:
                    outcomes['DG+'+value]+=count*6
        for outcome,count in outcomes.items():
            final[outcome]+=weight*count
            joint[i,strength,outcome]+=weight*count
    total=sum(loss.values())*denom
    result=distribution(final,total)
    result.update(info)
    result['p_effect']=sum(w for k,w in final.items() if k not in ('miss','hits_0','levels_0_air_losses_0'))/total
    if not facilities:
        result['shift']=shift
        result['table_results']=distribution(table,total//6)
        result['p_dg']=result['p_effect']
        result['p_step_loss']=sum(w for k,w in final.items() if '+' in k)/total
        result['expected_loss']=sum(w*int(k.split('+')[1]) for k,w in final.items() if '+' in k)/total
        result['column']=crt.BARRAGE_COLUMNS[crt.shifted_barrage_column_index(power[0],shift)]
    if flag(d.get('joint',False)):
        result['joint']=joint_rows(joint,['aircraft_hit','remaining_strength','result'],total)
    result['boundary']='apply_result_or_choose_losses'
    return result


def air_combat(d):
    drm=integer(d['attack_rating'])-integer(d['defense_rating'])+integer(d.get('modifier',0))
    out=Counter()
    for dice,w in crt.DICE_2D6.items():
        side='attacker' if dice+drm<7 else 'defender' if dice+drm>7 else 'both'
        out[side+'_abort']+=4*w
        out[side+'_abort_and_loss']+=2*w
    return dict(distribution(out,216),boundary='next_air_combat_pair_or_end')


def dice_tree(node,depth=0):
    """A finite roll table; a string is a terminal outcome, never an instruction."""
    if isinstance(node,str):
        check(node.strip(),'empty leaf')
        return Counter({node:1}),1
    check(depth<10 and isinstance(node,dict) and set(node)=={'dice','results'},'expected a finite dice tree')
    dice=integer(node['dice'])
    check(dice in (1,2),'choose 1d6 or 2d6 sum')
    counts=crt.DICE_1D6 if dice==1 else crt.DICE_2D6
    rows=node['results']
    check(isinstance(rows,dict) and set(rows)==set(map(str,counts)),'cover every possible sum exactly once')
    branches=[(w,dice_tree(rows[str(k)],depth+1)) for k,w in counts.items()]
    common=max(n for _,(_,n) in branches)
    ways=Counter()
    for w,(out,n) in branches:
        for outcome,count in out.items():
            ways[outcome]+=count*w*(common//n)
    return ways,common*6**dice


def evaluate(d):
    check(isinstance(d,dict),'expected one event')
    event=d['event']
    if event in ('hip_shot','hip shot','hip shoot'):
        event='hip_shoot'
        d=dict(d,event=event)
    check(not set(d).intersection(('roll','action','dice','source','table')), 'expected an event without real dice')
    if d.get('pending'):
        return dict(event=event,status='WAIT',pending=d['pending'])
    d={k:v for k,v in d.items() if k!='pending'}
    if event=='flak':
        fields(d,'event'+AIR)
        loss,_,info=mission(d)
        del info['p_no_fire']
        r=dict(distribution(loss,216),boundary='apply_aircraft_loss',**info)
    elif event in ('overrun','regular'):
        check(d.get('mode',event)==event,'conflicting mode')
        r=battle(dict(d,mode=event))
    elif event in ('hip_shoot','bombing','barrage','trainbusting','airbase','port'):
        r=firing(d)
    elif event=='air_combat':
        fields(d,'event attack_rating defense_rating modifier')
        r=air_combat(d)
    elif event=='dice_tree':
        fields(d,'event tree')
        r=distribution(*dice_tree(d['tree']))
    else:
        raise ValueError('unsupported probability event '+str(event))
    return dict(r,event=event,status='ANALYSIS')
