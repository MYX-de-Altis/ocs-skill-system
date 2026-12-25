"""独立目标验收层的测试。Python 3.6+。只用临时目录，不接触存档和其他模块的数据。

python -B acceptance/test_acceptance.py -v
"""
import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.append(str(HERE.parent / 'loop'))       # 只为联调时取调度器；cli 仍是本目录的
import cli
import confirm as cf
import goal
import layers
import notify
from evaluate import MET, UNMET, UNKNOWN, evaluate, gaps, refs, span

EX = HERE / 'examples'


def ex(name):
    return json.loads((EX / name).read_text('utf8'))


def specs():
    return {g: ex('bridge/goals/%s.json' % g) for g in ('G1', 'S1', 'P1', 'T1B')}


def facts(turn=1, sop=7, point=None, snapshot='s0', **kw):
    f = dict(snapshot=snapshot, provider='test', clock=dict(turn=turn, sop=sop), viewer='Axis',
             hexes={'h1': dict(control='Axis'), 'h2': dict(control=None)},
             units={'x': dict(side='Axis', hex='h0', steps=3, mp_left=6),
                    'e': dict(side='Allied', hex='h2', steps=2)},
             resources={'D1': dict(T=2)}, events=[dict(id='E1', type='combat', hex='h1', result='retreat')],
             values={}, complete=['units', 'events'])
    if point:
        f['clock']['point'] = point
    f.update(kw)
    return f


CLEAR = dict(count='units', where=dict(side='Allied', hex=dict(op='in', value=['h1', 'h2'])), op='==', value=0)


def simple(**kw):
    """一个 L1 目标：守军撤出 h1，且 h1、h2 无敌军。期限第 1 回合第 8 节点末。"""
    s = dict(id='T', level='L1', rev=1, title='开路', parent='P', issued_by='L2:1',
             window=dict(deadline=dict(turn=1, sop=8)),
             criteria=[dict(id='out', text='守军撤出', condition=dict(event=dict(type='combat', result='retreat'))),
                       dict(id='clear', text='通路无敌军', condition=copy.deepcopy(CLEAR))],
             bind=dict(item='bridge', invalidate=['L2:1']))
    s.update(kw)
    return s


def moved(f, unit, hex_):
    f = copy.deepcopy(f)
    f['units'][unit]['hex'] = hex_
    return f


class EvaluateTest(unittest.TestCase):
    def st(self, cond, f=None):
        return evaluate(cond, f or facts())['status']

    def test_fact_and_sugar(self):
        self.assertEqual(self.st(dict(control='h1', by='Axis')), MET)
        self.assertEqual(self.st(dict(control='h1', by=['Allied'])), UNMET)
        self.assertEqual(self.st(dict(unit='x', at=['h0', 'h1'])), MET)
        self.assertEqual(self.st(dict(unit='x', field='steps', op='>=', value=4)), UNMET)
        self.assertEqual(self.st(dict(resource='T', holder='D1', op='>=', value=2)), MET)
        self.assertEqual(self.st(dict(event=dict(type='combat', hex='h1'))), MET)
        self.assertEqual(self.st(dict(fact=['units', 'x', 'steps'], op='>', value=dict(ref=['units', 'e', 'steps']))), MET)
        r = evaluate(dict(control='h1', by='Axis'), facts())
        self.assertEqual(r['evidence'], dict(ref='fact:hexes/h1/control', op='==', known=True, value='Axis',
                                             expected='Axis'))

    def test_missing_and_hidden_are_unknown_not_false(self):
        self.assertEqual(self.st(dict(control='h9', by='Axis')), UNKNOWN)
        f = facts(unknown=[['hexes', 'h1']])
        r = evaluate(dict(control='h1', by='Axis'), f)
        self.assertEqual((r['status'], r['evidence']['why']), (UNKNOWN, 'hidden'))
        self.assertEqual(self.st(dict(unit='x', field='steps', op='>=', value='many')), UNKNOWN)
        # 列全的节里查不到才算没有
        self.assertEqual(self.st(dict(fact=['units', 'ghost'], op='absent')), MET)
        self.assertEqual(self.st(dict(fact=['hexes', 'h9'], op='absent')), UNKNOWN)
        self.assertEqual(gaps(evaluate(dict(control='h9', by='Axis'), facts()))['missing'], ['fact:hexes/h9/control'])

    def test_count_gives_only_lower_bound_when_incomplete(self):
        self.assertEqual(self.st(CLEAR), UNMET)                       # 看得到敌军：确定不通
        self.assertEqual(self.st(CLEAR, moved(facts(), 'e', 'h7')), MET)
        fog = moved(facts(complete=['events']), 'e', 'h7')
        self.assertEqual(self.st(CLEAR, fog), UNKNOWN)                # 清单不全：没看到不等于没有
        self.assertEqual(self.st(dict(CLEAR, op='>=', value=1), facts(complete=[])), MET)
        need = dict(CLEAR, requires=[['hexes', 'h2', 'control']])
        self.assertEqual(self.st(need, moved(facts(), 'e', 'h7')), MET)
        blind = moved(facts(unknown=[['hexes', 'h2']]), 'e', 'h7')
        self.assertEqual(self.st(need, blind), UNKNOWN)
        self.assertEqual(self.st(need, facts(unknown=[['hexes', 'h2']])), UNMET)
        hidden = facts(unknown=[['units', 'e', 'hex']])
        r = evaluate(CLEAR, hidden)
        self.assertEqual((r['status'], r['evidence']['unsure']), (UNKNOWN, ['e']))

    def test_span(self):
        self.assertEqual([span('==', 0, 0, 0), span('==', 0, None, 0), span('==', 1, None, 0)], [MET, UNKNOWN, UNMET])
        self.assertEqual([span('<=', 1, 2, 2), span('<=', 1, None, 2), span('<', 2, None, 2)], [MET, UNKNOWN, UNMET])
        self.assertEqual([span('!=', 1, None, 0), span('!=', 0, 0, 0), span('>', 0, 1, 1)], [MET, UNMET, UNMET])

    def test_three_valued_combinators(self):
        t, f, u = dict(control='h1', by='Axis'), dict(control='h1', by='Allied'), dict(control='h9', by='Axis')
        self.assertEqual(self.st(dict(all=[t, u])), UNKNOWN)
        self.assertEqual(self.st(dict(all=[t, u, f])), UNMET)
        self.assertEqual(self.st(dict(any=[f, u])), UNKNOWN)
        self.assertEqual(self.st(dict(any=[f, u, t])), MET)
        self.assertEqual(self.st({'not': u}), UNKNOWN)
        self.assertEqual(self.st({'not': f}), MET)
        self.assertEqual(self.st(dict(at_least=2, of=[t, t, u])), MET)
        self.assertEqual(self.st(dict(at_least=2, of=[t, f, u])), UNKNOWN)
        self.assertEqual(self.st(dict(at_least=2, of=[t, f, f])), UNMET)

    def test_informal_is_never_decided_by_program(self):
        r = evaluate(dict(informal='敌军士气已崩溃'), facts())
        self.assertEqual((r['status'], r['ask']), (UNKNOWN, 'player'))
        self.assertEqual(gaps(r)['informal'], ['敌军士气已崩溃'])

    def test_any_module_naming(self):
        """格号、单位名、资源名只是键，换一套写法照样求值。"""
        f = dict(snapshot='k', provider='test', clock=dict(turn=3, sop=1),
                 hexes={'12.04': dict(control='UN')}, units={'1 Cav/7': dict(side='UN', hex='12.04')},
                 resources={'8th Army': dict(SP=3.5)})
        self.assertEqual(self.st(dict(all=[dict(control='12.04', by='UN'), dict(unit='1 Cav/7', at='12.04'),
                                          dict(resource='SP', holder='8th Army', op='>=', value=3)]), f), MET)
        self.assertEqual(refs(evaluate(dict(control='12.04', by='UN'), f)), ['fact:hexes/12.04/control'])


