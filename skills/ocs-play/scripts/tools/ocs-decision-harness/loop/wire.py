"""把调度器接到记忆库和方向台。Python 3.6+。

方向台是 L4、方向和 L3 的来源，记忆库是盘面、待决和各层记录的来源，调度器只管流程。
同步方向固定为 方向台 → 记忆库 → 调度器。本模块不改存档，不代任何一方作决定。
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import scheduler
from ledger import canon, digest, need

HERE = Path(__file__).resolve().parent
MEMORY = HERE.parent / 'memory'
BOARD = HERE.parent / 'directions'
NODE = Path.home() / '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node.exe'
REUSE = '已有有效 L3'


def read(path):
    return json.loads(Path(path).read_text('utf-8-sig'))


def write(path, data):
    with open(str(path), 'x', encoding='utf8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def mem():
    """记忆库模块按其自身约定用裸名导入。放在搜索路径末尾，避免与本目录的 cli 重名。"""
    if str(MEMORY) not in sys.path:
        sys.path.append(str(MEMORY))
    import batch
    import context
    import rules
    import store
    return store, context, rules, batch


# 方向台 ---------------------------------------------------------------
def node():
    for c in (os.environ.get('OCS_NODE'), shutil.which('node'), str(NODE)):
        if c and Path(c).is_file():
            return c
    raise ValueError('找不到 node。请设置环境变量 OCS_NODE')


def l3(*args):
    p = subprocess.run([node(), str(BOARD / 'l3.cjs')] + [str(a) for a in args],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return p.returncode, p.stdout.decode('utf8', 'replace'), p.stderr.decode('utf8', 'replace').strip()


def board(plan):
    """方向台方案的现状：缺项、各方向 L3 是否有效、依据指纹。"""
    code, out, err = l3('status', plan)
    need(code == 0, '方向台方案无法读取：' + err)
    st = json.loads(out)
    doc = read(plan)
    st['blocking'] = [p for p in st['problems'] if not p.startswith(REUSE)]
    st['goals'] = [g for g in doc['goals'] if g.get('active')]
    st['links'] = {d['id']: sorted(d.get('goals', [])) for d in doc['directions']}
    st['sha'] = doc.get('sha')
    st['side'] = doc.get('side')
    st['file'] = hashlib.sha256(Path(plan).read_bytes()).hexdigest()[:16]
    return st, doc


def patch(doc, s):
    """把方向台的 L4、方向和 L3 转成记忆库的一份补丁。内容没变的记录不出新版本。"""
    need(doc.get('side') == s['viewer'], '方向台方案的阵营与记忆库视角不符')
    rec = s['records']
    cam = next(k for k, r in rec.items() if r['kind'] == 'campaign' and r['until'] is None)
    source = 'directions:' + str(doc.get('sha') or 'manual')[:12]
    changes = []

    def put(key, kind, title, links, data, note=None, keep=()):
        old = rec.get(key)
        extra = {} if note is None else dict(note=note)
        if not old:
            changes.append(dict(id=key, expect_rev=0, record=dict(
                id=key, rev=1, level='M3', kind=kind, scope=s['scope'], visibility=s['viewer'], since=s['seq'],
                until=None, source=source, title=title, links=links, data=data), **extra))
            return
        need(old['kind'] == kind and old['until'] is None, '记忆库里已有同名的其他记录 ' + key)
        data = {k: v for k, v in data.items() if k not in keep}
        if old['title'] != title or old['links'] != links or any(old['data'].get(k) != v for k, v in data.items()) \
                or note is not None and s['notes'].get(key) != note:
            changes.append(dict(id=key, expect_rev=old['rev'], title=title, links=links, data=data, **extra))

    for g in doc['goals']:
        due = ['期限 ' + g['due']] if g.get('due') else []
        put(g['id'], 'grand', g['name'], [cam], dict(
            status='active' if g.get('active') else 'inactive', priority=int(g.get('priority') or 0),
            success=g.get('success') or '未写达成条件', review_when=due), keep=('review_when',))
    on_board = set()
    for d in doc['directions']:
        st = d.get('strategy')
        sid = 'S-' + d['id']
        on_board.update((d['id'], sid))
        axes = ['{},{} → {},{}'.format(*(list(a[0]) + list(a[-1]))) for a in d.get('axes', []) if len(a) > 1]
        put(d['id'], 'direction', d['name'], sorted(d.get('goals', [])), dict(
            status='live' if st else 'draft', axes=axes, grand_ids=sorted(d.get('goals', [])),
            strategy_id=sid if st else None, predecessors=[]), keep=('predecessors',))
        if st:
            lines = ['## ' + d['name'], '', '来源：' + ('模型划定' if st.get('by') == 'model' else '玩家改写')]
            for name, key in (('角色', 'role'), ('兵力配比', 'effort'), ('支点', 'pivot'), ('侧翼', 'flanks'),
                              ('补给', 'supply'), ('未采用的方案', 'alternatives'), ('依据指纹', 'basis')):
                if st.get(key) not in (None, ''):
                    lines.append('- {}：{}'.format(name, st[key]))
            put(sid, 'strategy', d['l3'], [d['id']], dict(
                status='active', direction=d['id'], intent='；'.join(st.get('objectives') or []) or d['l3'],
                limits=list(st.get('limits') or []), reason=st.get('reason') or '玩家改写，未写理由',
                review_when=list(st.get('review_when') or [])), note='\n'.join(lines))
        elif sid in rec and rec[sid]['until'] is None and rec[sid]['data']['status'] == 'active':
            changes.append(dict(id=sid, expect_rev=rec[sid]['rev'], data=dict(status='superseded')))
    gone = sorted(k for k, r in rec.items() if r['until'] is None and k not in on_board and
                  (r['kind'] == 'direction' and r['data']['status'] == 'live' or
                   r['kind'] == 'strategy' and r['data']['status'] == 'active'))
    return dict(expected_seq=s['seq'], source=source, reason='方向台同步 L4、方向与 L3', changes=changes), gone


def push(links):
    """方向台 → 记忆库。返回改动的记录和方向台上已不存在、需玩家处理的旧记录。"""
    if not (links.get('memory') and links.get('plan')):
        return dict(changed=[], not_on_board=[])
    store = mem()[0]
    p, gone = patch(read(links['plan']), store.get(links['memory']))
    if p['changes']:
        store.change(links['memory'], p)
    return dict(changed=[c['id'] for c in p['changes']], not_on_board=gone)


# 调度器所需的事实 ---------------------------------------------------------
def facts(sch):
    """从方向台和记忆库取调度器要用的现状，格式与报回结果相同。"""
    s = sch.s
    links = s['links']
    out = dict(facts={}, plans={}, invalidate=[], warnings=[])
    snapshot = None
    if links.get('memory'):
        store, context = mem()[:2]
        m = store.get(links['memory'])
        cp = m['checkpoint']
        snapshot = m['snapshot']
        moved = s['facts'].get('memory.seq') != m['seq']
        if snapshot and moved:
            out['snapshot'] = snapshot
        if moved and (cp.get('pending') or not (s['pending'] or {}).get('choice') == 'ruling'):
            out['pending'] = cp.get('pending')
        if cp.get('first') in s['sides'] and s['clock']['first'] is None and s['clock']['sop'] >= 2:
            out['first'] = cp['first']
        out['facts']['memory.seq'] = m['seq']
        out['problems'] = [] if links.get('trial') else context.issues(m)
        if cp.get('phase') is not None and cp['phase'] != s['clock']['sop']:
            out['problems'].append('记忆库阶段 {} 与调度器时点 {} 不符'.format(cp['phase'], s['clock']['sop']))
        if not moved and snapshot != s['snapshot']:
            out['problems'].append('记忆库盘面落后于调度器。记忆库只能同步 turn.py 的已发布批次')
    if links.get('plan'):
        st = board(links['plan'])[0]
        out['directions'] = [d['id'] for d in st['directions']]
        out['facts'].update({'board.goals': digest(st['goals']), 'board.org': digest(st['links']),
                             'board.blocking': st['blocking']})
        out['warnings'] += st['warnings']
        if snapshot and st['sha'] and st['sha'] != snapshot:
            out['warnings'].append('方向台方案取自另一份存档，敌我兵力可能已过时')

        def player(key, ok, fact):
            cur = s['plans'].get(key, dict(status='missing', version=0))
            if ok and (cur['status'] != 'valid' or s['facts'].get(fact) != out['facts'][fact]):
                out['plans'][key] = dict(status='valid', version=cur['version'] + 1)
            elif not ok and cur['status'] == 'valid':
                out['invalidate'].append(key)
        if s['authors'].get('L4') == 'player':
            player('L4', bool(st['goals']), 'board.goals')
        if s['authors'].get('ORG') == 'player':
            player('ORG', bool(st['directions']) and not st['blocking'], 'board.org')
        for d in st['directions']:
            key = 'L3:' + d['id']
            cur = s['plans'].get(key, dict(status='missing', version=0))
            out['facts']['basis:' + d['id']] = d.get('basis')
            body = dict(watch=['basis:' + d['id']])
            ok = bool(d['l3']) and not d['stale']
            if ok and cur['status'] != 'valid':
                body.update(status='valid', version=cur['version'] + 1)
            elif not ok and cur['status'] == 'valid':
                out['invalidate'].append(key)
            out['plans'][key] = body
    return out


def effective(sch, r):
    """这份现状与调度器已知的有没有差别。没有差别就不写日志。"""
    s = sch.s
    return bool(r.get('invalidate') or any('status' in p or p.get('watch') != s['plans'].get(k, {}).get('watch')
                                           for k, p in r['plans'].items())
                or any(s['facts'].get(k) != v for k, v in r['facts'].items())
                or any(k in r and r[k] != cur for k, cur in (('snapshot', s['snapshot']), ('pending', s['pending']),
                                                             ('directions', s['directions'])))
                or 'first' in r)


def clean(r):
    return {k: v for k, v in r.items() if k not in ('problems', 'warnings')}


# 建立 ----------------------------------------------------------------
def link(db, base=None, memory=None, plan=None, turn=None, work=None, trial=False, native=True):
    need(memory or plan, '至少接一个：记忆库或方向台方案')
    cfg = dict(base or {})
    links = dict(cfg.get('links', {}))
    db = Path(db).resolve()
    links.update(work=str(Path(work).resolve() if work else db.with_suffix('.work')), trial=bool(trial),
                 native=bool(native))
    if plan:
        st = board(plan)[0]
        links['plan'] = str(Path(plan).resolve())
        cfg['l3_round'] = True
        cfg.setdefault('side', st['side'])
        cfg.setdefault('directions', [d['id'] for d in st['directions']])
    if memory:
        store = mem()[0]
        m = store.get(memory)
        links['memory'] = str(Path(memory).resolve())
        cp = m['checkpoint']
        cam = next(r['data'] for r in m['records'].values() if r['kind'] == 'campaign' and r['until'] is None)
        game, branch = m['scope'].split('/')
        need(cfg.get('side', m['viewer']) == m['viewer'], '记忆库视角与方向台或配置的阵营不符')
        cfg.update(game=game, branch=branch, side=m['viewer'], sides=list(store.SIDES), module=cam.get('module'))
        cfg.setdefault('permission', 'execute' if cam['side_permissions'].get(m['viewer']) == 'execute'
                       and not trial else 'plan_only')
        clock = dict(cfg.get('clock', {}))
        clock.setdefault('sop', cp.get('phase') or 0)
        clock.setdefault('first', cp.get('first') if cp.get('first') in store.SIDES else None)
        cfg.update(clock=clock, snapshot=m['snapshot'], pending=cp.get('pending'))
    if turn is not None:
        cfg.setdefault('clock', {})['turn'] = turn
    cfg['links'] = links
    sch = scheduler.Scheduler(db)
    sch.init(cfg)
    out = sch.status()
    out['memory'] = push(links)
    return out


# 逐步推进 --------------------------------------------------------------
def focus(sch, ins, m):
    """调度器的焦点换成记忆库的记录号。"""
    key, rec = ins.get('focus'), m['records']
    if ins['level'] == 'L3':
        return key.split(':', 1)[1]
    if ins['level'] == 'L2':
        turn = int(key.split(':')[1])
        return next((k for k, r in rec.items() if r['kind'] == 'turn' and r['until'] is None
                     and r['data']['turn'] == turn), None)
    item = sch.s['items'].get(key, {})
    return item.get('memory') or (key if key in rec else None)


def order(sch, ins):
    """给一次模型调用备料：方向台的 L3 请求和记忆库组装的输入。已备过的不重做。"""
    links = sch.s['links']
    folder = Path(links['work']) / ins['id']
    folder.mkdir(parents=True, exist_ok=True)
    out = dict(folder=str(folder), files={})
    if ins['level'] == 'L3' and links.get('plan'):
        req = folder / 'request.json'
        if not req.exists():
            code, _, err = l3('request', links['plan'], req)
            need(code == 0, '方向台不能导出 L3 请求：' + err)
        out['files'].update(request=str(req), reply=str(folder / 'reply.json'))
        out['note'] = '一份请求覆盖全部方向。按 directions/L3.md 填写 reply.json 后用 l3 命令提交'
    if links.get('memory'):
        store, context, rules = mem()[:3]
        target = folder / 'context.json'
        if not target.exists():
            m = store.get(links['memory'])
            item = sch.s['items'].get(ins.get('focus'), {})
            tries = [(ins['profile'], focus(sch, ins, m))]
            if ins['level'] == 'L3':
                tries.append(('grand_strategy', None))  # 尚无 L3 的草案方向，记忆库按方向取不出输入
            for profile, target_id in tries:
                try:
                    packet = context.assemble(m, rules.load(), profile, target_id, item.get('topics', ()),
                                              item.get('tags', ()), assets=item.get('assets', ()))
                    write(target, packet)
                    out.pop('context_error', None)
                    break
                except (ValueError, KeyError, TypeError, OSError) as e:
                    out['context_error'] = str(e)
        if target.exists():
            out['files']['context'] = str(target)
            out['context_profile'] = read(target)['profile']
    return out


def step(sch, limit=50):
    """取下一条需要外部动手的指令。起点校验和方向台、记忆库的状态同步由本函数直接完成。"""
    links = sch.s['links']
    for _ in range(limit):
        cur = sch.s['open']
        live = None
        if not cur or cur['kind'] in ('VALIDATE', 'SURVEY', 'CLOSE') or \
                cur['kind'] == 'WAIT' and cur['choice'] in ('plan', 'unresolved'):
            live = facts(sch)
            if effective(sch, live) and not (cur and cur['kind'] == 'VALIDATE'):
                sch.note(clean(live), 'sync')
        ins = sch.next()
        if ins['kind'] == 'VALIDATE':
            live = live or facts(sch)
            bad = live.get('problems', [])
            sch.report(dict(clean(live), id=ins['id'], status='failed' if bad else 'ok', reason='；'.join(bad)))
            continue
        out = dict(instruction=ins)
        if live and live.get('warnings'):
            out['warnings'] = live['warnings']
        if ins['kind'] == 'MODEL':
            out['order'] = order(sch, ins)
        if ins['kind'] == 'WAIT' and ins['choice'] == 'plan' and links.get('plan'):
            out['board'] = dict(plan=links['plan'], blocking=sch.s['facts'].get('board.blocking', []),
                                note='在方向台补齐后导出新方案，用 board 命令接入')
        return out
    raise ValueError('同步未能收敛')


def submit_l3(sch, reply):
    """把模型的 L3 答复交方向台校验。通过则写回方向台新方案和记忆库，再报给调度器。"""
    ins = sch.s['open']
    need(ins and ins['kind'] == 'MODEL' and ins['level'] == 'L3', '当前指令不是划定 L3')
    links = sch.s['links']
    need(links.get('plan'), '没有接方向台方案')
    folder = Path(links['work']) / ins['id']
    folder.mkdir(parents=True, exist_ok=True)
    doc = read(reply)
    cand = {k: [v.get('role'), v.get('effort'), v.get('l3')] for k, v in (doc.get('directions') or {}).items()}
    cand['deferred'] = sorted(str(x.get('goal')) for x in doc.get('deferred') or [])
    target = next(folder / 'plan-l3-{}.json'.format(n) for n in range(1, 99)
                  if not (folder / 'plan-l3-{}.json'.format(n)).exists())
    code, out, err = l3('submit', links['plan'], reply, target)
    if code != 0:
        sch.report(dict(id=ins['id'], candidate=cand, check=dict(ok=False, defects=[err])), host=True)
        return dict(accepted=False, defect=err, next=step(sch))
    old = links['plan']
    links['plan'] = str(target)
    try:
        pushed = push(links)
    except Exception:
        links['plan'] = old
        raise
    live = clean(facts(sch))
    live['plans'].get(ins['focus'], {}).pop('status', None)
    live['plans'].get(ins['focus'], {}).pop('version', None)
    if ins['focus'] in live['invalidate']:
        live['invalidate'].remove(ins['focus'])
    sch.report(dict(live, id=ins['id'], candidate=cand, check=dict(ok=True), proposal=dict(plan=str(target))), host=True)
    return dict(accepted=True, plan=str(target), gaps=out.strip().splitlines()[:-1], memory=pushed, next=step(sch))


def use_board(sch, plan):
    """玩家在方向台改过方案后接入新文件。"""
    code, _, err = l3('status', plan)
    need(code == 0, '方向台方案无法读取：' + err)
    cur = sch.s['open']
    need(not cur or cur['kind'] not in ('MODEL', 'EXECUTE', 'RECOVER', 'ADVANCE', 'TOOL', 'SETTLE'),
         '当前指令正在办理，先报回结果')
    old = sch.s['links'].get('plan')
    sch.s['links']['plan'] = str(Path(plan).resolve())
    try:
        pushed = push(sch.s['links'])
    except Exception:
        sch.s['links']['plan'] = old
        raise
    sch.note(clean(facts(sch)), 'board')
    return dict(memory=pushed, next=step(sch))


def executed(sch, batch_dir):
    """执行器是 vassal/turn.py 时：把已发布批次同步进记忆库，再把回执报给调度器。"""
    import cli
    ins = sch.s['open']
    need(ins and ins['kind'] in ('EXECUTE', 'RECOVER', 'ADVANCE'), '当前指令不需要执行回执')
    r = cli.receipt(batch_dir)
    base = ins['frozen']['instruction'] if ins['kind'] == 'RECOVER' else ins
    want = base['to']['sop'] if base['kind'] == 'ADVANCE' else base['clock']['sop']
    if r['status'] == 'confirmed' and sch.s['links'].get('native', True) and r['native_sop'] != want:
        r.update(status='unclear', why='模组回合轨在 {}，调度器预期 {}'.format(r['native_sop'], want))
    links = sch.s['links']
    synced = None
    if r['status'] == 'confirmed' and links.get('memory'):
        store, _, _, batch = mem()
        m = store.get(links['memory'])
        after = batch.sync(links['memory'], batch_dir, m['seq'])
        synced = after['seq']
        cp = after['checkpoint']
        if cp.get('first') in sch.s['sides'] and sch.s['clock']['first'] is None:
            r['first'] = cp['first']
        r.setdefault('facts', {})['memory.seq'] = synced
    r['id'] = ins['id']
    sch.report(r)
    return dict(receipt=r['status'], why=r.get('why'), memory_seq=synced, next=step(sch))
