"""OCS 主循环调度器。Python 3.6+。

调度器只回答三件事：现在轮到谁做什么、已有计划是否还能兑现、要改计划时谁有权决定。
它不调用模型、不读写存档、不掷骰。每次给出一条指令，等外部把结果报回来再给下一条。
时序用调度器自己的 OCS 时钟，不依赖某个模组的回合轨。
"""
import csv
import json
import sqlite3
import subprocess
from pathlib import Path

from ledger import Ledger, canon, digest, need
import reuse

HERE = Path(__file__).resolve().parent
STANDARD = HERE.parent / 'memory-design' / 'sop.csv'
RANK = ['L4', 'ORG', 'L3', 'L2', 'L1', 'L0']
PROFILE = dict(L4='grand_strategy', ORG='organization', L3='direction', L2='turn_plan', L1='tactical',
               L0='execute', choice='resume')
AUTHORS = dict(L4='player', ORG='player', L3='model', L2='model', L1='model', L0='model')
ESCALATION = ('event', 'evidence', 'threatens', 'gap', 'tried', 'waiting_cost', 'needs')
OPEN_ITEM = ('ready', 'active', 'blocked', 'awaiting_acceptance')
ALLOW = dict(
    VALIDATE={'status', 'reason', 'snapshot', 'pending', 'first', 'facts', 'directions', 'invalidate', 'events'},
    SURVEY={'status', 'items', 'pending', 'first', 'facts', 'directions', 'invalidate', 'events'},
    TOOL={'status', 'defects', 'facts', 'events', 'pending', 'invalidate'},
    CLOSE={'status', 'resolve', 'items', 'facts', 'events', 'invalidate', 'pending'})


def load_sop(path=None):
    """读时序表。列为 sop、segment、turn_owner、segment_actor，其余列原样保留。"""
    with open(str(path or STANDARD), encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f))
    need(rows and [int(r['sop']) for r in rows] == list(range(len(rows))), '时序表须从 0 连续编号')
    for r in rows:
        need(r['turn_owner'] in ('none', 'first', 'second') and
             r['segment_actor'] in ('per_rule', 'first', 'second'), '时序表的归属取值有误')
    return rows


def level_of(key):
    return key.split(':')[0]


