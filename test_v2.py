"""Offline packaging and host loop checks. No VASSAL, game data or model required."""
import sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from test_system import S, cli
sys.path.insert(0,str(S))
import play

class BundledTools(unittest.TestCase):
    def test_documented_tool_paths(self):
        import re
        h = S / 'tools' / 'ocs-decision-harness'
        for doc in S.parents[1].glob('ocs-*/**/*.md'):
            if S in doc.parents:
                continue
            for ref in re.findall(r'\bH/([a-zA-Z0-9_./-]+)', doc.read_text('utf8')):
                self.assertTrue((h / ref).exists(), '{} refers to missing {}'.format(doc, ref))

    def test_summary_example(self):
        model = S / 'tools' / 'ocs-decision-harness' / 'model'
        ex = model / 'examples'
        result = cli(model / 'cli.py', 'summary', ex / 'request-L1-followup.json',
                     '--attempts', ex / 'attempts.json', '--check', ex / 'summary-ok.json')
        self.assertTrue(result['ok'], result)

class Bundle(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        self.r=self.base/'private'
        self.v=self.base/'source.vsav'
        self.v.write_bytes(b'fake save for index test')
        self.n=self.base/'note.txt'
        self.n.write_text('secret'*10000,encoding='utf8')
        self.c=self.base/'init.json'

    def prepare(self,side='Axis',count=2,goals=None):
        play.write(self.c,dict(game='tiny',side=side,clock=dict(turn=1,first='Axis'),
            goals=goals or [],intent='guard',facts={'supply':8},authors={'L4':'model','ORG':'model'},stop={'turn':1,'sop':7}))
        snap=dict(source={'sha256':play.sha(self.v)},pack={},module={},clock={'phase':7},
            unknown={'masked':0},pieces=[dict(id=str(i),name='large-detail-'+str(i),side=side,
            category='ground',hex='B1.'+str(i),map='Main Map',visibility='visible') for i in range(count)])
        with patch.object(play.reader,'read_save',return_value=snap) as scan:
            out=play.main(play.parser().parse_args(['pack',str(self.r),str(self.v),str(self.c),'--note',str(self.n)]))
            scan.assert_called_once()
        self.assertEqual((out['status'],out['pieces']),('PACKED',count))
        self.assertFalse((self.r/'run').exists())
        self.v.unlink()
        self.n.unlink()
        return out

    def call(self,op,*args,**kw):
        return cli(S/'play.py',op,self.r,*args,**kw)

    def test_pack_and_page(self):
        out=self.prepare(count=4357)
        self.assertEqual(out,self.call('brief'))
        self.assertLess(len(play.enc(out)),900)
        self.assertNotIn('secret',play.enc(out))
        self.assertNotIn('large-detail',play.enc(out))
        self.assertEqual(self.call('tool','board',data={'hex':'B1.13'})['matched'],1)
        play.write(self.base/'note.json',{'id':'note1'})
        self.assertEqual(self.call('tool','note',self.base/'note.json','--size','7')['part'],'secrets')
        self.call('tool','board',data={'limit':21,'side':'Axis'},fail=True)
        self.call('next',fail=True)
        self.call('pack',self.r/'start.vsav',self.c,fail=True)
        (self.r/'start.vsav').write_bytes(b'bad')
        self.call('begin',fail=True)
        self.assertFalse((self.r/'run').exists())

    def test_levels_and_resume(self):
        self.prepare()
        i=self.call('begin')['instruction']
        self.assertEqual(i['kind'],'SURVEY')
        self.call('begin',fail=True)
        self.call('pause')
        self.assertEqual(self.call('next')['status'],'PAUSED')
        self.assertEqual(self.call('resume')['instruction'],i)
        out=self.call('send',data=dict(id=i['id'],basis=['synthetic fixture']))
        self.call('send',data=dict(id=i['id'],basis=['stale']),fail=True)
        for role in ('L4','ORG','L3','L2','L1','L0'):
            i=out['instruction']
            self.assertEqual(i['level'],role)
            self.assertEqual(out['skill'],'ocs-tactics' if role in ('L1','L0') else 'ocs-strategy')
            reply=dict(id=i['id'],proposal=dict(objective='O',success='S',deadline='T1'),evidence=['fixture'])
            if role=='ORG':
                self.call('send',data=reply,fail=True)
                reply['proposal']['directions']=['center']
            if role in ('L2','L1'):reply['children']=[dict(id=role+'task',objective='test')]
            if role=='L0':reply['tasks']=[dict(op='hip_shoot',target='B20.25')]
            out=self.call('send',data=reply)
        self.assertEqual(out['next'],'HOLD_PLAN_ONLY')
        self.assertEqual(self.call('next')['instruction'],out['instruction'])
        self.call('preview',fail=True)
        self.assertFalse((self.r/'run/batches').exists())

    def test_opponent_passive(self):
        self.prepare('Allied')
        out=self.call('begin')
        self.assertEqual(out['next'],'WAIT_HANDOFF')
        self.assertEqual(out['instruction']['choice'],'segment')
        self.assertTrue(self.call('next','--wait','1')['unchanged'])
        self.assertNotIn('moves',self.call('tool','list'))
        self.call('receive',self.base,fail=True)
        self.call('send',data=dict(id=out['instruction']['id'],source='bogus',decision='pass'),fail=True)
        self.assertEqual(out,self.call('next'))

    def goal_case(self,target,bind=True):
        spec=dict(id='G',level='L1',rev=1,title='Guard',parent='P',issued_by='L2:1',
                  criteria=[dict(id='at',text='on station',condition={'unit':'1','at':target})],
                  window=dict(deadline=dict(turn=1,sop=7)),bind=dict(item='guard',invalidate=['L2:1']))
        sub=dict(id='sub',level='L0',rev=1,title='Verify station',parent='G',
                 criteria=[dict(id='at',text='observed',condition={'unit':'1','at':'B1.1'})],
                 bind=dict(item='verify'))
        self.prepare(goals=[spec,sub])
        i=self.call('begin')['instruction']
        i=self.call('send',data=dict(id=i['id'],basis=['index']))['instruction']
        for level in ('L4','ORG','L3','L2'):
            self.assertEqual(i['level'],level)
            r=dict(id=i['id'],proposal=dict(objective='guard',success='on station',deadline='T1'),evidence=['index'])
            if level=='ORG':r['proposal']['directions']=['center']
            if level=='L2' and bind:r['children']=[dict(id='guard',objective='stay on station')]
            i=self.call('send',data=r)['instruction']
        return i

    def test_achieved_bypasses_model(self):
        i=self.goal_case('B1.1')
        self.assertEqual(i['kind'],'CLOSE')
        result=self.call('tool','acceptance')['G']
        self.assertEqual(result['status'],'achieved')
        ev=self.call('tool','acceptance',data={'evidence':result['evidence']})
        self.assertEqual(ev['id'],result['evidence'])
        self.assertEqual(self.call('next')['instruction'],i)
        self.call('send',data=dict(id=i['id'],basis=['fake'],facts={'accept:G':'failed'}),fail=True)
        out=self.call('send',data=dict(id=i['id'],basis=['end'],resolve={}))
        self.assertEqual(out['instruction']['kind'],'STOP')

    def test_unmet_routes_to_model(self):
        i=self.goal_case('B1.2')
        self.assertEqual((i['kind'],i['level'],i['focus']),('MODEL','L1','guard'))
        self.assertNotEqual(self.call('tool','acceptance')['G']['status'],'achieved')
        self.call('send',data=dict(id=i['id'],check={'ok':True},done=True),fail=True)
        self.assertEqual(self.call('next')['instruction'],i)
        child=dict(id=i['id'],proposal=dict(objective='check',success='at',deadline='T1'),
                   evidence=['index'],children=[dict(id='verify',objective='verify')])
        close=self.call('send',data=child)['instruction']
        self.assertEqual(close['unresolved'],['guard'])
        self.call('send',data=dict(id=close['id'],basis=['fake'],resolve={'guard':'done'}),fail=True)
        self.assertEqual(self.call('next')['instruction'],close)
        out=self.call('send',data=dict(id=close['id'],basis=['end']))['instruction']
        self.assertEqual(out['focus'],'L2:1')

    def test_deadline_replans_parent(self):
        i=self.goal_case('B1.2',bind=False)
        self.assertEqual(i['kind'],'CLOSE')
        new=self.call('send',data=dict(id=i['id'],basis=['end'],resolve={}))['instruction']
        self.assertEqual((new['kind'],new['focus']),('MODEL','L2:1'))
        self.assertTrue(any(e.startswith('accept:G:') for e in new['new_evidence']))

    def test_scoped_tools(self):
        self.prepare()
        self.assertEqual(self.call('tool','facts',data={'key':'supply'}),8)
        self.call('tool','context',fail=True)
        self.call('tool','stats',fail=True)
        original=self.call('begin')
        self.assertIn('state',self.call('tool','review'))
        self.assertEqual(self.call('tool','stats',data={'only':'autonomy'})['permission'],'plan_only')
        self.assertEqual(self.call('next'),original)

if __name__=='__main__':unittest.main()