class SpecTest(unittest.TestCase):
    """09.01 验收条件 Schema，09.02 上下级传递，09.06–09.09 各层的形状要求。"""

    def test_examples_are_valid(self):
        sp = specs()
        for g, s in sp.items():
            self.assertEqual(goal.validate_spec(s, sp.get(s.get('parent'))), [], g)
        self.assertEqual(goal.validate_spec(simple()), [])

    def test_rejects_bad_specs(self):
        bad = lambda **kw: goal.validate_spec(simple(**kw))
        self.assertTrue(bad(criteria=[dict(id='a', condition=dict(nonsense=1))]))
        self.assertTrue(bad(criteria=[]))
        self.assertTrue(bad(level='L9'))
        self.assertIn('a：hold 须写 hold.until', bad(criteria=[dict(id='a', mode='hold', condition=CLEAR)]))
        late = dict(id='a', condition=CLEAR, by=dict(turn=2, sop=1))
        self.assertIn('a：by 晚于目标期限', bad(criteria=[late]))
        self.assertIn('验收项 id 重复：a', bad(criteria=[dict(id='a', condition=CLEAR), dict(id='a', condition=CLEAR)]))
        self.assertIn('reopen.watch 引用了不存在的验收项 zz', bad(reopen=dict(watch=['zz'])))
        s = simple()
        del s['parent'], s['window']
        self.assertEqual(goal.validate_spec(s), ['L1 目标须写上级 parent', 'L1 目标须写期限 window.deadline'])

    def test_level_profiles(self):
        l3 = dict(id='S', level='L3', rev=1, title='t', parent='G', criteria=[dict(id='a', condition=CLEAR)])
        self.assertIn('L3 目标至少要有一项里程碑（milestone）', goal.validate_spec(l3))
        l3['criteria'][0]['milestone'] = True
        self.assertEqual(goal.validate_spec(l3), ['里程碑 a 须写期限 by，或目标写 window.deadline'])
        l4 = dict(id='G', level='L4', rev=1, title='t', issued_by='L3:D1', criteria=[dict(id='a', condition=CLEAR)])
        self.assertEqual(goal.validate_spec(l4), ['L4 的验收条件须由 player 确定'])
        # 层级要求是数据，可按对局替换
        own = dict(order=goal.LEVELS['order'], levels=dict(L4=dict(issuers=['player', 'L3:D1'])))
        self.assertEqual(goal.validate_spec(l4, levels=own), [])
        l2 = simple(id='P', level='L2', parent='S',
                    window=dict({'from': dict(turn=1, sop=7)}, deadline=dict(turn=2, sop=8)))
        self.assertIn('L2 目标的窗口须在同一游戏回合内', goal.validate_spec(l2))
        self.assertEqual(goal.validate_spec(simple(), parent=l4), ['L1 的上级须是 L2', 'parent 应为 G'])

    def test_inherit_and_check(self):
        sp = specs()
        draft = dict(id='T1B', level='L1', rev=1, title='使桥头能够通行', issued_by='L2:1',
                     criteria=[dict(id='air-kept', condition=dict(event=dict(type='air_mission'), op='<=', value=1))])
        child = goal.inherit(sp['P1'], draft)
        self.assertEqual([(c['id'], c.get('source')) for c in child['criteria']],
                         [('defender-out', 'parent'), ('route-open', 'parent'), ('air-kept', None)])
        self.assertEqual((child['parent'], child['parent_rev'], child['window']['deadline']),
                         ('P1', 1, dict(turn=1, sop=8)))
        self.assertEqual(goal.validate_spec(child, sp['P1']), [])

    def test_child_cannot_drop_relax_or_delay(self):
        sp = specs()
        chk = lambda c: goal.check_inheritance(sp['P1'], c)
        c = copy.deepcopy(sp['T1B'])
        c['criteria'] = c['criteria'][1:]
        self.assertEqual(chk(c), ['缺少上级指定的验收项 defender-out'])
        c = copy.deepcopy(sp['T1B'])
        c['criteria'][1]['mode'] = 'instant'           # 把“保持到移动结束”改成“成立一次即可”
        del c['criteria'][1]['hold']
        self.assertEqual(chk(c), ['上级指定的 route-open 被改动'])
        c = copy.deepcopy(sp['T1B'])
        c['criteria'][0]['text'] = '换个说法'            # 只改措辞不算改条件
        self.assertEqual(chk(c), [])
        c = copy.deepcopy(sp['T1B'])
        c['window']['deadline'] = dict(turn=1, sop=9)
        c['fail_when'] = []
        self.assertEqual(chk(c), ['缺少上级指定的失败条件 reserve-touched', '期限不得晚于上级指定的时点'])
        newer = dict(sp['P1'], rev=2)
        self.assertEqual(goal.check_inheritance(newer, sp['T1B']), ['上级目标已是第 2 版，须重新继承（现为 1）'])

    def test_memory_record_can_carry_acceptance(self):
        """共享的记忆记录 schema 只多了可选的 acceptance 字段，旧记录照常合格。"""
        from jsonschema import Draft7Validator
        design = HERE.parent / 'memory-design'
        v = Draft7Validator(json.loads((design / 'record.schema.json').read_text('utf8')))
        for name, gid in (('M1/T1B.json', 'T1B'), ('M2/P1.json', 'P1'), ('M3/S1.json', 'S1'), ('M3/G1.json', 'G1')):
            rec = json.loads((design / 'example' / name).read_text('utf8'))
            self.assertEqual(list(v.iter_errors(rec)), [], name)
            rec['data']['acceptance'] = dict(goal=gid, rev=1, status='active', evidence=['ev-0123456789abcdef'],
                                             spec=specs()[gid])
            self.assertEqual(list(v.iter_errors(rec)), [], name)
            rec['data']['acceptance']['rev'] = 0
            self.assertTrue(list(v.iter_errors(rec)), name)


