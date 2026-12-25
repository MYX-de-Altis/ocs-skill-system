"""Standalone ConfirmTest from the OCS harness for the skill's confirmation protocol."""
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


if __name__ == '__main__':
    unittest.main()
