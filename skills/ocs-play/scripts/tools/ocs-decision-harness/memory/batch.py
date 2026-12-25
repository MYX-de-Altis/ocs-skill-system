"""Read-only importer for already published local VASSAL turn batches."""
from pathlib import Path
import sys
from rules import HERE, check, read, sha
import store

VASSAL=HERE.parent/'vassal'


def start(s,path,module,first=None):
    check(not s['snapshot'] and not s['simulation_only'],'只能绑定新局')
    digest=sha(path)
    phase,assets=board(path,s['viewer'])
    check(digest==sha(path),'盘面已变化')
    for asset in assets:
        asset['snapshot']=digest
    s.update(snapshot=digest,visible=assets,
             checkpoint=dict(phase=phase,first=first,vsav=digest,module=sha(module),events={},pending=None),
             origin=dict(vsav=str(Path(path).resolve()),module=str(Path(module).resolve())))


def board(path,side):
    sys.path.insert(0,str(VASSAL))
    try:
        from board import Board
        from native import segment
    finally:
        sys.path.pop(0)
    b=Board(segment.read(path)[1])
    assets=[]
    # GBII aircraft and ground counters use the module seat "Allies".
    seats=('Allied','Allies') if side=='Allied' else (side,)
    for uid,u in b.units.items():
        if not any(('sides:'+seat+':') in b.g[uid] for seat in seats) and u['name']!=side+' Supply':
            continue
        _,x,y=u['position']
        loc=u['hex'] if x<8633 and y<10852 else None
        kind='supply' if u['name']==side+' Supply' else 'counter'
        assets.append(dict(asset_id=uid,name=u['name'],side=side,kind=kind,loc=loc,
                           position=list(u['position']),actual_T=u['state'].get('T'),observed_state=u['state']))
    return b.phase,assets


def inspect_batch(root):
    root=Path(root).resolve()
    check(not (root.parent/(root.name+'.journal')/'active').exists(),'批次执行中或存在未解决的恢复锁')
    cp=read(root/'checkpoint.json')
    manifest=read(root/'request.json')
    req=manifest['request']
    v=cp['verification']
    check(manifest['module']==cp['module'] and v['status']=='MATCH' and v['states']>0,'批次未通过回放')
    check(len(req['actions'])==v['steps']==len(v['sop']) and cp['phase']==v['sop'][-1],'阶段或步数不符')
    check(sha(root/'turn.vsav')==cp['vsav'] and sha(root/'turn.vlog')==cp['vlog'],'存档或日志指纹不符')
    seen=set()
    for a in req['actions']:
        key=a['event']
        check(key not in seen and cp['events'][key]['action']==a['action'],'事件不一致')
        seen.add(key)
        if a['action']=='spend':
            pre,post=cp['events'][key]['debit']
            check(pre-post==a['amount_T'],'扣费额不符')
        if a['action']=='roll' and 'dice' in a:
            check(a['dice']==cp['events'][key]['dice'],'骰序不符')
    if cp['pending']:
        last=req['actions'][-1]
        check(last['action']=='checkpoint' and last['pending']==cp['pending'],'待决不一致')
    return cp,req,dict(root=str(root),module=cp['module'],start=req['sha256'],vsav=cp['vsav'],
                       vlog=cp['vlog'],request=sha(root/'request.json'),checkpoint=sha(root/'checkpoint.json'))


def sync(path,root,expected,source=None,module=None):
    root=Path(root)
    cp,req,receipt=inspect_batch(root)
    if source:
        check(sha(source)==receipt['start'],'起点存档不符')
    if module:
        check(sha(module)==cp['module'],'模组指纹不符')
    last=store.get(path)
    if any(r['request']==receipt['request'] for r in last['batches']):
        check(any(r['request']==receipt['request'] and r['checkpoint']==receipt['checkpoint']
                  for r in last['batches']), '同一请求出现不同结果')
        return last
    phase,assets=board(root/'turn.vsav',last['viewer'])
    check(phase==cp['phase'] and sha(root/'turn.vsav')==cp['vsav'],'盘面变动或阶段不符')
    for x in assets:
        x['snapshot']=cp['vsav']
    def mutate(s):
        old=s['checkpoint']
        check(not s['simulation_only'],'试算库不能接收正式批次')
        check(not s['snapshot'] or s['snapshot']==receipt['start'],'不能跳过中间盘面')
        check(not old or old['module']==cp['module'],'模组版本变动')
        if not old:
            check(source and module,'首次同步需同时提供本地起始 VSAV 和 VMOD')
        if old.get('pending'):
            a=req['actions'][0]
            check(a['action']=='resume' and a['pending']==old['pending'] and a['decision'],'未正确恢复待决事项')
        check(all(cp['events'].get(k)==x for k,x in old.get('events',{}).items()),'已有事件被修改或遗漏')
        for a in req['actions']:
            check(a['event'] not in s['actions'],'重复事件 '+a['event'])
            s['actions'][a['event']]=a
        s['batches'].append(receipt)
        s.update(checkpoint=cp,snapshot=cp['vsav'],visible=assets,decisions={})
        return dict(type='batch',receipt=receipt,events=[a['event'] for a in req['actions']])
    return store.update(path,expected,mutate)