class GoalTest(unittest.TestCase):
    def run_seq(self, spec, seq, state=None, confirm=None):
        out = []
        for f in seq:
            r = goal.step(spec, state, f, confirm)
            state = r['state']
            out.append(r)
        return out

    # 09.06 / harness-design-gaps 第 10 节的验收场景
    def test_retreat_is_not_open_route(self):
        """敌军退却、战斗事件完成，但另一敌军仍阻断路线：通路目标保持未达。须保持到移动结束，届时再核。"""
        sp, st = specs(), {}
        seen = []
        for name in ('1-retreat', '2-open', '3-held'):
            res = goal.step_all(sp, st, ex('bridge/facts-%s.json' % name))
            st = {g: r['state'] for g, r in res.items()}
            seen.append({g: r['state']['status'] for g, r in res.items()})
        self.assertEqual([s['T1B'] for s in seen], ['active', 'holding', 'achieved'])
        self.assertEqual([s['P1'] for s in seen], ['active', 'active', 'achieved'])
        first = goal.step_all(sp, {}, ex('bridge/facts-1-retreat.json'))['T1B']['evidence']
        rows = {c['id']: c for c in first['criteria']}
        self.assertEqual((rows['defender-out']['status'], rows['route-open']['status']), (MET, UNMET))
        self.assertEqual(rows['route-open']['result']['evidence']['matched'], ['A2'])
        self.assertEqual(first['verdict'], 'unmet')
        self.assertEqual([h['event'] for h in st['T1B']['history']], ['hold_started', 'hold_complete'])
        # 09.08 里程碑、09.09 结局
        s1 = res['S1']['evidence']['summary']
        self.assertEqual([(m['id'], m['status']) for m in s1['milestones']], [('m1', MET), ('m2', UNMET)])
        self.assertEqual(res['G1']['evidence']['summary']['outcome']['provisional'], True)

    # 09.11 持续保持
    def test_hold_broken_then_missed(self):
        sp, st = specs(), {}
        for name in ('2-open', '3-lost'):
            res = goal.step_all(sp, st, ex('bridge/facts-%s.json' % name))
            st = {g: r['state'] for g, r in res.items()}
        t = res['T1B']
        self.assertEqual((t['state']['status'], t['evidence']['event']), ('partial', 'criterion_missed'))
        self.assertEqual(t['state']['criteria']['route-open']['breaks'], 1)
        self.assertIn(dict(note='hold_broken', criterion='route-open'), t['notes'])
        # 09.12 终止记录
        term = t['evidence']['termination']
        self.assertEqual((term['kind'], term['cause'], term['carry'], term['met']),
                         ('partial', 'criterion_missed', ['route-open'], ['defender-out', 'air-kept']))
        self.assertEqual(res['P1']['state']['status'], 'partial')        # 上级读到下级未达成
        self.assertEqual(notify.to_scheduler('CLOSE', sp, res)['invalidate'], ['L2:1'])

    def test_hold_break_midway_restarts(self):
        s = simple(criteria=[dict(id='clear', mode='hold', hold=dict(until=dict(turn=1, sop=9)), condition=CLEAR)],
                   window=dict(deadline=dict(turn=1, sop=9)))
        open_, shut = moved(facts(), 'e', 'h7'), facts()
        seq = [open_, dict(shut, clock=dict(turn=1, sop=8)), dict(open_, clock=dict(turn=1, sop=8)),
               dict(open_, clock=dict(turn=1, sop=9, point='end'))]
        rs = self.run_seq(s, seq)
        self.assertEqual([r['state']['status'] for r in rs], ['holding', 'active', 'holding', 'achieved'])
        self.assertEqual([r['evidence'].get('event') for r in rs], ['hold_started', 'hold_broken', 'hold_started',
                                                                    'hold_complete'])
        self.assertEqual(rs[-1]['state']['criteria']['clear']['held_since'], dict(turn=1, sop=8))
        # 保持期内有一次看不到：记缺口，不算断，也不提前算成
        fog = dict(moved(facts(unknown=[['units', 'e', 'hex']]), 'e', 'h7'), clock=dict(turn=1, sop=8))
        rs = self.run_seq(s, [open_, fog, dict(open_, clock=dict(turn=1, sop=9, point='end'))])
        self.assertEqual([r['state']['status'] for r in rs], ['holding', 'holding', 'achieved'])
        self.assertEqual(rs[-1]['state']['criteria']['clear']['gaps'], 1)

    # 09.12 部分达成、失败、过期、取消
    def test_deadline_outcomes(self):
        end = dict(clock=dict(turn=1, sop=8, point='end'))
        r = goal.step(simple(), None, dict(facts(), **end))
        self.assertEqual((r['state']['status'], r['evidence']['verdict'], r['evidence']['event']),
                         ('partial', 'partial', 'deadline'))
        self.assertEqual(r['evidence']['summary']['progress'], 0.5)
        r = goal.step(simple(), None, dict(facts(events=[]), **end))
        self.assertEqual((r['state']['status'], r['state']['termination']['kind']), ('expired', 'expired'))
        r = goal.step(simple(), None, dict(facts(), clock=dict(turn=1, sop=9)))
        self.assertEqual((r['state']['status'], r['evidence']['late']), ('partial', True))
        fail = simple(fail_when=[dict(id='t', text='动了预留', condition=dict(resource='T', holder='D1', op='<', value=2))])
        r = goal.step(fail, None, facts(resources={'D1': dict(T=1)}))
        self.assertEqual((r['state']['status'], r['evidence']['event']), ('failed', 'fail_condition'))
        # 终态之后不再求值
        again = goal.step(fail, r['state'], facts())
        self.assertEqual((again['state']['status'], again['evidence']['skipped'], again['events']),
                         ('failed', 'terminal', []))

    def test_insufficient_evidence_is_not_failure(self):
        fog = moved(facts(complete=['events'], clock=dict(turn=1, sop=8, point='end')), 'e', 'h7')
        r = goal.step(simple(), None, fog)
        self.assertEqual((r['state']['status'], r['evidence']['verdict']), ('awaiting', 'unknown'))
        self.assertEqual([(q['criterion'], q['why'], q['missing']) for q in r['requests']],
                         [('clear', 'missing_facts', ['fact:units/*'])])
        # 事实补齐后照常判定
        r2 = goal.step(simple(), r['state'], dict(moved(facts(), 'e', 'h7'), clock=fog['clock'], snapshot='s1'))
        self.assertEqual((r2['state']['status'], r2['evidence']['event']), ('achieved', 'met'))

    def test_before_window_and_draft(self):
        s = simple(window={'from': dict(turn=1, sop=8), 'deadline': dict(turn=1, sop=8)})
        r = goal.step(s, None, moved(facts(), 'e', 'h7'))
        self.assertEqual((r['state']['status'], r['evidence']['skipped']), ('active', 'before_window'))
        d = goal.step(simple(initial='draft'), None, moved(facts(), 'e', 'h7'))
        self.assertEqual((d['state']['status'], d['evidence']['skipped']), ('draft', 'draft'))

    def test_check_at_point(self):
        """指定时点复查：到点前不判，到点判一次并锁定。"""
        s = simple(criteria=[dict(id='c', mode='at', at=dict(turn=1, sop=8), condition=dict(control='h1', by='Axis'))])
        rs = self.run_seq(s, [facts(), facts(sop=8, hexes={'h1': dict(control='Allied')}),
                              facts(sop=8, point='end')])
        self.assertEqual([r['state']['criteria']['c']['status'] for r in rs], ['pending', 'pending', MET])
        self.assertEqual(rs[-1]['state']['status'], 'achieved')
        lost = goal.step(s, None, facts(sop=8, point='end', hexes={'h1': dict(control='Allied')}))
        self.assertEqual((lost['state']['criteria']['c']['status'], lost['state']['status']), ('missed', 'failed'))

    # 09.08
    def test_l3_milestone_missed_calls_for_review(self):
        sp = specs()
        f = dict(ex('bridge/facts-3-lost.json'), clock=dict(turn=1, sop=33, point='end'), snapshot='x')
        res = goal.step_all(sp, {}, f)
        s1 = res['S1']
        self.assertEqual((s1['state']['status'], s1['evidence']['event']), ('failed', 'criterion_missed'))
        self.assertIn(dict(note='criterion_missed', criterion='m1', milestone=True), s1['notes'])
        self.assertIn('L3:D1', notify.to_scheduler('SURVEY', sp, res)['invalidate'])
        # 有权方改版后继续：新里程碑生效
        new = copy.deepcopy(sp['S1'])
        new.update(rev=2, criteria=[c for c in new['criteria'] if c['id'] != 'm1'])
        out = goal.command(sp['S1'], s1['state'], dict(op='revise', by='L3:D1', at=f['clock'], reason='改道', spec=new))
        self.assertEqual((out['state']['status'], out['state']['rev'], sorted(out['state']['criteria'])),
                         ('active', 2, ['exhausted', 'm2']))

    # 09.09
    def test_l4_outcome(self):
        g = specs()['G1']
        end = dict(turn=5, sop=33, point='end')
        hexes = {'C30.10': dict(control='Axis'), 'C34.12': dict(control='Axis')}
        early = goal.step(g, None, facts(turn=2, hexes=hexes, values=dict(vp=dict(Axis=12))))
        self.assertEqual((early['state']['status'], early['evidence']['summary']['outcome']['name'],
                          early['evidence']['summary']['outcome']['provisional']), ('active', '大胜', True))
        win = goal.step(g, early['state'], facts(clock=end, hexes=hexes, values=dict(vp=dict(Axis=12))))
        o = win['evidence']['summary']['outcome']
        self.assertEqual((win['state']['status'], o['name'], o['provisional']), ('achieved', '大胜', False))
        half = goal.step(g, None, facts(clock=end, hexes={'C30.10': dict(control='Axis'),
                                                           'C34.12': dict(control='Allied')}))
        self.assertEqual((half['state']['status'], half['evidence']['summary']['outcome']['name']), ('partial', '小胜'))
        fog = goal.step(g, None, facts(clock=end, hexes={'C30.10': dict(control='Allied')}))
        self.assertEqual((fog['state']['status'], fog['evidence']['summary']['outcome']['name'],
                          fog['evidence']['summary']['outcome'].get('undetermined')), ('failed', None, True))

    # 09.10
    def test_every_transition_is_in_the_table(self):
        table = goal.LIFE['transitions']
        self.assertEqual(sorted(table), sorted(goal.LIFE['states']))
        for src, evs in table.items():
            for ev, tos in evs.items():
                self.assertTrue(ev in goal.LIFE['by_program'] or ev in goal.LIFE['by_authority'], ev)
                self.assertTrue(set(tos) <= set(table), (src, ev))
        self.assertEqual(table['cancelled'], {})
        for t in goal.LIFE['terminal']:
            self.assertFalse(set(table[t]) - {'reopen', 'revise'}, t)
        st = goal.new_state(simple())
        with self.assertRaises(ValueError):
            goal.move(st, 'achieved', 'deadline', dict(turn=1, sop=1))
        with self.assertRaises(ValueError):
            goal.move(dict(st, status='cancelled'), 'active', 'reopen', dict(turn=1, sop=1))
        self.assertEqual(set(goal.LIFE['scheduler_item'].values()) - set(notify.RESOLVE), set())
        self.assertEqual(sorted(goal.LIFE['verdict']), sorted(goal.LIFE['states']))

    def test_commands_need_authority(self):
        s, at = simple(), dict(turn=1, sop=7)
        st = goal.step(s, None, facts())['state']
        with self.assertRaises(ValueError) as e:
            goal.command(s, st, dict(op='cancel', by='L1:bridge', at=at, reason='不想做了'))
        self.assertIn('无权', str(e.exception))
        with self.assertRaises(ValueError):
            goal.command(s, st, dict(op='cancel', by='player', at=at))          # 没写原因
        out = goal.command(s, st, dict(op='cancel', by='L2:1', at=at, reason='上级改了目标'))
        term = out['state']['termination']
        self.assertEqual((out['state']['status'], term['kind'], term['by'], term['reason'], term['met']),
                         ('cancelled', 'cancelled', 'L2:1', '上级改了目标', ['out']))
        with self.assertRaises(ValueError):
            goal.command(s, out['state'], dict(op='reopen', by='player', at=at, reason='反悔'))
        d = goal.new_state(simple(initial='draft'))
        self.assertEqual(goal.command(s, d, dict(op='activate', by='player', at=at))['state']['status'], 'active')

    def test_revise_keeps_what_is_still_proved(self):
        s = simple()
        st = goal.step(s, None, facts())['state']
        new = simple(rev=2, criteria=[s['criteria'][0], dict(id='clear', condition=dict(control='h2', by='Axis'))])
        out = goal.command(s, st, dict(op='revise', by='player', at=dict(turn=1, sop=7), reason='改条件', spec=new))
        self.assertEqual({k: v['status'] for k, v in out['state']['criteria'].items()}, dict(out=MET, clear='pending'))
        with self.assertRaises(ValueError):
            goal.step(s, out['state'], facts())                                  # 旧说明不能再用
        with self.assertRaises(ValueError):
            goal.command(s, st, dict(op='revise', by='player', at=dict(turn=1, sop=7), reason='x', spec=s))

    # 09.13
    def test_reopen(self):
        s = simple(reopen=dict(watch=['clear'], max=1), window=dict(deadline=dict(turn=1, sop=9)))
        open_, shut = moved(facts(), 'e', 'h7'), facts()
        at = lambda f, sop: dict(f, clock=dict(turn=1, sop=sop))
        r = goal.step(s, None, open_)
        self.assertEqual(r['state']['status'], 'achieved')
        self.assertEqual(goal.reopen_check(s, r['state'], open_)['reason'], 'intact')
        fog = dict(open_, unknown=[['units', 'e', 'hex']])
        self.assertEqual(goal.reopen_check(s, r['state'], fog)['reason'], 'unverified')
        r2 = goal.step(s, r['state'], at(shut, 8))
        self.assertEqual((r2['state']['status'], r2['evidence']['event'], r2['evidence']['reopen']['lost']),
                         ('active', 'reopen', ['clear']))
        self.assertEqual(r2['state']['criteria']['out']['status'], MET)          # 没丢的不重验
        r3 = goal.step(s, r2['state'], at(open_, 8))
        self.assertEqual(r3['state']['status'], 'achieved')
        # 第二次丢失：超过自动重开上限，只通知一次，交有权方
        r4 = goal.step(s, r3['state'], at(shut, 9))
        self.assertEqual((r4['state']['status'], r4['evidence']['reopen']['reason']), ('achieved', 'limit'))
        self.assertEqual(r4['notes'], [dict(note='lost', reason='limit', criteria=['clear'])])
        self.assertEqual(notify.to_scheduler('SURVEY', {'T': s}, {'T': r4})['invalidate'], ['L2:1'])
        r5 = goal.step(s, r4['state'], dict(at(shut, 9), snapshot='s9'))
        self.assertEqual(r5['notes'], [])
        man = goal.command(s, r5['state'], dict(op='reopen', by='player', at=dict(turn=1, sop=9), reason='要求重夺'))
        self.assertEqual((man['state']['status'], man['state']['reopened']), ('active', 2))
        # 期限过后才丢：不重开
        late = goal.reopen_check(s, r['state'], at(shut, 10))
        self.assertEqual((late['reopen'], late['reason']), (False, 'lost_after_window'))
        self.assertEqual(goal.reopen_check(simple(), r['state'], shut)['reason'], 'no_rule')
        self.assertEqual(goal.reopen_check(s, r2['state'], shut)['reason'], 'not_achieved')

    # 09.14
    def test_evidence_record(self):
        f = facts()
        a, b = goal.step(simple(), None, f), goal.step(simple(), None, copy.deepcopy(f))
        self.assertEqual(a['evidence']['id'], b['evidence']['id'])               # 同样输入，同一条证据
        self.assertNotEqual(a['evidence']['id'], goal.step(simple(), None, dict(f, snapshot='s1'))['evidence']['id'])
        for name in ('1-retreat', '3-lost'):
            for g, r in goal.step_all(specs(), {}, ex('bridge/facts-%s.json' % name)).items():
                self.assertEqual(goal.schema_errors('evidence.schema.json', r['evidence']), [], g)
        ev = a['evidence']
        self.assertEqual((ev['independent'], ev['provider'], ev['snapshot'], ev['inputs']['spec']),
                         (True, 'test', 's0', goal.digest(simple())))
        lay = layers.bundle(technical=layers.technical(ex('layers/receipt.json')))
        with_layers = goal.step(simple(), None, f, layers=lay)['evidence']
        self.assertEqual(with_layers['layers']['technical']['status'], 'pass')
        self.assertEqual(goal.schema_errors('evidence.schema.json', with_layers), [])

    def test_independent_of_the_proposer(self):
        """事实不能来自模型；验收入口没有接收模型结论的参数；多出来的自述字段不改变结果。"""
        with self.assertRaises(ValueError):
            goal.step(simple(), None, facts(provider='model:L1'))
        with self.assertRaises(ValueError):
            goal.step(simple(), None, dict(clock=dict(turn=1, sop=7)))
        claim = facts(claim='已达成', done=True, values=dict(done=True))
        self.assertEqual(goal.step(simple(), None, claim)['state']['status'], 'active')
        # 上级读到的下级状态由验收器填，事实提供方写的 goals 不算数
        sp = specs()
        f = dict(ex('bridge/facts-1-retreat.json'), goals={'T1B': dict(status='achieved')})
        self.assertEqual(goal.step_all(sp, {}, f)['P1']['state']['status'], 'active')

    def test_confirmation_only_fills_unknown(self):
        s = simple(criteria=[dict(id='out', condition=dict(event=dict(type='combat'))),
                             dict(id='soft', text='守军已无力反击', condition=dict(informal='守军已无力反击'))])
        r = goal.step(s, None, facts())
        self.assertEqual(r['state']['status'], 'awaiting')
        tok = goal.token(s, 'soft', 's0')
        yes = dict(soft=dict(verdict=MET, by='player', token=tok))
        self.assertEqual(goal.step(s, r['state'], facts(), yes)['state']['status'], 'achieved')
        for bad in (dict(verdict=MET, by='model', token=tok), dict(verdict=MET, by='player', token='old'),
                    dict(verdict='sure', by='player', token=tok)):
            out = goal.step(s, r['state'], facts(), dict(soft=bad))
            self.assertEqual((out['state']['status'], out['evidence']['stale_confirmations']), ('awaiting', ['soft']))
        # 盘面变了，旧确认失效
        self.assertEqual(goal.step(s, r['state'], facts(snapshot='s1'), yes)['state']['status'], 'awaiting')
        # 程序已能判定的条件，确认改不了
        over = dict(out=dict(verdict=MET, by='player', token=goal.token(s, 'out', 's0')))
        r = goal.step(s, None, facts(events=[]), over)
        self.assertEqual(r['state']['criteria']['out']['status'], UNMET)
        no = dict(soft=dict(verdict=UNMET, by='player', token=goal.token(s, 'soft', 'sE')))
        end = goal.step(s, None, facts(sop=8, point='end', snapshot='sE'), no)
        self.assertEqual(end['state']['status'], 'partial')


