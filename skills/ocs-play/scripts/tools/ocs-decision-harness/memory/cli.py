"""OCS memory manager and local rules CLI. Python 3.6+."""
import argparse
import csv
import json
import sqlite3
import subprocess
import sys
from pathlib import Path
import batch
import context
import rules
import store
from rules import check, read


def args():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--index',type=Path,default=rules.INDEX,help='本地规则索引')
    parser.add_argument('--out',type=Path,help='另存 JSON，不覆盖')
    sub=parser.add_subparsers(dest='cmd')
    def command(name,history=False):
        p=sub.add_parser(name)
        p.add_argument('db',type=Path)
        if history:
            p.add_argument('--at',type=int,help='只读指定版本')
        return p
    p=sub.add_parser('build')
    p.add_argument('--root',type=Path,default=rules.SHARE)
    p=sub.add_parser('search')
    p.add_argument('query')
    p.add_argument('--source')
    p.add_argument('--limit',type=int,default=8)
    p.add_argument('--length',type=int,default=420)
    p.add_argument('--semantic',choices=('auto','only','hybrid','off'),default='auto')
    p=command('recall',True)
    p.add_argument('query')
    p.add_argument('--limit',type=int,default=5)
    p.add_argument('--kind')
    p.add_argument('--level')
    p=command('init')
    g=p.add_mutually_exclusive_group(required=True)
    g.add_argument('--demo',action='store_true')
    g.add_argument('--seed',type=Path)
    g.add_argument('--game')
    p.add_argument('--side',choices=store.SIDES,default='Axis')
    p.add_argument('--vsav',type=Path)
    p.add_argument('--module',type=Path)
    p.add_argument('--first',choices=store.SIDES)
    command('head',True)
    command('history',True)
    p=command('list',True)
    p.add_argument('--level')
    p.add_argument('--kind')
    p.add_argument('--match',default='')
    p=command('get',True)
    p.add_argument('id')
    p=command('fork',True)
    p.add_argument('dest',type=Path)
    p.add_argument('name')
    p=command('patch')
    p.add_argument('file',type=Path)
    p=command('sync')
    p.add_argument('batch',type=Path)
    p.add_argument('--expected',type=int,required=True)
    p.add_argument('--source',type=Path)
    p.add_argument('--module',type=Path)
    p=command('handoff')
    p.add_argument('viewer',choices=store.SIDES)
    p=command('check')
    p.add_argument('packet',type=Path)
    p=command('export',True)
    p.add_argument('dest',type=Path)
    for name in ('context','rules'):
        p=command(name,True)
        p.add_argument('--topic',action='append',default=[])
        p.add_argument('--tag',action='append',default=[])
        p.add_argument('--depth',type=int,choices=(0,1,2),default=0)
        if name=='context':
            p.add_argument('profile',choices=tuple(context.PROFILES))
            p.add_argument('--focus')
            p.add_argument('--budget',type=int)
            p.add_argument('--asset',action='append',default=[])
    a=parser.parse_args()
    if not a.cmd:
        parser.error('请选择命令')
    return a


def write(path,x):
    with path.open('x',encoding='utf8') as f:
        json.dump(x,f,indent=2,ensure_ascii=False)


def export(db,s,folder):
    folder.mkdir(parents=True,exist_ok=False)
    write(folder/'HEAD.json',s)
    with (folder/'history.jsonl').open('x',encoding='utf8') as f:
        for x in store.history(db,s['seq']):
            f.write(json.dumps(x,ensure_ascii=False)+'\n')
    with (folder/'index.csv').open('x',encoding='utf-8-sig',newline='') as f:
        cols='id rev level kind scope visibility since until title'.split()
        w=csv.writer(f)
        w.writerow(cols+['links'])
        for r in store.active(s).values():
            w.writerow([r[k] for k in cols]+['|'.join(r['links'])])
    return dict(private_export=str(folder),seq=s['seq'])


def head(s):
    return dict(scope=s['scope'],viewer=s['viewer'],seq=s['seq'],snapshot=s['snapshot'],
                records=len(store.active(s)),assets=len(s['visible']),simulation_only=s['simulation_only'],
                time=context.clock(s['checkpoint']),pending=s['checkpoint'].get('pending'))


