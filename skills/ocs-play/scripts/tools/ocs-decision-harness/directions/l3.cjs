/* Headless L3 round for a model. The plan file is the one exported by the direction board.
   node l3.cjs demo    plan.json            write the bundled example plan (no L3 yet)
   node l3.cjs status  plan.json
   node l3.cjs scope   plan.json            which directions need review, and why
   node l3.cjs request plan.json request.json
   node l3.cjs submit  plan.json reply.json new-plan.json
   Outputs are never overwritten. Nothing here touches VASSAL. */
const fs=require('node:fs'),path=require('node:path');
require(path.join(__dirname,'plan.js'));
const P=globalThis.Plans;
const read=f=>JSON.parse(fs.readFileSync(f,'utf8').replace(/^\uFEFF/,''));
const write=(f,d)=>fs.writeFileSync(f,JSON.stringify(d,null,1),{flag:'wx'});
function main([op,planFile,a,b]){
 P.check(['demo','status','scope','request','submit'].includes(op)&&planFile,'usage: node l3.cjs demo|status|scope|request|submit plan.json [...]');
 if(op==='demo'){
  globalThis.window=globalThis;require(path.join(__dirname,'sample.js'));
  write(planFile,P.demo(globalThis.SNAPSHOT));console.log('plan →',planFile);return;
 }
 const plan=P.validate(P.upgrade(read(planFile)));
 if(op==='status'){
  const r=P.readiness(plan);
  console.log(JSON.stringify({ready:!r.problems.length,...r,
   directions:plan.directions.map(d=>({id:d.id,name:d.name,l3:d.l3||null,by:d.strategy?.by||null,stale:P.stale(plan,d),basis:P.basisKey(plan,d)}))},null,1));
 }else if(op==='scope'){
  console.log(JSON.stringify(P.reviewScope(plan),null,1));
 }else if(op==='request'){
  P.check(a,'request needs an output file');
  const req=P.brief(plan);
  write(a,{...req,review_scope:P.reviewScope(plan),reply_template:P.replyTemplate(plan,req)});
  console.log('request',req.token,req.directions.length,'directions →',a);
  for(const w of req.warnings)console.log('note',w);
 }else{
  P.check(a&&b,'submit needs reply.json and an output plan file');
  let result;
  const next=P.update(plan,'模型划定 L3 · '+plan.directions.length+' 个方向',p=>{result=P.assign(p,read(a));return {token:p.round.token,gaps:result.gaps}});
  write(b,next);
  for(const g of result.gaps)console.log(g.name,P.ROLES[g.role],'effort',g.effort,'now',g.share_now,'gap',g.gap);
  console.log('plan →',b);
 }
}
try{main(process.argv.slice(2))}catch(e){console.error(e.message);process.exitCode=1}