class LayersTest(unittest.TestCase):
    # 09.03
    def test_technical(self):
        r = ex('layers/receipt.json')
        ok = layers.technical(r, dict(start='demo-s2', batch_sha='0123456789abcdef'))
        self.assertEqual((ok['status'], ok['by']), ('pass', 'tool:test-replay'))
        self.assertEqual(layers.technical(r, dict(batch_sha='other'))['status'], 'fail')
        self.assertEqual(layers.technical(dict(r, verified=True))['status'], 'fail')     # 回执不能自称已核验
        self.assertEqual(layers.technical(dict(r, snapshot=''))['status'], 'fail')
        self.assertEqual(layers.technical(dict(r, events=['a', 'a']))['status'], 'fail')
        self.assertEqual(layers.technical(dict(status='unclear'))['status'], 'unknown')
        self.assertEqual(layers.technical(dict(status='rejected'))['status'], 'fail')

    # 09.04
    def test_rules(self):
        rs, acts = ex('layers/ruleset.json'), ex('layers/actions.json')
        before, after = ex('layers/before.json'), ex('layers/after.json')
        self.assertEqual(layers.rules(rs, acts, before, after)['status'], 'legal')
        over = layers.rules(rs, [dict(acts[0], mp_cost=7)], before, after)
        self.assertEqual((over['status'], [(v['rule'], v['cite']) for v in over['violations']]),
                         ('illegal', [('mp', '示例：移动力')]))
        self.assertEqual(over['violations'][0]['result']['evidence']['expected'], 6)
        wrong = layers.rules(rs, [dict(acts[0], side='Allied')], before, after)
        self.assertEqual([v['rule'] for v in wrong['violations']], ['actor'])
        # 规则集没覆盖的动作、缺事实、缺动作后快照：都不算合法
        other = layers.rules(rs, [dict(type='barrage', side='Axis')], before, after)
        self.assertEqual((other['status'], other['uncovered']),
                         ('undetermined', [dict(action=0, type='barrage', rules_applied=1)]))
        self.assertEqual(layers.rules(rs, acts, before)['status'], 'undetermined')
        blind = copy.deepcopy(before)
        del blind['units']['X1']['mp_left']
        self.assertEqual(layers.rules(rs, acts, blind, after)['status'], 'undetermined')
        core = json.loads((HERE / 'rules' / 'ocs-core.sample.json').read_text('utf8'))
        res = layers.rules(core, acts + [dict(type='pay', side='Axis', payer='D1', resource='T', amount=3)], before, after)
        self.assertEqual((res['status'], [v['rule'] for v in res['violations']]), ('illegal', ['pay-from-stock']))
        self.assertEqual(layers.rules(core, acts, before, after)['status'], 'undetermined')   # 示例规则集不声明覆盖

    # 09.05
    def test_effects(self):
        exp, before, after = ex('layers/expect.json'), ex('layers/before.json'), ex('layers/after.json')
        r = layers.effects(exp, before, after)
        self.assertEqual((r['status'], r['unexpected'], r['protected_changed']), ('achieved', [], []))
        self.assertEqual(layers.effects(exp, before, before)['status'], 'not_achieved')
        half = copy.deepcopy(after)
        half['units']['X1']['mp_left'] = 1
        self.assertEqual(layers.effects(exp, before, half)['status'], 'partial')
        side = copy.deepcopy(after)
        side['units']['A2']['steps'] = 1
        r = layers.effects(exp, before, side)
        self.assertEqual((r['status'], r['unexpected']),
                         ('achieved', [{'path': ['units', 'A2', 'steps'], 'from': 2, 'to': 1}]))
        spent = copy.deepcopy(after)
        spent['resources']['D1-reserve']['T'] = 1
        self.assertEqual(layers.effects(exp, before, spent)['status'], 'violated')
        gone = copy.deepcopy(after)
        del gone['units']['X1']['hex']
        self.assertEqual(layers.effects(exp, before, gone)['status'], 'unknown')
        # 动作前就是这个值，不算这次动作的效果
        same = layers.effects(dict(effects=[dict(id='a', path=['hexes', 'B20.25', 'control'], to='Axis')]), before, after)
        self.assertEqual((same['status'], same['effects'][0]['why']), ('not_achieved', '动作前已是该值，不是本次动作的效果'))
        cond = layers.effects(dict(effects=[dict(id='c', condition=dict(unit='X1', at='B21.26'))]), before, after)
        self.assertEqual(cond['status'], 'achieved')
        # 效果兑现不等于目标达成
        t = goal.step_all(specs(), {}, ex('bridge/facts-1-retreat.json'))['T1B']
        self.assertEqual(t['state']['status'], 'active')


