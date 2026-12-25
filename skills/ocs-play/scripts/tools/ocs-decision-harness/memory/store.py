"""A local, single-side, versioned memory. Does not issue VASSAL commands."""
from pathlib import Path
import copy
import json
import sqlite3
import zlib
from contextlib import closing
import re
from jsonschema import Draft7Validator
from rules import DESIGN, read, check, table, join_unique
from rules import ocs_vectors

SCHEMA = Draft7Validator(read(DESIGN/'record.schema.json'))
SIDES = ('Axis','Allied')


def active(s):
    return {k:r for k,r in s['records'].items() if r['since']<=s['seq']
            and (r['until'] is None or s['seq']<r['until'])}


def recall(s,query,limit=5,kind=None,level=None,exclude=(),required=True):
    """Only active, visible records at the requested revision. No authorization effects."""
    check(limit>0 and query.strip(),'无效的语义检索参数')
    rec=active(s)
    entries=[]
    for k,r in rec.items():
        if r['scope']!=s['scope'] or r['visibility'] not in ('public',s['viewer']):
            continue
        if k in exclude or (kind and r['kind']!=kind) or (level and r['level']!=level):
            continue
        if r['kind']=='estimate' and (r['data']['observed_at']>s['seq'] or not required):
            continue
        if not required and r['kind']=='execution':
            continue
        values=' '.join(str(v) for v in r['data'].values() if isinstance(v,(str,list)))
        entries.append((k,(r['title']+' '+values)[:360]))
    results=ocs_vectors.rank(query,entries,limit,required)
    return [dict(id=k,score=score,kind=rec[k]['kind'],level=rec[k]['level'],
                 title=rec[k]['title'],rev=rec[k]['rev']) for k,score in results or []]


def parents(r):
    d=r['data']
    fields={'execution':['task'],'task':['owner','supports','depends_on'],
            'turn':['strategy_ids'],'strategy':['direction'],'direction':['grand_ids'],
            'campaign':['rule_set']}.get(r['kind'],[])
    result=[]
    for name in fields:
        v=d[name]
        result.extend(v if isinstance(v,list) else [v])
    return join_unique(result)


