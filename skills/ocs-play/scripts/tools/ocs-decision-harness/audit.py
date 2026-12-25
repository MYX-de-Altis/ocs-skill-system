"""Sensitivity checks with fixed model judgements. Do not impute unevaluated replies."""
from copy import deepcopy
from engine import Session
from offline import read

def variation(engine,ctx,label,depth,**overrides):
    cfg=dict(engine.cfg,**overrides)
    original=ctx['levels'][0]['nodes'][0]
    active={original['id']:{}}
    layers=[]
    needed={}
    for level in ctx['levels'][:depth]:
        rows=[]
        following={}
        for source in level['nodes']:
            if source['id'] not in active:continue
            n=deepcopy(source)
            rows.append(n)
            acts=n['actions']
            keep=engine.gate(acts,{a['id']:a['model']for a in acts},cfg)
            n['retained_mass']=sum(a['model']['mass'] for a in keep)
            for a in keep:
                for outcome,b in a['transitions'].items():
                    if level['depth']>=depth:b['child']=None
                    if b['child']:
                        following[b['child']]=dict(goal=b['goal'],via=a['id'],outcome=outcome)
        for missing in sorted(set(active)-{n['id']for n in rows}):needed[missing]=active[missing]
        if rows:layers.append(dict(depth=level['depth'],nodes=rows))
        active=following
        if not active:break
    needed.update(active)
    root=layers[0]['nodes'][0]
    result=dict(label=label,depth=depth,kept=[a['id']for a in root['actions']if a['kept']],
                mass=root['retained_mass'],missing=needed,best=None)
    if not needed:
        best=engine.solve(dict(levels=layers,frontier=[]))['best']
        if best:result['best']=dict(id=best['id'],label=best['label'],value=best['value'])
        result['ranking']=[dict(id=x['id'],label=x['label'],value=x['value']) for x in
            sorted((a for a in root['actions'] if a['kept']),key=lambda a:(-a['value'],a['expected_t'],a['expected_air']))]
    return result

def audit(folder,result):
    e=Session(read(folder/'scenario.json'),read(folder/'freeze.json'))
    rows=[]
    for ctx in result['history']:
        cfg=e.cfg
        depth=cfg['depth']
        rows.append([] if not ctx['levels'] else [
            variation(e,ctx,'当前配置',depth),
            variation(e,ctx,'只取首选',depth,mode='top_k',width=1),
            variation(e,ctx,'累计权重 ≥ '+format(cfg['mass'],'.1%'),depth,mode='mass'),
            variation(e,ctx,'全部合法行动',depth,mode='top_k',width=len(e.d['actions']),min_help=0),
            variation(e,ctx,'只看一步 · 全部合法行动',1,mode='top_k',width=len(e.d['actions']),min_help=0)
        ])
    return rows