class Scheduler:
    def __init__(self, path, tools=None):
        self.tools = dict(tools or {})
        self.path = str(path)
        self.db = sqlite3.connect(self.path)
        with self.db:
            self.db.execute('create table if not exists state(id integer primary key, seq integer, body text)')
            self.db.execute('create table if not exists journal(n integer primary key autoincrement,'
                            'seq integer, kind text, body text)')
        self.ledger = Ledger(self.path)
        row = self.db.execute('select seq,body from state where id=1').fetchone()
        self.seq, self.s = (row[0], json.loads(row[1])) if row else (0, None)

    # 建立与保存 -----------------------------------------------------------
    def init(self, cfg):
        need(self.s is None, '该文件已有对局，换一个文件名')
        need(cfg.get('game') and cfg.get('side') and len(cfg.get('sides', [])) == 2 and
             cfg['side'] in cfg['sides'], '需给出 game、side 和双方名称 sides')
        need(cfg.get('permission', 'plan_only') in ('execute', 'plan_only'), 'permission 取 execute 或 plan_only')
        sop = load_sop(cfg.get('sop'))
        clock = dict(turn=1, sop=0, first=None)
        clock.update(cfg.get('clock', {}))
        need(0 <= clock['sop'] < len(sop) and clock['first'] in (None,) + tuple(cfg['sides']), '起始时点有误')
        authors = dict(AUTHORS)
        authors.update(cfg.get('authors', {}))
        self.s = dict(
            game=cfg['game'], side=cfg['side'], sides=list(cfg['sides']), branch=cfg.get('branch', 'main'),
            module=cfg.get('module'), scenario=cfg.get('scenario'),
            semantic_cache=reuse.options(cfg),
            permission=cfg.get('permission', 'plan_only'), delegated=cfg.get('delegated', ['*']),
            defaults=cfg.get('defaults', {}), authors=authors, budget=cfg.get('budget', {}),
            stop=cfg.get('stop'), links=dict(cfg.get('links', {})),
            l3_round=bool(cfg.get('l3_round')), sop=sop, clock=clock, snapshot=cfg.get('snapshot'),
            tools=cfg.get('tools', {}), trust=cfg.get('trust', []), goals=cfg.get('goals', {}),
            validated=False, pending=cfg.get('pending'), answer=None, frozen=None, stopped=None,
            directions=list(cfg.get('directions', [])), plans={}, items={}, facts=dict(cfg.get('facts', {})),
            surveyed=[], yielded=[], closed=[], settled=[], asked=[], open=None)
        self.save('init', cfg)
        return self.status()

    def save(self, kind, body):
        self.seq += 1
        with self.db:
            self.db.execute('insert or replace into state values(1,?,?)', (self.seq, canon(self.s)))
            self.db.execute('insert into journal(seq,kind,body) values(?,?,?)', (self.seq, kind, canon(body)))

    def status(self):
        s = self.s
        need(s, '尚未建立对局')
        return dict(game=s['game'], side=s['side'], seq=self.seq, clock=s['clock'], node=self.row()['segment'],
                    snapshot=s['snapshot'], pending=s['pending'], frozen=bool(s['frozen']), stopped=s['stopped'],
                    plans={k: dict(status=p['status'], version=p['version']) for k, p in s['plans'].items()},
                    items={k: i['status'] for k, i in s['items'].items()},
                    open=s['open'] and dict(id=s['open']['id'], kind=s['open']['kind']))

    def journal(self, last=20):
        rows = self.db.execute('select seq,kind,body from journal order by n desc limit ?', (last,)).fetchall()
        return [dict(seq=r[0], kind=r[1], body=json.loads(r[2])) for r in reversed(rows)]

    # 时序 ---------------------------------------------------------------
    def row(self):
        return self.s['sop'][self.s['clock']['sop']]

    def actor(self):
        """本环节的行动方。未定先手或按规则双方参与的节点返回 None。"""
        role, first = self.row()['segment_actor'], self.s['clock']['first']
        if role == 'per_rule' or first is None:
            return None
        other = next(x for x in self.s['sides'] if x != first)
        return first if role == 'first' else other

    def node(self):
        return [self.s['clock']['turn'], self.s['clock']['sop']]

    def point(self):
        return 'T{}/{}'.format(*self.node())

    # 需要哪些计划 -----------------------------------------------------------
    def plan(self, key):
        return self.s['plans'].setdefault(key, dict(status='missing', version=0, evidence=[], watch=[]))

    def required(self):
        keys = ['L4', 'ORG'] + ['L3:' + d for d in self.s['directions']]
        if self.s['clock']['first'] is not None:
            keys.append('L2:{}'.format(self.s['clock']['turn']))
        return keys

    def parents(self, key):
        lvl = level_of(key)
        if lvl == 'ORG':
            return ['L4']
        if lvl == 'L3':
            return ['L4', 'ORG']
        if lvl == 'L2':
            return ['L3:' + d for d in self.s['directions']]
        if lvl == 'L1':
            return ['L2:{}'.format(self.s['clock']['turn'])]
        return []

    # 调用前检查 -----------------------------------------------------------
    def gate(self, level, target, item, lineage, point, obj, extra=None):
        s = self.s
        watch = obj.get('watch') or []
        conditions = dict(watch) if isinstance(watch, dict) else {k: k for k in watch}
        facts = {k: s['facts'][k] for k in conditions if k in s['facts']}
        facts.update(extra or {})
        ident = dict(game=s['game'], side=s['side'], branch=s['branch'], lineage=lineage, item=item, point=point)
        evidence = list(obj.get('evidence', []))
        affects = sorted(set(conditions.values()) | set(extra or {})) + (['acceptance'] if evidence else [])
        budget = s['budget'].get(level, s['budget'].get('default'))
        t = self.ledger.ask(ident, facts, evidence, obj.get('candidate'), affects or ['first'], budget)
        q = dict(ident=ident, facts=facts, evidence=evidence, affects=affects or ['first'], level=level,
                 target=target, budget=budget, watch=sorted(facts))
        return t, q

    def model(self, level, target, t, q, why):
        return dict(kind='MODEL', level=level, profile=PROFILE.get(level, 'execute'), focus=target,
                    question=q, grounds=t['grounds'], changed=t['changed'], new_evidence=t['evidence'],
                    remaining=t['remaining'], reason=why)

    def hold(self, q, t, parents):
        """没有新依据：挂起并写明唤醒条件。已挂起的问题不重复登记。"""
        if t['status'] == 'waiting':
            return
        wake = dict(facts=q['watch'], events=['plan:' + k + '@*' for k in parents] + ['answer:' + q['target']])
        self.ledger.wait(q['ident'], wake, t['reason'], facts=q['facts'], level=q['level'],
                         budget=q['budget'], watch=q['watch'])

    # 下一条指令 -----------------------------------------------------------
    def next(self):
        s = self.s
        need(s, '尚未建立对局')
        if s['open']:
            return s['open']
        for _ in range(1000):
            ins = self.decide()
            if ins:
                break
        need(ins, '调度未能收敛，请检查事项和计划状态')
        ins['id'] = '{}-{}'.format(self.seq + 1, ins['kind'])
        ins['clock'] = dict(s['clock'])
        ins['snapshot'] = s['snapshot']
        reuse.offer(self, ins)
        s['open'] = ins
        self.save('instruction', ins)
        return ins

    def decide(self):
        """返回一条指令；返回 None 表示内部状态已更新，需要再判一次。"""
        s = self.s
        if s['stopped']:
            return dict(kind='STOP', reason=s['stopped'])
        if s['frozen']:
            return dict(kind='RECOVER', frozen=s['frozen'],
                        reason='上一批结果未确认。先核同一批次和原骰，不得换目录重做或重掷')
        if not s['validated']:
            return dict(kind='VALIDATE', reason='校验起点：模组、剧本、日期、阶段、视角、账和可见变化')
        if s['answer']:
            return dict(kind='EXECUTE', mode='resume', by=self.hands(), answer=s['answer'],
                        reason='落实已收到的决定，不重掷、不重复付款')
        p = s['pending']
        if p:
            return self.choice(p)
        actor = self.actor()
        if actor and actor != s['side'] and self.node() not in s['yielded']:
            return dict(kind='WAIT',to=actor,choice='segment',reason='等待对方行动或本方待决，不调用无关规划。')
        if self.node() not in s['surveyed']:
            return dict(kind='SURVEY', segment=self.row()['segment'], actor=self.actor(),
                        topics=self.row().get('rule_topics', ''), required_state=self.row().get('required_state', ''),
                        reason='列出本节点的强制事项、未决权、到期事项和已授权分支')
        req = self.required()
        for key in req:
            if self.plan(key)['status'] in ('missing', 'stale') and self.settled(self.parents(key), req):
                return self.planning(key)
        held = [k for k in req if self.plan(k)['status'] == 'hold' and k not in s['asked']]
        if held:
            s['asked'].append(held[0])
            return dict(kind='WAIT', to='player', choice='unresolved', key=held[0],
                        reason='该计划没有新依据可重算，也没有可复用的结论。请给新事实、改约束、追加预算或同意暂不制定')
        ours = actor in (None, s['side'])
        planned = self.settled(req, req)
        for item in self.agenda():
            if not ours and item.get('kind') != 'choice':
                continue
            if not planned and not item.get('cleared') and item.get('needs') != 'tool':
                continue
            return self.item_step(item)
        stuck = [i for i in s['items'].values() if i['status'] == 'blocked' and i.get('chain')
                 and self.here(i) and i['id'] not in s['asked']]
        if stuck:
            s['asked'].append(stuck[0]['id'])
            return dict(kind='WAIT', to='player', choice='unresolved', key=stuck[0]['id'],
                        reason='正在结算的行动缺少可用决定，正式推进已冻结')
        if self.node() not in s['closed']:
            left = [i['id'] for i in s['items'].values() if i['status'] in OPEN_ITEM and self.here(i)]
            return dict(kind='CLOSE', unresolved=left,
                        reason='核强制项、放弃决定、阶段末效果与期限。未完成任务先登记失败、延期或等待')
        if s['stop'] and self.node() == [s['stop']['turn'], s['stop']['sop']]:
            s['stopped'] = '到达授权终点'
            return None
        last = s['clock']['sop'] == len(s['sop']) - 1
        if last and s['clock']['turn'] not in s['settled']:
            return dict(kind='SETTLE', reason='核胜负、结账、保留未竟任务、归档')
        lapsed = [i['id'] for i in s['items'].values() if i['status'] in OPEN_ITEM and i.get('sop')
                  and i['sop'][1] == s['clock']['sop']]
        nxt = dict(turn=s['clock']['turn'] + 1, sop=0, first=None) if last else \
            dict(turn=s['clock']['turn'], sop=s['clock']['sop'] + 1, first=s['clock']['first'])
        return dict(kind='ADVANCE', to=nxt, lapsed=lapsed,
                    reason='按时序推进。模组有原生回合轨时同步并校验，没有则只记调度器时钟')

    def choice(self, p):
        s = self.s
        who, name = p.get('actor'), p.get('choice')
        mine = who == s['side'] and s['permission'] == 'execute' and \
            ('*' in s['delegated'] or name in s['delegated'])
        if not mine:
            to = 'player' if who == s['side'] else who
            return dict(kind='WAIT', to=to, choice=name, pending=p, reason='该决定属于对应有权方。存档等待，不代为决定')
        lineage = str(p.get('ref') or p.get('combat') or name)
        obj = dict(watch=p.get('watch', []), evidence=p.get('evidence', []))
        t, q = self.gate('choice', 'pending', 'choice:' + str(name), lineage, self.point(),
                         obj, {'pending': digest({k: v for k, v in p.items() if k not in ('evidence', 'watch')})})
        if t['allow']:
            return self.model('choice', 'pending', t, q, '结算链上的本方选择')
        if t['reuse_current']:
            s['answer'] = dict(pending=p, decision=t['reuse'], source='reuse')
            return None
        if name in s['defaults']:
            s['answer'] = dict(pending=p, decision=s['defaults'][name], source='default')
            return None
        return dict(kind='WAIT', to='player', choice=name, pending=p,
                    reason='没有新依据可再调模型（{}），也没有预设缺省。请玩家决定'.format(t['reason']))

    def settled(self, keys, req):
        return all(self.plan(k)['status'] in ('valid', 'waived') for k in keys if k in req)

    def planning(self, key):
        s = self.s
        lvl, plan = level_of(key), self.plan(key)
        if s['authors'].get(lvl) == 'player':
            return dict(kind='WAIT', to='player', choice='plan', key=key, reason=lvl + ' 由玩家确定')
        extra = {'plan:' + k: self.plan(k)['version'] for k in self.parents(key)}
        point = self.point().split('/')[0] if lvl in ('L2', 'L1') else 'campaign'
        lineage, obj = key, plan
        if lvl == 'L3' and s.get('l3_round'):
            # 方向台一轮划定全部方向，所有 L3 是同一个问题，不能换一个方向再问一遍
            watch = sorted({w for k, p in s['plans'].items() if level_of(k) == 'L3' for w in p.get('watch') or []})
            lineage, obj = 'L3', dict(plan, watch=watch)
        t, q = self.gate(lvl, key, 'plan:' + lvl, lineage, point, obj, extra)
        if t['allow']:
            return self.model(lvl, key, t, q, '规划或重规划 ' + key)
        if t['reuse_current']:
            plan['status'] = 'valid'
            return None
        plan.update(status='hold', held=t['reason'])
        self.hold(q, t, self.parents(key))
        return None

    def hands(self):
        return 'executor' if self.s['permission'] == 'execute' else 'player'

    def here(self, item):
        w = item.get('sop')
        return not w or w[0] <= self.s['clock']['sop'] <= w[1]

    def agenda(self):
        items = [i for i in self.s['items'].values() if i['status'] in ('ready', 'active') and self.here(i)]
        return sorted(items, key=lambda i: (i['status'] != 'active', (i.get('sop') or [0, 999])[1],
                                            -i.get('priority', 0), i['id']))

    def item_step(self, item):
        if item.get('cleared') and item.get('batch') is not None:
            return dict(kind='EXECUTE', mode='batch', by=self.hands(), item=item['id'], batch=item['batch'],
                        reason='已授权且条件明确。执行到下一个未知分支即交还')
        if item.get('needs') == 'tool':
            return dict(kind='TOOL', item=item['id'], tool=item.get('tool'), reason='工具可直接确定的事项')
        level = item.get('level', 'L0')
        t, q = self.gate(level, item['id'], 'act:' + item.get('kind', 'task'), item.get('lineage', item['id']),
                         item.get('point', self.point().split('/')[0]), item)
        if t['allow']:
            return self.model(level, item['id'], t, q, '需要在合法候选中取舍')
        if t['reuse_current'] and isinstance(t['reuse'], dict) and t['reuse'].get('batch') is not None:
            item.update(batch=t['reuse']['batch'], cleared=True)
            return None
        item.update(status='blocked', held=t['reason'])
        self.hold(q, t, self.required())
        return None

    # 报回结果 -------------------------------------------------------------
    def report(self, r, host=False):
        s = self.s
        ins = s['open']
        need(ins, '没有等待中的指令，先取 next')
        need(r.get('id') == ins['id'], '结果与当前指令不符，当前是 ' + ins['id'])
        kind = ins['kind']
        if kind in ALLOW:
            # The host adds observations and the verified direction board outside the notification.
            extra = set(r) - ALLOW[kind] - {'id','basis','assessment','plans'}
            need(not extra, 'Unsupported notification fields: ' + str(sorted(extra)))
        if kind == 'MODEL':
            if not host:
                need(not set(r).intersection({'check','verified','facts','plans','items','snapshot','pending',
                                              'directions','events','invalidate'}), 'Untrusted model state or verdict')
            r = reuse.prepare(self, ins, r)
        getattr(self, 'on_' + kind.lower())(ins, r)
        s['open'] = None
        woke = self.ledger.wake(s['facts'], r.get('events', []), s['clock'])
        for w in woke:
            self.unblock(w)
        self.save('report', r)
        out = self.status()
        out['woke'] = [w['key'] for w in woke]
        return out

    def note(self, r, why='external'):
        """指令之外的事实更新，例如玩家换了方向台方案。进行中的模型调用和执行不受打断。"""
        s = self.s
        need(not s['open'] or s['open']['kind'] in ('VALIDATE', 'SURVEY', 'CLOSE', 'WAIT'),
             '当前指令正在办理，先报回结果')
        if s['open'] and s['open'].get('choice') == 'segment':
            need('snapshot' not in r, '对方环节中的新盘面应作为回档报回')
        s['open'] = None
        self.apply(r)
        for w in self.ledger.wake(s['facts'], r.get('events', []), s['clock']):
            self.unblock(w)
        self.save('note', dict(r, why=why))
        return self.status()

    def unblock(self, w):
        target = w['ident']['lineage']
        events = w['why'].get('events', [])
        if target == 'L3':
            for k, p in self.s['plans'].items():
                if level_of(k) == 'L3' and p['status'] == 'hold':
                    p['status'] = 'stale'
                    p['evidence'] += [e for e in events if e not in p['evidence']]
                    if k in self.s['asked']:
                        self.s['asked'].remove(k)
        if target in self.s['plans'] and self.s['plans'][target]['status'] == 'hold':
            self.s['plans'][target]['status'] = 'stale'
            self.s['plans'][target]['evidence'] += [e for e in events if e not in self.s['plans'][target]['evidence']]
        for i in self.s['items'].values():
            if i.get('lineage', i['id']) == target and i['status'] in ('blocked', 'waiting'):
                i['status'] = 'ready'
                i.setdefault('evidence', [])
                i['evidence'] += [e for e in events if e not in i['evidence']]
        for k in (target,):
            if k in self.s['asked']:
                self.s['asked'].remove(k)

    def apply(self, r):
        """各类结果共有的事实更新。只接受外部已核实的内容。"""
        s = self.s
        if 'snapshot' in r:
            s['snapshot'] = r['snapshot']
        if 'pending' in r:
            s['pending'] = r['pending']
        if 'first' in r:
            need(r['first'] in s['sides'], '先手须为双方之一')
            s['clock']['first'] = r['first']
        s['facts'].update(r.get('facts', {}))
        if 'directions' in r:
            s['directions'] = list(r['directions'])
        for i in r.get('items', []):
            need(i.get('id'), '事项须有 id')
            old = s['items'].get(i['id'], dict(status='ready'))
            old.update(i)
            s['items'][i['id']] = old
        for key, body in r.get('plans', {}).items():
            self.plan(key).update(body)
        for key in r.get('invalidate', []):
            self.invalidate(key, r.get('events', []))

    def invalidate(self, key, events):
        """只让被点名的计划失效。没有失效的方向保持原版本。"""
        plan = self.plan(key)
        if plan['status'] in ('valid', 'hold', 'waived'):
            plan['status'] = 'stale'
        plan['evidence'] += [e for e in events if e not in plan['evidence']]
        if key in self.s['asked']:
            self.s['asked'].remove(key)

    def on_stop(self, ins, r):
        need(r.get('continue') is True, '已停止。玩家授权继续时报回 continue 为 true，可同时给新的 stop')
        self.s['stopped'] = None
        self.s['stop'] = r.get('stop')
        if self.s['stop'] and self.node() == [self.s['stop']['turn'], self.s['stop']['sop']]:
            self.s['stop'] = None
        self.apply(r)

    def on_validate(self, ins, r):
        self.apply(r)
        if r.get('status') == 'ok':
            self.s['validated'] = True
        else:
            self.s['stopped'] = '起点校验未通过：' + str(r.get('reason', ''))

    def on_survey(self, ins, r):
        need(r.get('status') == 'ok', '清点未完成时不要报回')
        self.apply(r)
        self.s['surveyed'].append(self.node())

    def on_tool(self, ins, r):
        self.apply(r)
        item = self.s['items'][ins['item']]
        if r.get('status') == 'ok':
            item['status'] = 'done'
        else:
            item.update(needs='model', evidence=item.get('evidence', []) + self.defects(r))

    def on_close(self, ins, r):
        self.apply(r)
        for key, state in r.get('resolve', {}).items():
            need(state in ('done', 'dropped', 'deferred', 'failed'), '任务结局取 done、dropped、deferred、failed')
            self.s['items'][key]['status'] = state
        if r.get('status') == 'ok':
            self.s['closed'].append(self.node())

    def on_settle(self, ins, r):
        self.apply(r)
        self.s['settled'].append(self.s['clock']['turn'])
        if r.get('final'):
            self.s['stopped'] = '终局'
        elif not r.get('continue') and not self.s['stop']:
            self.s['stopped'] = '本游戏回合结束，等待玩家授权继续'

    def on_advance(self, ins, r):
        s = self.s
        ok = self.receipt(ins, r)
        if ok is None:
            s['frozen'] = dict(instruction=ins, receipt=r, why='推进被拒绝')
        if not ok:
            return
        want = ins['to']
        got = r.get('clock', want)
        if (got.get('turn', want['turn']), got.get('sop')) != (want['turn'], want['sop']):
            s['frozen'] = dict(instruction=ins, receipt=r, why='推进后的时点与时序不符')
            return
        for i in s['items'].values():
            if i['id'] in ins['lapsed'] and i['status'] in OPEN_ITEM:
                i['status'] = 'expired'
        s['clock'] = dict(want)
        self.apply(r)

    def on_wait(self, ins, r):
        s = self.s
        for key, g in r.get('grant', {}).items():
            q = self.ledger.history(key=key)
            self.ledger.grant(q['ident'], g['amount'], g.get('by', ins['to']), g.get('reason', '玩家追加'))
        if ins['choice'] == 'segment' and not r.get('pending'):
            s['yielded'].append(self.node())
        if 'clock' in r:
            need(0 <= r['clock']['sop'] < len(s['sop']), '时点超出时序表')
            s['clock'].update(r['clock'])
        if r.get('returned') or 'snapshot' in r and r['snapshot'] != s['snapshot']:
            s['validated'] = False
        self.apply(r)
        r.setdefault('events', [])
        if ins['choice'] == 'ruling' and 'decision' in r:
            s['pending'] = None
            s['facts']['ruling:' + ins['pending']['source']] = r['decision']
            r['events'].append('answer:' + ins['pending']['source'])
        elif 'decision' in r:
            need(ins.get('pending'), '当前没有待决事项可答复')
            s['answer'] = dict(pending=ins['pending'], decision=r['decision'], source=ins['to'])
        if ins['choice'] in ('plan', 'unresolved') and ins['key'] in s['plans']:
            plan = s['plans'][ins['key']]
            if r.get('proceed'):
                plan['status'] = 'waived'
            elif r.get('publish'):
                self.publish(ins['key'], r)
            elif plan['status'] == 'hold':
                plan['status'] = 'stale'
        if ins['choice'] == 'unresolved' and ins['key'] in s['items']:
            item = s['items'][ins['key']]
            if r.get('proceed'):
                item['status'] = 'dropped'
            elif 'batch' in r:
                item.update(batch=r['batch'], cleared=True, status='ready')
            else:
                item['status'] = 'ready'
        if ins.get('key'):
            r['events'].append('answer:' + ins['key'])

    def publish(self, key, r):
        plan = self.plan(key)
        plan.update(status='valid', version=plan['version'] + 1, evidence=[], held=None)
        if 'watch' in r:
            plan['watch'] = r['watch']
        r.setdefault('events', []).append('plan:{}@{}'.format(key, plan['version']))

    def defects(self, r):
        out = []
        for d in (r.get('check') or r).get('defects', []):
            out.append(d['id'] if isinstance(d, dict) and d.get('id') else 'defect:' + digest(d))
        return out

    def check_model(self, ins, r):
        level = ins['question']['level']
        name = 'check:' + level
        registered = self.s.get('tools', {})
        tool = (self.tools.get(name) or registered.get(name)
                or self.tools.get('check:*') or registered.get('check:*'))
        if tool:
            payload = dict(instruction=ins, report=r, snapshot=self.s['snapshot'])
            if callable(tool):
                result = tool(payload)
            else:
                need(isinstance(tool, list) and tool and all(isinstance(x, str) for x in tool),
                     'Expected a trusted checker argument list')
                p = subprocess.run(tool, input=canon(payload).encode('utf8'), stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, timeout=60)
                need(p.returncode == 0, 'Checker failed: ' + p.stderr.decode('utf8','replace')[-500:])
                result = json.loads(p.stdout.decode('utf-8-sig'))
            need(isinstance(result,dict) and type(result.get('ok')) is bool and
                 (result['ok'] or result.get('defects')), 'Checker must return ok or defects')
            result.setdefault('by','tool:' + name)
            return result
        if level in self.s.get('trust',[]) and not r.get('done'):
            return dict(ok=True,by='trusted-plan')
        check = r.get('check')
        need(isinstance(check, dict) and type(check.get('ok')) is bool, 'Missing independent check')
        return check

    def on_model(self, ins, r):
        s, q = self.s, ins['question']
        target = q['target']
        obj = s['pending'] if target == 'pending' else s['plans'].get(target) or s['items'][target]
        base = dict(facts=q['facts'], evidence=q['evidence'], candidate=r.get('candidate'), affects=q['affects'],
                    level=q['level'], budget=q['budget'], watch=q['watch'], step=ins['id'])
        if 'escalate' in r:
            e = r['escalate']
            need(all(e.get(k) not in (None, '', []) for k in ESCALATION),
                 '上报须写明 ' + '、'.join(ESCALATION))
            top = min(e['threatens'], key=lambda k: RANK.index(level_of(k)) if level_of(k) in RANK else -1)
            self.ledger.record(q['ident'], 'escalated', result=e, target=top,
                               wake=None, note=str(e['gap']), **base)
            self.suspend(target, obj, q, ['plan:' + top + '@*', 'answer:' + target])
            if level_of(top) in RANK:
                self.invalidate(top, [e['event']])
            else:
                s['pending'] = dict(actor=top, choice='ruling', request=e, source=target)
            return
        if 'wait' in r:
            need(r['wait'].get('wake'), '等待须写明唤醒条件')
            self.ledger.record(q['ident'], 'waiting', wake=r['wait']['wake'], note=r['wait'].get('reason', ''), **base)
            if target != 'pending':
                obj['status'] = 'hold' if target in s['plans'] else 'blocked'
            return
        check = self.check_model(ins, r)
        r['check'] = check
        base['note'] = 'checked_by:' + check.get('by', check.get('scope', 'host'))
        if check['ok']:
            self.apply(r)
            result = dict(proposal=r.get('proposal'), batch=r.get('batch'))
            reuse.remember(s, ins, result)
            self.ledger.record(q['ident'], 'accepted', result=result, **base)
            if target == 'pending':
                s['answer'] = dict(pending=s['pending'], decision=r.get('proposal'), source='model')
            elif target in s['plans']:
                self.publish(target, r)
            elif r.get('done'):
                # L1 dispatch completes the decomposition, not the bound objective.
                obj['status'] = ('awaiting_acceptance' if obj.get('tool')=='acceptance'
                                 and r.get('items') else 'done')
            else:
                need(r.get('batch') is not None, '行动提案须给出可交执行器的 batch，或报 done')
                obj.update(batch=r['batch'], cleared=True, evidence=[])
            return
        found = self.defects(r)
        seen = r.get('candidate') is not None and \
            digest(r['candidate']) in {a['candidate'] for a in self.ledger.attempts(self.ledger.resolve(q['ident'])[0])}
        self.ledger.record(q['ident'], 'repeat' if seen else 'rejected', reasons=check.get('defects', []), **base)
        if target == 'pending':
            obj['evidence'] = obj.get('evidence', []) + [d for d in found if d not in obj.get('evidence', [])]
        else:
            obj['evidence'] = obj.get('evidence', []) + [d for d in found if d not in obj.get('evidence', [])]
            if target in s['plans']:
                obj['status'] = 'stale'

    def suspend(self, target, obj, q, events):
        if target == 'pending':
            return
        obj['status'] = 'hold' if target in self.s['plans'] else 'waiting'
        key = self.ledger.resolve(q['ident'])[0]
        with self.ledger.db:
            self.ledger.db.execute("update question set status='waiting', wake=? where key=?",
                                   (canon(dict(events=events)), key))

    def receipt(self, ins, r):
        """执行器回执。confirmed 须经独立回放或核对，unclear 冻结，rejected 表示未提交任何改动。"""
        s = self.s
        st = r.get('status')
        need(st in ('confirmed', 'unclear', 'rejected', 'retry'), '回执 status 取 confirmed、unclear、rejected、retry')
        if st == 'confirmed' and (r.get('verified') is not True or
                                  r.get('start') not in (None, s['snapshot']) and s['snapshot'] is not None):
            st = 'unclear'
            r['why'] = '缺独立核验，或起点指纹与当前盘面不符'
        if st == 'unclear':
            s['frozen'] = dict(instruction=ins, receipt=r, why=r.get('why', '结果未确认'))
            return False
        if st == 'retry':
            return False
        return st == 'confirmed' or None

    def on_execute(self, ins, r, recovering=False):
        s = self.s
        ok = self.receipt(ins, r)
        item = s['items'].get(ins.get('item')) if ins.get('item') else None
        if ok is False:
            return
        if ok is None:
            if item:
                item.update(cleared=False, batch=None,
                            evidence=item.get('evidence', []) + [d for d in self.defects(r)
                                                                 if d not in item.get('evidence', [])])
            elif s['answer'] and s['answer']['source'] in ('model', 'reuse', 'default'):
                p = s['pending']
                p['evidence'] = p.get('evidence', []) + self.defects(r)
                s['answer'] = None
            else:
                s['frozen'] = dict(instruction=ins, receipt=r, why='有权方的决定未能落实')
            return
        if ins['mode'] == 'resume':
            s['answer'] = None
            s['pending'] = None
        self.apply(r)
        if item:
            if r.get('more'):
                item.update(cleared=False, batch=None, status='active')
            else:
                item['status'] = 'awaiting_acceptance' if item.get('tool')=='acceptance' else 'done'

    def on_recover(self, ins, r):
        s = self.s
        frozen = s['frozen']
        s['frozen'] = None
        if r.get('status') == 'unclear':
            s['stopped'] = '批次无法恢复，需人工核对：' + str(r.get('why', frozen['why']))
            return
        handler = self.on_advance if frozen['instruction']['kind'] == 'ADVANCE' else self.on_execute
        handler(frozen['instruction'], r)
        if s['frozen']:
            s['stopped'] = '恢复后仍不一致：' + s['frozen']['why']
        elif r.get('revalidate', True):
            s['validated'] = False