def validate(s):
    rec=active(s)
    def expect(k,kind):
        check(k in rec and rec[k]['kind']==kind,'无有效 '+kind+' '+str(k))
        return rec[k]['data']
    expect(s['ruleset'],'rules')
    check(sum(r['kind']=='campaign' for r in rec.values())==1,'需要唯一 M4 战役')
    for k,r in s['records'].items():
        errors=list(SCHEMA.iter_errors(r))
        check(not errors,'记录不符合规范 '+k+(' '+errors[0].message[:180] if errors else ''))
        check(r['id']==k and r['scope']==s['scope'] and r['visibility'] in (s['viewer'],'public'),
              '记录越界 '+k)
        check(r['since']<=s['seq'] and (r['until'] is None or r['until']>r['since']), '无效时点 '+k)
        check(all(x in s['records'] for x in r['links']), '未知关联 '+k)
    visited=set()
    def task(k,trail):
        check(k not in trail,'任务依赖成环 '+k)
        if k in visited:
            return
        for dep in expect(k,'task')['depends_on']:
            task(dep,trail|{k})
        visited.add(k)
    for k,r in rec.items():
        d=r['data']
        kind=r['kind']
        if kind=='direction' and d['status']=='live':
            for g in d['grand_ids']:
                expect(g,'grand')
            ids=[n for n,x in rec.items() if x['kind']=='strategy' and x['data']['direction']==k
                 and x['data']['status']=='active']
            check(ids==[d['strategy_id']], '存续方向必须有唯一有效 L3 '+k)
        if kind=='strategy' and d['status']=='active':
            check(expect(d['direction'],'direction')['status']=='live','L3 方向已撤销')
        if kind=='campaign':
            check(d['rule_set']==s['ruleset'] and d['side']==s['viewer'],'战役视角或规则不符')
        if kind=='turn':
            for n in d['strategy_ids']:
                check(expect(n,'strategy')['status']=='active','L2 关联失效 L3 '+n)
        if kind=='task':
            task(k,set())
            check(expect(d['owner'],'direction')['status']=='live','任务归属无效 '+k)
            for n in d['supports']:
                expect(n,'turn')
        if kind=='execution':
            expect(d['task'],'task')
    tags=set()
    for card in s['cards']:
        check(card['rule_id'] and card['topic'] and card['summary'] and card['rule_id'] not in tags,'规则卡缺项或重复')
        tags.add(card['rule_id'])
    ids=set()
    for h in s['holdings']:
        check(h['id'] not in ids and expect(h['owner'],'direction')['status']=='live','预留重复或失去归属')
        ids.add(h['id'])
        granted,used,released=(int(h[x]) for x in ('granted_T','paid_T','released_T'))
        check(min(granted,used,released)>=0 and used+released<=granted,'预留金额无效')
    for n in s['bindings']:
        expect(n,'execution')
    if s.get('focus'):
        check(s['focus'] in rec,'焦点记录已失效')
    for x in s['visible']:
        check(x['snapshot']==s['snapshot'] and x['side']==s['viewer'],'资产快照或阵营不符')
    seen=set()
    for row in s.get('support',[]):
        check(row['id'] and row['id'] not in seen and row['source'] and row['text'],'辅助资料缺字段或 ID 重复')
        check(row['side'] in (s['viewer'],'public'),'辅助资料阵营不符')
        check(row['type'] in ('arrival','terrain','observation','experience','assignment','alert'),
              '未知辅助资料类型')
        check(all(k in s['records'] for k in filter(None,row['refs'].split('|'))),'辅助资料引用未知')
        check(int(row['since'])<=s['seq'] and (not row['until'] or int(row['until'])>int(row['since'])),
              '辅助资料知悉时间错误')
        seen.add(row['id'])


def resources(s):
    # A stack account and a vehicle account must never be added together.
    balances,issues={},[]
    seen=set()
    for a in s['visible']:
        key=a['asset_id']
        check(key not in seen,'资产重复 '+key)
        seen.add(key)
        val=a.get('actual_T')
        if val is not None and val!='':
            check(int(val)>=0,'库存为负')
            balances[key]=dict(actual_T=int(val),held_T=0)
    # Loose supply is pooled by hex on demand. Never pool truck cargo.
    accounts={h['account'] for h in s['holdings']}
    for x in s['visible']:
        if x.get('loc') in accounts and x['kind']=='supply' and x['asset_id']!=x['loc']:
            check(x['asset_id'] not in accounts,'同一批库存不能同时按格号和算子 ID 预留')
            value=balances.pop(x['asset_id'],{}).get('actual_T')
            row=balances.setdefault(x['loc'],dict(actual_T=0,held_T=0))
            row['actual_T']=None if value is None or row['actual_T'] is None else row['actual_T']+value
    payments=set()
    for h in s['holdings']:
        a=balances.setdefault(h['account'],dict(actual_T=None,held_T=0))
        a['held_T']+=int(h['granted_T'])-int(h['released_T'])-int(h['paid_T'])
        total=0
        for event in filter(None,h.get('paid_event','').split('|')):
            x=s['actions'].get(event,{})
            if (event in payments or x.get('action')!='spend' or x.get('source')!=h['account']
                    or x.get('side')!=s['viewer'] or event not in s['checkpoint'].get('events',{})):
                issues.append('付款凭证不符 '+event)
            total+=x.get('amount_T',0)
            payments.add(event)
        if total!=int(h['paid_T']):
            issues.append('已付金额不符 '+h['id'])
    for k,a in balances.items():
        a['free_T']=None if a['actual_T'] is None else a['actual_T']-a['held_T']
        if a['free_T'] is None or a['free_T']<0:
            issues.append('账户不足或未知 '+k)
    return balances,issues


