import hashlib,json,os,subprocess,sys,tempfile,unittest,zipfile
from install import source,names,install
from pathlib import Path

S=source/'ocs-play/scripts'
H=S/'tools/ocs-decision-harness'
def read(f):return json.loads(f.read_text(encoding='utf8'))
def cli(script,*args,**kw):
    data=kw.get('data')
    cmd=[sys.executable,'-B',str(script)]+list(map(str,args))
    if data is not None:cmd.append('-')
    proc=subprocess.run(cmd,input=json.dumps(data).encode('utf8'),stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                        env=dict(os.environ,PYTHONIOENCODING='utf-8'))
    if kw.get('fail'):
        if proc.returncode!=2:raise AssertionError((proc.returncode,proc.stdout,proc.stderr))
        return json.loads(proc.stderr.decode('utf8'))
    if proc.returncode:raise AssertionError(proc.stderr.decode('utf8'))
    return json.loads(proc.stdout.decode('utf8'))

class Test(unittest.TestCase):
    def test_isolated_trial(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        sys.path.insert(0,str(S))
        self.addCleanup(sys.path.remove,str(S))
        import vsav,execute
        src=self.root/'source.vsav'
        src.write_bytes(b'synthetic save')
        order=self.root/'order.json'
        versions=dict(module=str(self.root/'m.vmod'),engine='mock')
        Path(versions['module']).write_bytes(b'mock module')
        profile=self.root/'map.json'
        profile.write_text('{}')
        order.write_text(json.dumps(dict(id='trial',sha256=execute.sha(src),authority=['Axis'],tasks=[dict(op='move')])))
        args=SimpleNamespace(vsav=src,output=self.r,profile=profile,order=order)
        replay=dict(status='MATCH',states=1,steps=1,sop=[7])
        def worker(cmd):
            if cmd[4]=='verify':return replay
            self.assertEqual(cmd[4],'resolve')
            self.assertEqual(cmd[5],src)
            payload=read(cmd[6])
            self.assertIs(payload['test'],True)
            self.r.mkdir()
            intent=dict(order=payload,profile_sha=execute.sha(profile))
            (self.r/'request.json').write_text(json.dumps(dict(request=dict(intent=intent,actions=[{}]))))
            for name in ('turn.vsav','turn.vlog'):(self.r/name).write_bytes(b'fixture')
            cp=dict(verification=replay,phase=7,module=execute.sha(versions['module']),
                    vsav=execute.sha(self.r/'turn.vsav'),vlog=execute.sha(self.r/'turn.vlog'),field=dict(test=True))
            (self.r/'checkpoint.json').write_text(json.dumps(cp))
            return dict(status='MATCH')
        with patch.object(execute,'call',side_effect=worker) as call, patch.object(vsav,'stage',return_value=dict(status='CHECKPOINT',remaining=[])):
            self.assertTrue(vsav.trial(args,versions)['simulated'])
            self.assertEqual(call.call_count,1)
            self.assertEqual(src.read_bytes(),b'synthetic save')
            self.assertNotIn('test',read(order))
            order.write_text(json.dumps(dict(read(order),setup_phase=7)))
            with self.assertRaises(ValueError):vsav.trial(args,versions)
            self.assertEqual(call.call_count,1)

    def test_version_policy(self):
        def archive(path,ver,engine):
            with zipfile.ZipFile(str(path),'w') as z:
                z.writestr('moduledata','<data><name>OCS - Case Blue &amp; GB II</name><version>'+ver+
                           '</version><VassalVersion>'+engine+'</VassalVersion></data>')
        def install_engine(label,version):
            folder=self.root/('VASSAL-'+label)
            (folder/'lib').mkdir(parents=True)
            (folder/'jre/bin').mkdir(parents=True)
            (folder/'jre/bin/java.exe').touch()
            with zipfile.ZipFile(str(folder/'lib/Vengine.jar'),'w') as z:
                z.writestr('META-INF/maven/org.vassalengine/vassal-app/pom.properties','version='+version)
            return folder
        src=self.root/'start.vsav'
        archive(src,'6.22.0','3.7.20')
        archive(self.root/'older.vmod','6.17','3.6.19')
        archive(self.root/'match.vmod','6.22.0','3.7.16')
        old=install_engine('3.7.16','3.7.12')
        args=[S/'vsav.py','check',src,self.root,self.root]
        self.assertEqual(cli(*args)['engine_version'],'3.7.12')
        self.assertEqual(cli(*args,'--download','manual')['status'],'WAIT')
        high=install_engine('high','3.8.4')
        closest=install_engine('closest','3.7.20')
        self.assertEqual([x['version'] for x in cli(*args)['engines']],['3.7.20','3.7.12','3.8.4'])
        engine=install_engine('other','3.7.16')
        ready=cli(*args)
        self.assertEqual(ready['status'],'READY')
        self.assertEqual(Path(ready['engine']),engine.resolve())
        self.assertEqual(Path(ready['module']).name,'match.vmod')
        self.assertEqual(cli(S/'vsav.py','check',src,self.root,old)['engine_version'],'3.7.16')
        self.assertEqual(cli(S/'vsav.py','check',src,self.root/'older.vmod',engine)['status'],'WAIT')
        archive(src,'6.17','3.7.20')
        self.assertEqual(cli(*args)['mismatches'],['module'])
        self.assertEqual(cli(*args)['status'],'READY')
        archive(self.root/'duplicate.vmod','6.22.0','3.7.16')
        self.assertEqual(cli(*args)['status'],'WAIT')
        cli(S/'vsav.py','trial',src,self.root,old,'--output',self.r,fail=True)
        self.assertFalse(self.r.exists())
    def test_engine_failover(self):
        from unittest.mock import patch
        sys.path.insert(0,str(H/'vassal'))
        self.addCleanup(sys.path.remove,str(H/'vassal'))
        import native, isolated, turn
        runner=isolated if os.name=='nt' else subprocess
        launch=isolated.LaunchError if os.name=='nt' else FileNotFoundError
        def result(code,log=b''):
            return subprocess.CompletedProcess([],code,stdout=log)
        def run(exe='java.exe'):
            return turn.attempt(['first','second'],lambda e:native.process([exe],self.root))
        for failure,kind in [(launch('cannot launch'),'launch'),
                             (result(1,b'JVM aborted'),'exit'),
                             (subprocess.TimeoutExpired(['java.exe'],120),'timeout')]:
            with self.subTest(kind=kind),patch.object(runner,'run',side_effect=[failure,result(0)]) as worker:
                _,engine,failures=run()
                self.assertEqual((engine,worker.call_count,failures[0]['kind']),('second',2,kind))
        with patch.object(runner,'run',return_value=result(0,b'Version Mismatch\nException in thread "AWT"')) as worker:
            self.assertEqual(run(),(None,'first',[]))
            self.assertEqual(worker.call_count,1)
        with patch.object(runner,'run',return_value=result(65,b'bad order\nOCS_TASK_ERROR\n')) as worker:
            with self.assertRaisesRegex(ValueError,'Turn execution failed'):run()
            self.assertEqual(worker.call_count,1)
        for error in (FileNotFoundError('javac'),result(1,b'compile error'),subprocess.TimeoutExpired(['javac'],240)):
            with patch.object(subprocess,'run',side_effect=[error]) as compiler:
                with self.assertRaises((ValueError,FileNotFoundError)):run('javac')
                self.assertEqual(compiler.call_count,1)
        for error in (FileNotFoundError('states'),RuntimeError('worker exit not confirmed')):
            def failed_operation(engine):
                self.assertEqual(engine,'first')
                raise error
            with self.assertRaises(type(error)):
                turn.attempt(['first','second'],failed_operation)

    def test_replay_mismatch_stops_publication(self):
        from unittest.mock import patch,Mock
        sys.path.insert(0,str(H/'vassal'))
        self.addCleanup(sys.path.remove,str(H/'vassal'))
        import native,turn
        src=self.root/'start.vsav'
        mod=self.root/'m.vmod'
        src.write_bytes(b'original')
        mod.write_bytes(b'module')
        tracker=['TRACKER','0|7']
        saved=([tracker],{b'unit':b'A'})
        replay=['REPLAY','1','0|7;']
        plan=Mock(instructions=[],messages=[],phases=[7])
        for i,(played,reason) in enumerate([
            (([replay,['TRACKER','0|8']],saved[1]),'SoP differs'),
            (([tracker],saved[1]),'step count'),
            (([replay,tracker],{b'unit':b'B'}),'state differences')]):
            out=self.root/str(i)
            with self.subTest(reason=reason),patch.object(native.segment,'read',return_value=(0,[])), \
                    patch.object(turn,'Board'),patch.object(turn,'Plan',return_value=plan), \
                    patch.object(native,'catalog'),patch.object(native,'publish_logs'), \
                    patch.object(native,'call',side_effect=[([],[]),saved,played]) as worker:
                with self.assertRaisesRegex(native.VerificationError,reason):
                    turn.run(src,dict(sha256=native.sha(src),actions=[]),out,mod,'first',['second'])
                self.assertEqual([c[0][0] for c in worker.call_args_list],['first']*3)
                self.assertFalse(out.exists())
                self.assertTrue((self.root/(str(i)+'.journal')/'request.json').exists())
                self.assertEqual(src.read_bytes(),b'original')

    def test_segment_boundaries(self):
        from types import SimpleNamespace
        sys.path.insert(0,str(H/'vassal'))
        self.addCleanup(sys.path.remove,str(H/'vassal'))
        from staging import classify,air_boundary
        from turn import attempt
        import native
        u=dict(kind='ground',id='A',dg=False,oos=False,mobility='leg',state={'fueled':True})
        field=SimpleNamespace(actor='Axis',auth=['Axis'],stats=lambda k:u,tiles={'B1'},index={},
                              zoc=lambda *args:[],s={})
        move=dict(op='move',units=['a'],target='B1',path=['B1'])
        self.assertIsNone(classify(field,move))
        field.zoc=lambda *args:['enemy']
        self.assertIsNone(classify(field,move))
        u['mobility']='truck'
        self.assertEqual(classify(field,move),'effective_ezoc')
        field.index={'B1':['b']}
        self.assertEqual(classify(field,move),'occupied_or_marker')
        self.assertEqual(classify(field,dict(op='overrun')),'interaction_or_roll')
        space={'patrol':['fighter'],'no_check_transit':['transit']}
        self.assertIsNone(air_boundary(space,'transit'))
        self.assertTrue(air_boundary(space,'bombing'))
        self.assertTrue(air_boundary(None,'transit'))
        def fail_once(engine):
            if engine=='higher':raise native.EngineFailure('incompatible')
            return 'ok'
        result,selected,errors=attempt(['higher','lower'],fail_once)
        self.assertEqual((result,selected,len(errors)),('ok','lower',1))
        with self.assertRaises(ValueError):attempt(['higher'],fail_once)
    def setUp(self):
        # The scheduler and worker run as separate CLIs and each imports its own ledger.py.
        from unittest.mock import patch
        for isolate in (patch.dict(sys.modules),patch.object(sys,'path',list(sys.path))):
            isolate.start()
            self.addCleanup(isolate.stop)
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.r=self.root/'case'
    def do(self,op,**kw):
        return cli(S/'ocs.py',op,self.r,**kw)
    def start(self,**fields):
        cfg=read(S/'example.json')
        cfg.update(fields)
        self.i=self.do('start',data=cfg)['instruction']
        self.assertEqual(self.i['kind'],'SURVEY')
        self.i=self.do('survey',data=dict(id=self.i['id'],basis=['frozen']))['instruction']
    def reply(self,**fields):
        response=dict(id=self.i['id'],proposal=dict(objective='O',success='S',deadline='T1'),evidence=['case'])
        response.update(fields)
        out=self.do('submit',data=response)
        self.i=out['instruction']
        return out
    def test_semantic_review(self):
        self.start()
        for _ in range(3):self.reply()
        self.reply(children=[dict(id='a',objective='夺取 B20.25 桥头堡'),
                             dict(id='b',objective='capture bridgehead B20.25')])
        plan=dict(objective='攻占桥头',success='control',deadline='T1')
        self.reply(proposal=plan,children=[dict(id='z1',objective='check route')])
        self.assertEqual(self.i['focus'],'b')
        review=self.i['cache_review']
        vote=dict(token=review['token'],verdict='reuse',reason='Same crossing, resources and deadline')
        r=dict(id=self.i['id'],evidence=['current'],children=[dict(id='z2',objective='check supply')])
        self.do('submit',data=dict(r,cache_review=dict(vote,token='stale')),fail=True)
        self.do('submit',data=dict(r,cache_review=vote,children=[]),fail=True)
        self.assertEqual(self.do('run')['instruction'],self.i)
        out=self.do('submit',data=dict(r,cache_review=vote))
        self.assertEqual(out['plans']['b']['proposal'],plan)
        self.assertEqual(self.do('review')['cache'],dict(offered=1,reuse=1,revise=0,reject=0))

    def test_workflow(self):
        self.start()
        for level in ('L4','ORG','L3'):
            self.assertEqual(self.i['level'],level)
            self.reply()
        self.assertEqual(self.i['level'],'L2')
        self.reply(children=[dict(id='bridge',objective='suppress')])
        self.assertEqual(self.i['level'],'L1')
        gap=dict(event='G1',threatens=['L2:1'],gap='1T',needs='reallocate',tried=['detour'],waiting_cost='late',evidence=['receipt'])
        out=self.do('submit',data=dict(id=self.i['id'],escalate=gap))
        self.assertEqual(out['escalations'],[gap])
        self.i=out['instruction']
        self.assertEqual(self.i['level'],'L2')
        self.reply()
        self.assertEqual(self.i['level'],'L1')
        self.reply(children=[dict(id='attack',objective='DG')])
        self.assertEqual(self.i['level'],'L0')
        before=self.do('review')
        self.do('submit',data=dict(id=self.i['id'],check={'ok':True},done=True),fail=True)
        self.do('submit',data=dict(id=self.i['id'],proposal={'objective':'O','success':'S','deadline':'T1'},evidence=['x']),fail=True)
        self.assertEqual(before,self.do('review'))
        self.reply(tasks=[dict(op='hip_shoot',target='B20.25')])
        self.assertEqual(self.i['by'],'player')
        self.assertEqual(self.do('run')['instruction'],self.i)
        cli(S/'execute.py','commit',self.r,'x','y','z',fail=True)
        self.assertFalse((self.r/'batches').exists())
    def test_response(self):
        from types import SimpleNamespace
        from unittest.mock import patch,Mock
        sys.path.insert(0,str(S))
        import ocs,execute
        src=self.root/'turn.vsav'
        mod=self.root/'game.vmod'
        profile=self.root/'profile.json'
        for f in (src,mod,profile):f.write_bytes(f.name.encode())
        pending=dict(actor='Allied',side='Allied',choice='intercept',key='intercept',
                     combat='air1',choices=['pass','u1'],target='B1')
        cp=dict(vsav=ocs.sha(src),module=ocs.sha(mod),phase=7,pending=pending)
        previous=self.root/'checkpoint.json'
        previous.write_text(json.dumps(cp))
        # Synthetic scheduler state with an Allied response in the Axis movement phase.
        self.r.mkdir()
        cfg=dict(read(S/'example.json'),side='Allied',permission='execute',delegated=['intercept'],
                 snapshot=cp['vsav'],pending=pending,links=dict(work=str(self.root/'work')))
        sch=ocs.scheduler.Scheduler(self.r/'loop.sqlite')
        sch.init(cfg)
        sch.db.close()
        sch.ledger.db.close()
        out=self.do('run')
        self.assertEqual((out['skill'],out['pending']),('ocs-response',pending))
        reply=dict(id=out['instruction']['id'],proposal='pass',evidence=['protect rail fighters'])
        for bad in [dict(proposal='u2'),dict(tasks=[dict(op='move')]),dict(id='old')]:
            self.do('submit',data=dict(reply,**bad),fail=True)
        out=self.do('submit',data=reply)
        self.assertEqual((out['skill'],out['instruction']['mode']),('ocs-response','resume'))
        self.do('submit',data=reply,fail=True)
        sch=ocs.session(self.r)
        self.addCleanup(sch.db.close)
        sch.s['links']['memory']='synthetic'
        sch.s['facts']['memory.seq']=1
        memory=dict(viewer='Allied',simulation_only=False,seq=1,library='rules',checkpoint=cp,
                    snapshot=cp['vsav'],records={'campaign':dict(kind='campaign',until=None,
                    data=dict(side_permissions={'Allied':'execute'}))})
        store,context,rules=Mock(),Mock(),Mock()
        store.get.return_value=memory
        context.issues.return_value=[]
        context.stamp.return_value=dict(library='rules')
        rules.stale.return_value=False
        args=SimpleNamespace(op='preview',folder=self.r,vsav=src,module=mod,profile=profile,
                             engine='mock',version_exception=None,download='local')
        batch=Mock()
        with patch.object(execute.wire,'mem',return_value=(store,context,rules,batch)), \
                patch.object(execute,'match',return_value=dict(status='READY',module=str(mod),engine='mock')):
            preview=execute.commit(args,sch)
            ticket=preview['ticket']
            self.assertEqual(ticket['order']['authority'],['Allied'])
            self.assertEqual(ticket['order']['answer'],'pass')
            self.assertNotIn('tasks',ticket['order'])
            previous.write_text(json.dumps(dict(cp,pending=None)))
            with self.assertRaisesRegex(ValueError,'checkpoint changed'):execute.commit(args,sch)
            self.assertFalse((self.r/'batches').exists())
            previous.write_text(json.dumps(cp))
            args.op,args.source,args.token='commit','test approval',preview['approval_token']
            def worker(cmd):
                self.assertEqual(cmd[4:6],['resolve',src])
                order=read(cmd[6])
                self.assertEqual(order,ticket['order'])
                folder=cmd[7]
                folder.mkdir()
                intent=dict(order=order,profile_sha=ocs.sha(profile))
                req=dict(sha256=cp['vsav'],intent=intent,actions=[dict(action='resume',event='air1_resume')])
                (folder/'request.json').write_text(json.dumps(dict(module=cp['module'],request=req)))
                for name in ('turn.vsav','turn.vlog'):(folder/name).write_bytes(b'after answer')
                end=dict(cp,vsav=ocs.sha(folder/'turn.vsav'),vlog=ocs.sha(folder/'turn.vlog'),pending=None,
                         verification=dict(status='MATCH',states=1,steps=1,sop=[7]))
                (folder/'checkpoint.json').write_text(json.dumps(end))
            def sync(path,folder,seq):
                end=read(folder/'checkpoint.json')
                memory.update(seq=seq+1,checkpoint=end,snapshot=end['vsav'])
                return memory
            batch.sync.side_effect=sync
            with patch.object(execute,'call',side_effect=worker) as tool:
                receipt=execute.commit(args,sch)
                self.assertEqual(tool.call_count,1)
                self.assertEqual(receipt['verified']['status'],'MATCH')
                self.assertIsNone(sch.s['pending'])
                self.assertIsNone(sch.s['answer'])
                self.assertEqual(src.read_bytes(),b'turn.vsav')

    def test_wait_handback(self):
        from unittest.mock import Mock,patch
        sys.path.insert(0,str(S))
        import ocs
        old=dict(actor='Allied',choice='intercept',choices=['pass','I16'])
        new=dict(actor='Axis',choice='pair_1',choices=['He111','Bf109'])
        ins=dict(id='5-WAIT',kind='WAIT',to='Allied',choice='intercept',pending=old,
                 snapshot='a',clock=dict(sop=8,first='Axis'))
        sch=Mock()
        sch.s=dict(open=ins,side='Axis',sides=['Axis','Allied'],snapshot='a',links=dict(memory='db'),
                   facts={'memory.seq':2},pending=old)
        prior=dict(snapshot='a',checkpoint=dict(module='mod',pending=old),batches=[])
        receipt=dict(root=str(self.root),start='a')
        cp=dict(vsav='b',pending=new,module='mod',first='Axis',phase=8)
        current=dict(seq=3,viewer='Axis',snapshot='b',checkpoint=cp,batches=[receipt])
        order=dict(sha256='a',authority=['Allied'],answer='I16')
        req=dict(intent=dict(order=order),actions=[dict(action='resume',pending=old,event='e1',decision=dict(answer='I16'))])
        store,context,batch=Mock(),Mock(),Mock()
        store.get.side_effect=lambda db,seq=None:prior if seq else current
        context.issues.return_value=[]
        batch.inspect_batch.return_value=(cp,req,receipt)
        with patch.object(ocs.wire,'mem',return_value=(store,context,None,batch)):
            current['seq']=2
            ocs.resume_handback(sch)
            current['seq']=3
            for target,key,bad in [(order,'authority',['Axis']),(order,'answer','pass'),
                                   (receipt,'start','wrong'),(cp,'phase',9)]:
                with patch.dict(target,{key:bad}),self.assertRaises(ValueError):
                    ocs.resume_handback(sch)
            sch.report.assert_not_called()
            ocs.resume_handback(sch)
            sch.report.assert_called_once_with(dict(id='5-WAIT',returned=True,snapshot='b',
                                               pending=new,facts={'memory.seq':3},events=['e1']))

    def test_module_side_alias(self):
        from unittest.mock import patch,Mock
        sys.path.insert(0,str(H/'memory'))
        sys.path.insert(0,str(H/'vassal'))
        import batch,board,native
        b=Mock(phase=8)
        b.g={'a':'sides:Allies:Solo','b':'sides:Axis:Solo','c':'sides:Allied:Solo'}
        b.units={k:dict(name=k,position=['Main Map',10,10],hex='B48.13',state={}) for k in b.g}
        with patch.object(board,'Board',return_value=b),patch.object(native.segment,'read',return_value=(0,[])):
            for side,want in [('Axis',{'b'}),('Allied',{'a','c'})]:
                self.assertEqual({x['asset_id'] for x in batch.board('save',side)[1]},want)

    def test_response_authority(self):
        p=dict(actor='Allied',choice='waive',choices=[True,False])
        cfg=dict(read(S/'example.json'),pending=p)
        wait=self.do('start',data=cfg)
        self.assertNotIn('skill',wait)
        self.assertEqual(wait['instruction']['to'],'Allied')
        self.do('confirm',data=dict(id=wait['instruction']['id'],source='test',decision=False),fail=True)
        self.r=self.root/'ally'
        out=self.do('start',data=dict(cfg,side='Allied'))
        self.assertEqual((out['skill'],out['instruction']['to']),('ocs-response','player'))
        answer=dict(id=out['instruction']['id'],source='test',decision=False)
        self.do('confirm',data=dict(answer,decision=0),fail=True)
        result=self.do('confirm',data=answer)
        self.assertIs(result['instruction']['answer']['decision'],False)
        self.assertEqual(result['instruction']['by'],'player')

    def test_wait(self):
        self.start(authors={})
        self.assertEqual(self.i['kind'],'WAIT')
        self.do('submit',data=dict(id=self.i['id'],publish=True),fail=True)
        self.do('confirm',data=dict(id='stale',source='test',publish={'a':1}),fail=True)
        out=self.do('confirm',data=dict(id=self.i['id'],source='unit test',publish={'a':1}))
        self.assertEqual(out['instruction']['key'],'ORG')
    def test_round_stop(self):
        self.start()
        for _ in range(4):self.reply()
        self.assertEqual(self.i['kind'],'CLOSE')
        out=self.do('survey',data=dict(id=self.i['id'],basis=['test'],assessment={'dg':False}))
        self.assertEqual(out['instruction']['kind'],'STOP')
        self.assertEqual(self.do('review')['assessments'],[{'dg':False}])
    def test_frames(self):
        first=cli(S/'practice.py','new',self.r)
        self.assertEqual(first['mode'],'strategy')
        r=read(Path(first['frame'])/'template.json')
        for gid in r['scores']:r['scores'][gid]=dict(p=.8 if gid=='prep' else .1,why='test')
        r.update(choose='prep',reason='test')
        cur=cli(S/'practice.py','submit',self.r,data=r)
        cli(S/'practice.py','submit',self.r,data=r,fail=True)
        for _ in range(4):
            if cur['mode']!='tactics':break
            r=read(Path(cur['frame'])/'template.json')
            for options in r['ratings'].values():
                for option in options.values():
                    option.update(mass=1/len(options),reason='test')
                    for k in option['help']:option['help'][k]=.8
            cur=cli(S/'practice.py','submit',self.r,data=r)
        self.assertEqual(cur['mode'],'observe')
        out=cli(S/'practice.py','sample',self.r,cur['token'])
        self.assertEqual(out['mode'],'strategy')
        cli(S/'practice.py','sample',self.r,cur['token'],fail=True)
    def test_learn(self):
        out=cli(S/'practice.py','train',self.r)
        self.assertEqual(out['held_out'],100)
        self.assertEqual(len(read(self.r/'pairs.json')),100)
        self.assertTrue(read(self.r/'experiment.json')['policy'])
        cli(S/'practice.py','train',self.root/'repeated','--prior',self.r/'experiment.json',fail=True)
    def test_kit(self):
        self.assertIn('ocs-response',names)
        manifest=read(S/'tools/manifest.json')
        for key,sha in manifest.items():self.assertEqual(hashlib.sha256((S/'tools'/key).read_bytes()).hexdigest(),sha)
        for name in names:
            doc=(source/name/'SKILL.md').read_text(encoding='utf8')
            self.assertTrue(doc.startswith('---\nname: '+name+'\ndescription: '))
        install(self.root)
        install(self.root)
        path=self.root/'.agents/skills/ocs-play'
        results=cli(path/'scripts/tools/ocs-decision-harness/vassal/turn.py','probability',H/'analysis_tools/examples.json')
        self.assertEqual(len(results),6)
        (path/'SKILL.md').write_text('custom')
        with self.assertRaises(ValueError):install(self.root)
if __name__=='__main__':unittest.main()