class Temp(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(self.dir), True)

    def put(self, name, obj):
        p = self.dir / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(obj, ensure_ascii=False), 'utf8')
        return p

    def cli(self, *args, **kw):
        p = subprocess.run([sys.executable, '-B', str(HERE / 'cli.py')] + [str(a) for a in args],
                           input=kw.get('stdin', b''), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out = p.stdout.decode('utf8')
        return p.returncode, (json.loads(out) if out.strip() else None), p.stderr.decode('utf8')


class NotifyTest(Temp):
    """09.15 验收事件通知。"""

    def test_fields_match_scheduler(self):
        import scheduler
        for kind, allowed in notify.ALLOW.items():
            self.assertEqual(allowed, set(scheduler.ALLOW[kind]), kind)
        self.assertEqual(set(notify.RESOLVE), {'done', 'dropped', 'deferred', 'failed'})

    def test_fragments(self):
        s = simple()
        r = goal.step(s, None, facts(sop=8, point='end'))
        close = notify.to_scheduler('CLOSE', {'T': s}, {'T': r}, dict(unresolved=['bridge', 'other']))
        self.assertEqual(close, dict(status='ok', facts={'accept:T': 'partial'}, invalidate=['L2:1'],
                                     events=['accept:T:partial:' + r['evidence']['id']], resolve=dict(bridge='failed')))
        tool = notify.to_scheduler('TOOL', {'T': s}, {'T': r}, dict(item='bridge'))
        self.assertEqual((tool['status'], [d['id'] for d in tool['defects']]), ('fail', ['accept:T:clear:unmet']))
        self.assertEqual(notify.to_scheduler('TOOL', {'T': s}, {'T': r}, dict(item='zz'))['defects'][0]['id'],
                         'accept:unbound')
        ok = goal.step(s, None, moved(facts(), 'e', 'h7'))
        self.assertEqual(notify.to_scheduler('TOOL', {'T': s}, {'T': ok}, dict(item='bridge'))['status'], 'ok')
        # 状态没变就不再出事件，也不再触发重评
        again = goal.step(s, r['state'], facts(sop=9))
        quiet = notify.to_scheduler('SURVEY', {'T': s}, {'T': again})
        self.assertEqual(quiet, dict(status='ok', facts={'accept:T': 'partial'}))
        going = goal.step(s, None, facts())
        self.assertEqual(notify.to_scheduler('CLOSE', {'T': s}, {'T': going}, dict(unresolved=['bridge']))['resolve'],
                         dict(bridge='deferred'))
        merged = notify.merge(dict(status='ok', facts=dict(air=0), events=['T1.010']), close)
        self.assertEqual((merged['facts'], merged['events'][0], merged['status']),
                         ({'air': 0, 'accept:T': 'partial'}, 'T1.010', 'ok'))
        with self.assertRaises(ValueError):
            notify.to_scheduler('MODEL', {'T': s}, {'T': r})

    def test_dependency_events(self):
        sp = specs()
        res = goal.step_all(sp, {}, ex('bridge/facts-2-open.json'))
        res = goal.step_all(sp, {g: r['state'] for g, r in res.items()}, ex('bridge/facts-3-lost.json'))
        evs = notify.to_dependency(sp, res)
        got = [(e['type'], e['goal'], e.get('to') or e['note']) for e in evs]
        self.assertEqual(got, [('goal_status', 'P1', 'partial'), ('goal_status', 'T1B', 'partial'),
                               ('goal_note', 'T1B', 'hold_broken'), ('goal_note', 'T1B', 'criterion_missed')])
        t = evs[1]
        self.assertEqual((t['parents'], t['plans'], t['terminal'], t['open'], t['evidence']),
                         (['P1'], ['L2:1'], True, ['route-open'], res['T1B']['evidence']['id']))
        self.assertEqual(len({e['id'] for e in evs}), len(evs))

    # 与真实调度器联调 --------------------------------------------------
    def drive(self, s, script, until, limit=200):
        n = 0
        for _ in range(limit):
            ins = s.next()
            if until(ins):
                return ins
            kind = ins['kind']
            queue = script.get((kind, ins.get('focus') or ins.get('item'))) or script.get(kind)
            if queue:
                r = dict(queue.pop(0))
            elif kind in ('VALIDATE', 'SURVEY', 'CLOSE', 'TOOL'):
                r = dict(status='ok')
            elif kind == 'MODEL':
                n += 1
                r = dict(candidate=dict(n=n))
            elif kind == 'WAIT' and ins['choice'] == 'plan':
                r = dict(publish=True)
            else:
                raise AssertionError('没有脚本可答 ' + str(ins))
            r['id'] = ins['id']
            s.report(r)
        raise AssertionError('未到达预期指令')

    def scheduler(self, **kw):
        from scheduler import Scheduler
        s = Scheduler(self.dir / 'run.sqlite', tools=kw.pop('registry', None))
        self.addCleanup(s.db.close)
        cfg = dict(game='G', side='Axis', sides=['Axis', 'Allied'], permission='execute', directions=['D1'],
                   snapshot='s0', budget=dict(L1=5), clock=dict(turn=1, sop=7, first='Axis'), trust=['L3', 'L2'])
        cfg.update(kw)
        s.init(cfg)
        return s

    def acceptance_dir(self, f):
        self.put('acc/goals/T.json', simple(window=dict(deadline=dict(turn=1, sop=7))))
        self.put('acc/facts.json', f)
        return self.dir / 'acc'

    def test_scheduler_uses_check_tool_and_rejects_self_declared_done(self):
        """作为调度器的外部核算命令：模型自称完成，盘面上通路仍被阻断，拒收；事实变了才通过。"""
        acc = self.acceptance_dir(facts())
        s = self.scheduler(tools={'check:L1': [sys.executable, '-B', str(HERE / 'cli.py'), 'check', str(acc)]})
        item = dict(id='bridge', kind='task', level='L1', sop=[7, 8], chain=False, watch=['route'])
        script = {'SURVEY': [dict(status='ok', items=[item])],
                  ('MODEL', 'bridge'): [dict(candidate=dict(n='a'), done=True, input=dict(ok=True))]}
        ins = self.drive(s, script, lambda i: i['kind'] == 'MODEL' and i['focus'] == 'bridge'
                         and i['grounds'] != 'first')
        self.assertEqual(ins['grounds'], 'counterexample')
        self.assertEqual(s.s['items']['bridge']['status'] == 'done', False)
        self.assertEqual(s.s['items']['bridge']['evidence'], ['accept:T:clear:unmet'])
        q = [x for x in s.ledger.summary() if x['ident']['lineage'] == 'bridge'][0]
        att = s.ledger.history(key=q['key'])['attempts']
        self.assertEqual([(a['outcome'], a['note']) for a in att], [('rejected', 'checked_by:tool:acceptance')])
        self.put('acc/facts.json', moved(facts(), 'e', 'h7'))          # 敌军离开后，事实层给出新快照
        s.report(dict(id=ins['id'], candidate=dict(n='b'), done=True))
        self.assertEqual(s.s['items']['bridge']['status'], 'done')

    def test_close_fragment_is_accepted_by_scheduler(self):
        acc = self.acceptance_dir(facts())
        check = lambda payload: cli.check(acc, payload)
        s = self.scheduler(registry={'check:*': check})
        item = dict(id='bridge', kind='task', level='L1', sop=[7, 7], chain=False, watch=['route'])
        bad = dict(candidate=dict(by='ground'), done=True)
        script = {'SURVEY': [dict(status='ok', items=[item])], ('MODEL', 'bridge'): [dict(bad), dict(bad), dict(bad)]}
        close = self.drive(s, script, lambda i: i['kind'] == 'CLOSE')
        self.assertEqual(close['unresolved'], ['bridge'])
        self.assertEqual(s.s['plans']['L2:1']['status'], 'valid')
        out = cli.run_step(acc, facts(point='end'), 'CLOSE', close)
        frag = out['scheduler']
        self.assertEqual((frag['resolve'], frag['invalidate'], frag['facts']),
                         (dict(bridge='failed'), ['L2:1'], {'accept:T': 'partial'}))
        s.report(dict(frag, id=close['id']))
        self.assertEqual(s.s['items']['bridge']['status'], 'failed')
        self.assertEqual(s.s['facts']['accept:T'], 'partial')
        self.assertEqual(s.s['plans']['L2:1']['status'], 'stale')       # 上级计划被要求重评
        self.assertIn(frag['events'][0], s.s['plans']['L2:1']['evidence'])
        nxt = s.next()
        self.assertEqual((nxt['kind'], nxt.get('focus')), ('MODEL', 'L2:1'))

    def test_tool_instruction(self):
        acc = self.acceptance_dir(moved(facts(), 'e', 'h7'))
        s = self.scheduler()
        item = dict(id='bridge', kind='task', level='L1', sop=[7, 8], needs='tool')
        ins = self.drive(s, {'SURVEY': [dict(status='ok', items=[item])]}, lambda i: i['kind'] == 'TOOL')
        frag = cli.run_step(acc, None, 'TOOL', ins)['scheduler']
        s.report(dict(frag, id=ins['id']))
        self.assertEqual((s.s['items']['bridge']['status'], s.s['facts']['accept:T']), ('done', 'achieved'))


class CheckToolTest(Temp):
    def setUp(self):
        super().setUp()
        for g, s in specs().items():
            self.put('goals/%s.json' % g, s)
        self.put('facts.json', ex('bridge/facts-1-retreat.json'))

    def payload(self, target='bridge', snapshot='demo-s1', **report):
        return dict(instruction=dict(kind='MODEL', focus=target, question=dict(target=target, level='L1')),
                    report=report, snapshot=snapshot)

    def test_done_needs_facts(self):
        v = cli.check(self.dir, self.payload(done=True, input=dict(ok=True), proposal=dict(result='已打通')))
        self.assertEqual((v['ok'], [d['id'] for d in v['defects']], v['by']),
                         (False, ['accept:T1B:route-open:unmet'], 'tool:acceptance'))
        v = cli.check(self.dir, self.payload(done=True, snapshot='other'))
        self.assertEqual([d['id'] for d in v['defects']], ['accept:stale-facts'])
        v = cli.check(self.dir, self.payload(target='nobody', done=True))
        self.assertEqual([d['id'] for d in v['defects']], ['accept:unbound:nobody'])
        self.assertTrue(cli.check(self.dir, self.payload(target='nobody', done=True), allow_unbound=True)['ok'])
        self.assertTrue(cli.check(self.dir, self.payload(candidate=dict(n=1), batch=['x']))['ok'])
        self.assertFalse((self.dir / 'state').exists())                 # 核算不落盘
        (self.dir / 'facts.json').unlink()
        self.assertEqual(cli.check(self.dir, self.payload(done=True))['defects'][0]['id'], 'accept:no-facts')

    def test_proposed_child_spec_is_checked_against_parent(self):
        """09.02：L2 提案里给下级定验收条件，放宽上级条件的被拒。"""
        good = specs()['T1B']
        self.assertTrue(cli.check(self.dir, self.payload('L2:1', proposal=dict(acceptance=[good])))['ok'])
        weak = copy.deepcopy(good)
        weak['criteria'] = [c for c in weak['criteria'] if c['id'] != 'route-open']
        del weak['reopen']
        v = cli.check(self.dir, self.payload('L2:1', proposal=dict(acceptance=weak)))
        self.assertEqual((v['ok'], [d['text'] for d in v['defects']]), (False, ['T1B：缺少上级指定的验收项 route-open']))
        orphan = dict(good, parent='nowhere')
        v = cli.check(self.dir, self.payload('L2:1', proposal=dict(acceptance=[orphan, 'junk'])))
        self.assertFalse(v['ok'])
        self.assertIn('T1B：找不到上级目标 nowhere 的验收说明', [d['text'] for d in v['defects']])

    def test_stdin_stdout(self):
        code, out, err = self.cli('check', self.dir, stdin=json.dumps(self.payload(done=True)).encode('utf8'))
        self.assertEqual((code, out['ok'], out['defects'][0]['id']), (0, False, 'accept:T1B:route-open:unmet'))
        code, out, err = self.cli('check', self.dir, stdin=b'not json')
        self.assertEqual(code, 2)
        self.assertIn('错误', err)


class ConfirmTest(Temp):
    """09.16 非形式化目标的请示与复核。"""

    def setUp(self):
        super().setUp()
        self.spec = simple(criteria=[
            dict(id='out', text='守军撤出', condition=dict(event=dict(type='combat', result='retreat'))),
            dict(id='soft', text='守军已无力反击', condition=dict(all=[
                dict(unit='e', field='steps', op='<=', value=2), dict(informal='守军已无力反击')]))])
        self.res = goal.step(self.spec, None, facts())
        self.req = self.res['requests'][0]

    def test_request(self):
        a = cf.ask(self.req)
        self.assertEqual((a['criterion'], a['why'], a['to'], a['known'], a['missing']),
                         ('soft', 'informal', ['player'], ['fact:units/e/steps'], []))
        self.assertEqual([o['verdict'] for o in a['options']], [MET, UNMET, 'defer'])
        self.assertEqual(a['decide_by'], dict(turn=1, sop=8))
        self.assertEqual(a, ex('confirm/request.json'))

    def test_reply(self):
        ok = cf.accept_reply(self.req, ex('confirm/reply.ok.json'))
        self.assertEqual((ok['criterion'], ok['verdict'], ok['by']), ('soft', MET, 'player'))
        r = goal.step(self.spec, self.res['state'], facts(), cf.as_confirm([ok]))
        self.assertEqual((r['state']['status'], r['evidence']['confirmations'][0]['by']), ('achieved', 'player'))
        for name, why in (('reply.by-model', '无权'), ('reply.stale', '口令不符'), ('reply.vague', 'verdict 取'),
                          ('reply.defer-no-wake', 'defer 须写 wake')):
            with self.assertRaises(ValueError) as e:
                cf.accept_reply(self.req, ex('confirm/%s.json' % name))
            self.assertIn(why, str(e.exception), name)
        d = cf.accept_reply(self.req, dict(token=self.req['token'], verdict='defer', by='player', wake='对方下一次移动后'))
        self.assertEqual((d['deferred'], cf.as_confirm([d])), (True, {}))

    def test_review_memo(self):
        self.assertEqual(cf.check_review(self.req, ex('confirm/review.ok.json')), [])
        over = cf.check_review(self.req, ex('confirm/review.overreach.json'))
        self.assertEqual(over, ['越权：复核意见不能带 verdict、by，裁决归 player'])
        thin = cf.check_review(self.req, ex('confirm/review.no-evidence.json'))
        self.assertEqual(thin, ['不能引用方案提出者的自述：proposal:L1', '引用不在本次请示给出的证据里：fact:units/e/morale',
                                '证据不足：建议未达成却没有列出反面证据'])
        self.assertEqual(cf.check_review(self.req, dict(token=self.req['token'], recommend=MET)),
                         ['证据不足：建议达成却没有列出支持的证据'])
        fog = goal.step(simple(), None, moved(facts(complete=[]), 'e', 'h7'))['requests'][0]
        self.assertEqual(cf.check_review(fog, dict(token=fog['token'], recommend='insufficient')),
                         ['没有交代缺失的事实：fact:units/*'])

    def test_cli_round_trip(self):
        self.put('goals/T.json', self.spec)
        f = self.put('f.json', facts())
        code, out, _ = self.cli('step', self.dir, '--facts', f)
        self.assertEqual((code, out['goals']['T']['status'], out['evidence_written']), (0, 'awaiting', 1))
        self.assertEqual(out['requests'][0]['token'], self.req['token'])
        bad = self.put('bad.json', ex('confirm/reply.by-model.json'))
        self.assertEqual(self.cli('reply', self.dir, bad)[0], 2)
        memo = self.put('memo.json', ex('confirm/review.overreach.json'))
        self.assertEqual(self.cli('review', self.dir, memo)[0], 1)
        good = self.put('good.json', ex('confirm/reply.ok.json'))
        self.assertEqual(self.cli('reply', self.dir, good)[0], 0)
        code, out, _ = self.cli('step', self.dir)
        self.assertEqual((out['goals']['T']['status'], out['goals']['T']['verdict'], out['evidence_written']),
                         ('achieved', 'met', 1))
        code, out, _ = self.cli('step', self.dir)                      # 重复验收不重复记证据
        self.assertEqual((out['goals']['T']['status'], out['evidence_written']), ('achieved', 1))
        lines = (self.dir / 'evidence.jsonl').read_text('utf8').splitlines()
        self.assertEqual(len(lines), len({json.loads(x)['id'] for x in lines}))


class CliTest(Temp):
    def test_bridge_walkthrough(self):
        shutil.copytree(str(EX / 'bridge' / 'goals'), str(self.dir / 'goals'))
        seen = []
        for name in ('1-retreat', '2-open', '3-held'):
            code, out, err = self.cli('step', self.dir, '--facts', EX / 'bridge' / ('facts-%s.json' % name),
                                      '--kind', 'CLOSE')
            self.assertEqual(code, 0, err)
            seen.append((out['goals']['T1B']['status'], out['goals']['P1']['status']))
        self.assertEqual(seen, [('active', 'active'), ('holding', 'active'), ('achieved', 'achieved')])
        self.assertEqual(out['scheduler']['facts']['accept:T1B'], 'achieved')
        self.assertEqual(len((self.dir / 'evidence.jsonl').read_text('utf8').splitlines()), 12)
        cmd = self.put('cancel.json', dict(goal='S1', op='cancel', by='L1:x', at=dict(turn=1, sop=9), reason='x'))
        self.assertEqual(self.cli('command', self.dir, cmd)[0], 2)
        cmd = self.put('cancel.json', dict(goal='S1', op='cancel', by='player', at=dict(turn=1, sop=9), reason='改主攻方向'))
        code, out, _ = self.cli('command', self.dir, cmd)
        self.assertEqual((code, out['status']), (0, 'cancelled'))

    def test_other_commands(self):
        g = EX / 'bridge' / 'goals'
        self.assertEqual(self.cli('validate', g / 'T1B.json', '--parent', g / 'P1.json')[:2], (0, dict(ok=True, defects=[])))
        bad = self.put('bad.json', dict(specs()['T1B'], criteria=specs()['T1B']['criteria'][:1]))
        code, out, _ = self.cli('validate', bad, '--parent', g / 'P1.json')
        self.assertEqual((code, out['defects']), (1, ['reopen.watch 引用了不存在的验收项 route-open', '缺少上级指定的验收项 route-open']))
        cond = self.put('c.json', dict(control='B20.25', by='Axis'))
        self.assertEqual(self.cli('eval', cond, EX / 'bridge' / 'facts-1-retreat.json')[1]['status'], MET)
        L = EX / 'layers'
        self.assertEqual(self.cli('rules', L / 'ruleset.json', L / 'actions.json', L / 'before.json', L / 'after.json')[1]['status'], 'legal')
        self.assertEqual(self.cli('effects', L / 'expect.json', L / 'before.json', L / 'after.json')[1]['status'], 'achieved')
        self.assertEqual(self.cli('technical', L / 'receipt.json', '--start', 'demo-s2')[1]['status'], 'pass')
        draft = self.put('d.json', dict(id='T1B', level='L1', rev=1, title='t', criteria=[dict(id='z', condition=CLEAR)]))
        self.assertEqual(len(self.cli('inherit', g / 'P1.json', draft)[1]['criteria']), 3)


if __name__ == '__main__':
    unittest.main()