def load_seed(folder):
    folder=Path(folder).resolve()
    def item(path):
        target=(folder/path).resolve()
        check(folder in target.parents,'清单路径越界')
        return target
    h=read(item('HEAD.json'))
    s={k:h[k] for k in ('scope','seq','viewer','snapshot','ruleset','simulation_only')}
    check(s['viewer'] in SIDES,'未知阵营')
    s.update(records={},notes={},actions={},batches=[],decisions={},faults=[],bindings={},
             focus=h.get('focus'),checkpoint={},visible=[],holdings=[],cards=[],prior=[])
    for ref in h['records']:
        r=read(item(ref['file']))
        check(ref['id']==r['id'] and ref['rev']==r['rev'] and r['id'] not in s['records'],'清单与记录不符')
        s['records'][r['id']]=r
        doc=r['data'].get('decision_doc')
        if doc:
            s['notes'][r['id']]=item(doc).read_text(encoding='utf-8-sig')
    if h.get('history'):
        s['prior']=[json.loads(line) for line in item(h['history']).read_text(encoding='utf-8-sig').splitlines() if line]
        check(all(x['seq']<=s['seq'] for x in s['prior']),'不能导入未来事件')
    if h.get('checkpoint_excerpt'):
        check(s['simulation_only'],'检查点摘录只可用于试算')
        s['checkpoint']=read(item(h['checkpoint_excerpt']))
    for key,path in h.get('state_files',{}).items():
        if key in ('visible','holdings'):
            s[key]=table(item(path))
        elif key=='paid_action':
            x=read(item(path))
            s['actions'][x['event']]=x
    s['cards']=table(item(s['records'][s['ruleset']]['data']['index']))
    validate(s)
    return s


def fresh(game,side):
    check(re.fullmatch(r'[\w.-]+',game) and side in SIDES,'请指定游戏 ID 和阵营')
    s=dict(scope=game+'/main',seq=1,viewer=side,snapshot=None,ruleset='RULESET',simulation_only=False,
           records={},notes={},actions={},batches=[],decisions={},faults=[],bindings={},focus=None,
           checkpoint={},visible=[],holdings=[],cards=[],prior=[])
    for k,level,kind,title,d in [
        ('RULESET','M5','rules','OCS 4.3',dict(series='OCS 4.3',editions=['OCS-v4.3-rules.pdf'],
        game_specific=[],scenario_overrides=[],enabled_options=[],rulings=[],coverage='partial',
        missing=['未核专规、剧本、选规与表注'],index='rules.csv')),
        ('CAM','M4','campaign','待配置战役',dict(side=side,module='GBII+CB 6.22.0',
        layout='待核',victory='待核',turn_limit=0,side_permissions={side:'plan_only'},rule_set='RULESET'))]:
        s['records'][k]=dict(id=k,level=level,kind=kind,scope=s['scope'],rev=1,visibility=side,
                             since=1,until=None,source='initial',title=title,links=[],data=d)
    validate(s)
    return s