def run(a):
    if a.cmd=='build':
        return rules.build(a.index,rules.builtin_sources(a.root))
    if a.cmd in ('search','context','rules','check','init'):
        docs=rules.load(a.index)
    if a.cmd=='search':
        hits=rules.search(docs,a.query,a.source,a.limit,a.length,a.semantic)
        return dict(matches=hits,stale=rules.stale(docs),
                    coverage={k:{'file':d['file'],'empty_pages':d['empty_pages']} for k,d in docs.items()
                              if not a.source or k==a.source})
    if a.cmd=='init':
        s=store.fresh(a.game,a.side) if a.game else store.load_seed(a.seed or rules.DESIGN/'example')
        if a.vsav or a.module or a.first:
            check(a.vsav and a.module,'绑定起点须同时提供 --vsav 和 --module')
            batch.start(s,a.vsav,a.module,a.first)
        s['library']={k:d['sha256'] for k,d in docs.items()}
        store.create(a.db,s)
        return head(s)
    if a.cmd=='sync':
        return head(batch.sync(a.db,a.batch,a.expected,a.source,a.module))
    if a.cmd=='patch':
        patch=read(a.file)
        if str(patch.get('player_decision','')).startswith('demo:'):
            check(store.get(a.db)['simulation_only'],'演示裁定不能写入正式记录')
        if patch.pop('refresh_library',False):
            patch['library']={k:d['sha256'] for k,d in rules.load(a.index).items()}
        if 'cards_file' in patch:
            patch['cards']=rules.table(a.file.parent/patch.pop('cards_file'))
        if 'holdings_file' in patch:
            patch['holdings']=rules.table(a.file.parent/patch.pop('holdings_file'))
        if 'support_file' in patch:
            patch['support']=rules.table(a.file.parent/patch.pop('support_file'))
        return head(store.change(a.db,patch))
    if a.cmd=='fork':
        return head(store.fork(a.db,a.dest,a.name,a.at))
    if a.cmd=='history':
        return store.history(a.db,a.at)
    s=store.get(a.db,getattr(a,'at',None))
    if a.cmd=='head':
        return head(s)
    if a.cmd=='recall':
        return dict(space=rules.ocs_vectors.SPACE,viewer=s['viewer'],seq=s['seq'],
                    matches=store.recall(s,a.query,a.limit,a.kind,a.level))
    if a.cmd=='export':
        return export(a.db,s,a.dest)
    if a.cmd=='get':
        return dict(record=store.active(s)[a.id],note=s['notes'].get(a.id))
    if a.cmd=='list':
        return [dict(id=k,title=r['title'],kind=r['kind'],level=r['level'],rev=r['rev'])
                for k,r in store.active(s).items() if (not a.kind or r['kind']==a.kind)
                and (not a.level or r['level']==a.level)
                and a.match.lower() in json.dumps([r,s['notes'].get(k)],ensure_ascii=False).lower()]
    if a.cmd=='handoff':
        return context.handoff(s,a.viewer)
    if a.cmd=='check':
        return context.recheck(s,read(a.packet),docs)
    if a.cmd=='rules':
        check(a.topic,'请指定 --topic')
        check(s.get('library')=={k:d['sha256'] for k,d in docs.items()},'请使用当时绑定的 --index')
        res=rules.resolve(docs,a.topic,s['records'][s['ruleset']]['data'],s['cards'],
                          s['checkpoint'].get('phase'),a.tag,a.depth)
        res['gaps']+=['需重建索引 '+x for x in rules.stale(docs)]
        return res
    return context.assemble(s,docs,a.profile,a.focus,a.topic,a.tag,a.budget,depth=a.depth,assets=a.asset)


if __name__=='__main__':
    a=args()
    try:
        if a.out:
            check(not a.out.exists(),'输出文件已存在')
        result=run(a)
        if a.out:
            write(a.out,result)
        else:
            sys.stdout.buffer.write((json.dumps(result,ensure_ascii=False,indent=2)+'\n').encode('utf8'))
    except (ValueError,KeyError,IndexError,TypeError,OSError,sqlite3.Error,subprocess.SubprocessError) as e:
        sys.stderr.buffer.write((json.dumps({'error':str(e)},ensure_ascii=False)+'\n').encode('utf8'))
        sys.exit(2)
