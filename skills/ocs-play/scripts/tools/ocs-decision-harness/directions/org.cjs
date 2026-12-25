/* Headless editing of L4 goals, player intent, shared accounts, cross-direction transfers and
   reorganisation. The plan file is the one exported by the direction board.
   node org.cjs goals|accounts|scope plan.json                       read only, prints JSON
   node org.cjs <op> plan.json args.json new-plan.json               writes a new plan, prints the result
   ops: goal-edit, goal-move, intent, account, allot, request, rule, return, reorg, milestone
   Outputs are never overwritten. Nothing here touches VASSAL. A failed check exits 1 with the reason on stderr. */
const fs=require('node:fs'),path=require('node:path');
require(path.join(__dirname,'plan.js'));
const P=globalThis.Plans;
const read=f=>JSON.parse(fs.readFileSync(f,'utf8').replace(/^﻿/,''));
const VIEW={goals:P.goalOrder,accounts:P.accountView,scope:P.reviewScope};
const EDIT={
 'goal-edit':['调整 L4 的优先级、价值或期限',(p,a)=>P.editGoal(p,a.id,a.fields)],
 'goal-move':['L4 状态转换',(p,a)=>P.moveGoal(p,a.id,a.to,a)],
 intent:['更新玩家意图和硬约束',(p,a)=>{P.setIntent(p,a);return {intent:{preferences:a.preferences.length,constraints:a.constraints.length}}}],
 account:['新增共享账户',(p,a)=>{const x=P.account(a.kind,a.name,a.unit,a.total,{...(a.id?{id:a.id}:{}),hold:a.hold||0,...(a.arrives?{arrives:a.arrives}:{}),...(a.assets?{assets:a.assets}:{})});(p.accounts=p.accounts||[]).push(x);return {account:x.id}}],
 allot:['分配共享账户配额',(p,a)=>P.allot(p,a.account,a.direction,a.amount)],
 request:['提交跨方向调拨申请',(p,a)=>P.requestTransfer(p,a)],
 rule:['裁决调拨申请',(p,a)=>P.ruleTransfer(p,a.id,a)],
 return:['归还调拨',(p,a)=>P.returnTransfer(p,a.id)],
 reorg:['方向重组',(p,a)=>P.reorganize(p,a)],
 milestone:['登记里程碑核验结果',(p,a)=>P.markMilestone(p,a.direction,a.milestone,a.state,a.evidence)]};
function main([op,planFile,argFile,outFile]){
 P.check(planFile&&(VIEW[op]||EDIT[op]),'usage: node org.cjs '+[...Object.keys(VIEW),...Object.keys(EDIT)].join('|')+' plan.json [args.json new-plan.json]');
 const plan=P.validate(P.upgrade(read(planFile)));
 if(VIEW[op]){console.log(JSON.stringify(VIEW[op](plan),null,1));return}
 P.check(argFile&&outFile,op+' needs args.json and an output plan file');
 const [label,run]=EDIT[op],args=read(argFile);
 let result;
 const next=P.update(plan,label,p=>{result=run(p,args);return {change:result}});
 fs.writeFileSync(outFile,JSON.stringify(next,null,1),{flag:'wx'});
 console.log(JSON.stringify(result,null,1));
}
try{main(process.argv.slice(2))}catch(e){console.error(e.message);process.exitCode=1}