def edit(s,patch):
    """Apply one multi-record revision, with explicit optimistic preconditions."""
    check(set(patch)<=set('expected_seq reason source changes player_decision focus holdings cards decision bindings library support'.split()),
          '未知补丁字段')
    check(patch.get('source') and patch.get('reason'),'缺少变更来源或理由')
    touched=set()
    for change in patch.get('changes',[]):
        k=change['id']
        check(k not in touched and set(change)<=set('id expect_rev record data title links retire note'.split()),
              '重复修改或未知字段 '+k)
        touched.add(k)
        old=s['records'].get(k)
        check((old['rev'] if old else 0)==change['expect_rev'],'版本已变化 '+k)
        if old:
            check('record' not in change and (old['until'] is None or old['until']>s['seq']-1),'旧记录已归档或不允许整条替换')
        r=copy.deepcopy(old or change['record'])
        check(r['id']==k,'ID 不符')
        if r['kind'] in ('rules','directive','campaign'):
            check(patch.get('player_decision'),'规则、战役和指令修订需要决定出处')
        if change.get('retire'):
            check(old and not (r['kind']=='execution' and s['checkpoint'].get('pending')),
                  '不可通过归档跳过未结行动')
            r['until']=s['seq']
        else:
            r['since']=s['seq']
            r['data'].update(change.get('data',{}))
            for field in ('title','links'):
                if field in change:
                    r[field]=change[field]
        r.update(rev=change['expect_rev']+1,source=patch['source'],scope=s['scope'])
        if 'note' in change:
            s['notes'][k]=change['note']
        elif old:
            s['notes'].pop(k,None)
        s['records'][k]=r
    for field in ('holdings','focus','cards','library','support'):
        if field in patch:
            if field in ('cards','library'):
                check(patch.get('player_decision') and s['ruleset'] in touched,'规则卡更改需同步升版规则组合')
            s[field]=patch[field]
    if 'bindings' in patch:
        for k,v in patch['bindings'].items():
            if v is None:
                s['bindings'].pop(k,None)
            else:
                check(v==s['snapshot'],'绑定快照与当前盘面不符')
                s['bindings'][k]=v
    if 'decision' in patch:
        d=patch['decision']
        pending=s['checkpoint'].get('pending')
        check(pending and d['actor']==pending['actor'] and d['pending']==pending,'待决已变化')
        check(patch.get('player_decision') and d['answer'],'未提供授权决定')
        s['decisions']=dict(d,source=patch['player_decision'])
    return sorted(touched)


def version(db,seq=None):
    sql='select data from revisions '
    row=db.execute(sql+('order by seq desc limit 1' if seq is None else 'where seq=?'),
                   () if seq is None else (seq,)).fetchone()
    check(row,'该时点没有已保存快照，拒绝用当前盘面代替')
    return json.loads(zlib.decompress(row[0]).decode('utf8'))


def connect(path,write=False):
    return sqlite3.connect(Path(path).resolve().as_uri()+'?mode='+('rw' if write else 'ro'),uri=True)


def get(path,seq=None):
    with closing(connect(path)) as db:
        return version(db,seq)


def save(db,s,log):
    validate(s)
    db.execute('insert into revisions values(?,?,?)',
               (s['seq'],zlib.compress(json.dumps(s,ensure_ascii=False).encode('utf8')),
                json.dumps(dict(log,seq=s['seq']),ensure_ascii=False)))


def create(path,s):
    validate(s)
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    path.touch(exist_ok=False)
    with closing(connect(path,True)) as db, db:
        db.execute('create table revisions(seq integer primary key, data blob, log text)')
        save(db,s,dict(type='init',scope=s['scope'],origin=s.get('origin')))


def update(path,expected,mutate):
    with closing(connect(path,True)) as db, db:
        db.execute('begin immediate')
        s=version(db)
        check(s['seq']==expected,'HEAD 已变化，重新检索后再提交')
        s['seq']+=1
        log=mutate(s)
        if log is None:
            return version(db)
        save(db,s,log)
        return s


def change(path,patch):
    def mutate(s):
        touched=edit(s,patch)
        return dict(type='change',refs=touched,source=patch['source'],reason=patch['reason'],
                    decision=patch.get('player_decision'))
    return update(path,patch['expected_seq'],mutate)


def history(path,seq=None):
    with closing(connect(path)) as db:
        s=version(db,seq)
        return s['prior']+[json.loads(x[0]) for x in db.execute(
            'select log from revisions where seq<=? order by seq',(s['seq'],))]


def fork(path,out,name,seq=None):
    s=get(path,seq)
    check(re.fullmatch(r'[\w.-]+',name) and name!='main' and s['scope'].split('/')[-1]!=name,'试算分支名不合法')
    s['origin']=dict(scope=s['scope'],seq=s['seq'])
    s['scope']=s['scope'].split('/')[0]+'/'+name
    s['simulation_only']=True
    for r in s['records'].values():
        r['scope']=s['scope']
    create(out,s)
    return s
