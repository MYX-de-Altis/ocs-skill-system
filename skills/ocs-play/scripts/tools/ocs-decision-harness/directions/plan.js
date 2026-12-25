/* Planning data only. Coordinates always refer to Main Map, including the 100px margin.
   Order of work: L4 goals and directions are drawn first, then brief() describes each
   direction and assign() accepts one L3 per direction. Nothing here moves a counter. */
(function(root){
'use strict';
const VERSION='ocs-directions/2';
const W=17400,H=23900,N=W/100,palette=['#1267c6','#be4a27','#057e69','#8654c4','#af3571','#82631c','#007f9e','#47566c'];
const ROLES={main:'主攻',support:'助攻',fix:'牵制',defend:'防御',screen:'掩护侧翼',reserve:'预备'};
const NODE_TYPES={fob:'前进基地 / 补给节点',objective:'目标要点',pivot:'行动支点',flank:'侧翼要点',crossing:'渡口桥梁',junction:'交通枢纽',threat:'敌方威胁'};
const NODE_SIDES={own:'我方',enemy:'敌方',contested:'争夺中'};
const DERIVED={dump:'补给堆',hq:'指挥部',airbase:'机场',railhead:'铁路终点',fort:'工事'};
const cell=(x,y)=>Math.floor(y/100)*N+Math.floor(x/100);
const xy=k=>[(k%N)*100,Math.floor(k/N)*100];
const uid=prefix=>prefix+'-'+crypto.randomUUID();
const check=(ok,message)=>{if(!ok)throw Error(message)};
const text=x=>typeof x==='string'&&!!x.trim();
const pt=p=>Array.isArray(p)&&p.length===2&&p.every(Number.isFinite)&&p[0]>=0&&p[0]<W&&p[1]>=0&&p[1]<H;
const round=(x,n=2)=>Number.isFinite(x)?+x.toFixed(n):null;
// Non-cryptographic 53-bit hash. Used only to detect a stale request or a changed basis.
function hash(value){
 const s=typeof value==='string'?value:JSON.stringify(value);
 let a=0xdeadbeef,b=0x41c6ce57;
 for(let i=0;i<s.length;i++){const c=s.charCodeAt(i);a=Math.imul(a^c,2654435761);b=Math.imul(b^c,1597334677)}
 a=Math.imul(a^(a>>>16),2246822507)^Math.imul(b^(b>>>13),3266489909);
 b=Math.imul(b^(b>>>16),2246822507)^Math.imul(a^(a>>>13),3266489909);
 return (4294967296*(2097151&b)+(a>>>0)).toString(16).padStart(14,'0');
}
function area(points){
 const out=[];
 for(let y=50;y<H;y+=100){
  let X=[];
  points.forEach(([x1,y1],i)=>{
   const [x2,y2]=points[(i+1)%points.length];
   if((y1>y)!==(y2>y))X.push(x1+(x2-x1)*(y-y1)/(y2-y1));
  });
  X.sort((a,b)=>a-b);
  for(let j=0;j<X.length;j+=2)for(let x=50;x<W;x+=100)if(x>=X[j]&&x<X[j+1])out.push(cell(x,y));
 }
 return out;
}
function ownerGrid(p){
 const g=new Map;
 p.directions.forEach(d=>d.cells.forEach(k=>g.set(k,d.id)));
 return g;
}

/* ---------- force accounting ----------
   The save holds names and states, not printed combat values. Size is counted in OCS
   regimental equivalents from the unit designation: division 3 RE less step losses,
   brigade or regiment 1, battalion ½. It measures mass, not combat strength or AR. */
function classify(u){
 const n=u.name;
 if(u.kind==='航空')return {cls:'air',re:0};
 if(u.kind==='补给')return {cls:'supply',re:0};
 if(u.kind==='运输')return {cls:'transport',re:0};
 if(u.kind!=='地面')return {cls:'formation',re:0};
 if(/\b(Corps|Army|Pz Grp|Front|Op Grp)$/.test(n))return {cls:'hq',re:0};
 let re=/Div\b|\b(RD|ID|GD|MD|TD|CD)\b/.test(n)?3:/Bn\b|Abt\b/.test(n)?.5:1;
 if(re===3)re=Math.max(1,3-(u.state.losses||0));
 const cls=/Arty|Werfer|Flak|AA Grp|Katy/.test(n)?'arty'
  :/Pz Bn|Pz Bde|Pz Rgt|Tk\b|Tank|AG Bn|Flm|PJ Bn|AC Bn/.test(n)?'armor'
  :/Mot\b|Mtr\b|\bPG\b|Krd|Aufk|Mech|\.Pz /.test(n)?'mot'
  :/Cav/.test(n)?'cav':'foot';
 return {cls,re};
}
function force(units){
 const f={counters:units.length,re:0,foot:0,mobile:0,armor:0,cav:0,arty:0,hq:0,air:0,air_ready:0,supply_T:0,carried_T:0,steps_lost:0,move_mode:0};
 for(const u of units){
  const {cls,re}=classify(u);
  f.re+=re;
  if(cls==='foot'||cls==='cav'||cls==='arty')f[cls]+=re;
  if(cls==='armor'){f.armor+=re;f.mobile+=re}
  if(cls==='mot')f.mobile+=re;
  if(cls==='hq')f.hq++;
  if(cls==='air'){f.air++;if(u.state.active)f.air_ready++}
  if(cls==='supply')f.supply_T+=u.state.T||0;
  if(cls==='transport')f.carried_T+=u.state.T||0;
  if(re){f.steps_lost+=u.state.losses||0;if(u.state.mode==='move')f.move_mode++}
 }
 return f;
}
const ratio=(a,b)=>b?round(a/b):a?null:0;
const where=u=>u.loc||u.x+','+u.y;
const ground=u=>classify(u).re>0;
function nearest(x,y,list){
 let best=null,dist=Infinity;
 for(const u of list){const d=Math.hypot(u.x-x,u.y-y);if(d<dist){dist=d;best=u}}
 return {unit:best,dist};
}

/* ---------- nodes ----------
   Player nodes are stored. Depots, HQs, airfields, railheads and fieldworks are read from
   the snapshot on demand so that a refreshed save cannot leave a stale copy behind. */
const derivedCache=new WeakMap();
function nodes(p){
 if(derivedCache.has(p))return derivedCache.get(p);
 const out=p.nodes.map(n=>({...n,src:'player'}));
 const mine=p.assets.filter(ground),theirs=p.enemy.filter(ground);
 const everyone=[...p.assets.map(u=>[u,'own']),...p.enemy.map(u=>[u,'enemy'])];
 const dumps=new Map;
 for(const [u,side] of everyone){
  const c=classify(u).cls;
  if(c==='hq')out.push({id:u.id,type:'hq',name:u.name,x:u.x,y:u.y,loc:u.loc,side,src:'unit'});
  if(c==='supply'){
   const k=side+':'+u.x+':'+u.y,d=dumps.get(k)||{id:'dump:'+k,type:'dump',name:'',x:u.x,y:u.y,loc:u.loc,side,src:'unit',T:0};
   d.T+=u.state.T||0;d.name=d.T+'T 补给堆';dumps.set(k,d);
  }
 }
 out.push(...dumps.values());
 for(const m of p.markers){
  let side='unknown';
  if(m.type==='railhead'&&/Axis|Allied/.test(m.name))side=m.name.includes(p.side)?'own':'enemy';
  else{
   const a=nearest(m.x,m.y,mine),b=nearest(m.x,m.y,theirs);
   if(Math.min(a.dist,b.dist)<=700)side=a.dist<=b.dist?'own':'enemy';
  }
  out.push({id:m.id,type:m.type,name:DERIVED[m.type],x:m.x,y:m.y,loc:m.loc,side,src:'marker'});
 }
 derivedCache.set(p,out);
 return out;
}

/* ---------- direction basis ---------- */
const basisCache=new WeakMap();
function basis(p,d){
 if(!basisCache.has(p))basisCache.set(p,new Map);
 const memo=basisCache.get(p),key=d.id+':'+d.cells.length+':'+d.axes.length;
 if(!memo.has(key))memo.set(key,measure(p,d));
 return memo.get(key);
}
function measure(p,d){
 const zone=new Set(d.cells),inZone=u=>zone.has(cell(u.x,u.y));
 const assigned=p.assets.filter(u=>u.owner===d.id),present=p.assets.filter(inZone),enemy=p.enemy.filter(inZone);
 const own=force(assigned),foe=force(enemy);
 const ownGround=p.assets.filter(ground);
 const front=[],deep=[];
 for(const u of enemy.filter(ground))(nearest(u.x,u.y,ownGround).dist<=350?front:deep).push(u);
 // Neighbours and uncovered border, counted on the planning grid.
 const grid=ownerGrid(p),shared=new Map;
 let open=0,edge=0,border=0;
 const outside=new Set;
 for(const k of d.cells){
  const [x,y]=xy(k);
  for(const [dx,dy] of [[-100,0],[100,0],[0,-100],[0,100]]){
   const nx=x+dx,ny=y+dy;
   if(nx<0||ny<0||nx>=W||ny>=H){edge++;border++;continue}
   const n=cell(nx,ny);if(zone.has(n))continue;
   border++;
   const o=grid.get(n);
   if(o)shared.set(o,(shared.get(o)||0)+1);else{open++;outside.add(n)}
  }
 }
 // Enemy standing within five planning cells of the zone in ground no direction covers.
 const near=p.enemy.filter(u=>ground(u)&&!grid.has(cell(u.x,u.y))&&d.cells.length&&
  [...outside].some(k=>{const [x,y]=xy(k);return Math.abs(x+50-u.x)<=500&&Math.abs(y+50-u.y)<=500}));
 const all=nodes(p).filter(inZone);
 const pick=t=>all.filter(n=>n.type===t);
 const list=ns=>ns.map(n=>({id:n.id,type:n.type,name:n.name,at:where(n),side:n.side,...(n.T!=null?{T:n.T}:{}),...(n.note?{note:n.note}:{})}));
 const heads=nodes(p).filter(n=>n.type==='railhead'&&n.side==='own');
 const axes=d.axes.map(a=>{
  let len=0;for(let i=1;i<a.length;i++)len+=Math.hypot(a[i][0]-a[i-1][0],a[i][1]-a[i-1][1]);
  const rail=nearest(a[0][0],a[0][1],heads);
  return {points:a,length_cells:round(len/100,1),
   railhead:rail.unit?{at:where(rail.unit),to_start_cells:round(rail.dist/100,1),to_end_cells:round(Math.hypot(rail.unit.x-a.at(-1)[0],rail.unit.y-a.at(-1)[1])/100,1)}:null};
 });
 return {
  zone:{cells:d.cells.length,border_cells:border,map_edge_cells:edge},
  own,own_in_zone:force(present),enemy:foe,
  enemy_depth:{front_re:force(front).re,rear_re:force(deep).re},
  ratio:{re:ratio(own.re,foe.re),mobile:ratio(own.mobile,foe.mobile),arty:ratio(own.arty,foe.arty),air_ready:ratio(own.air_ready,foe.air_ready)},
  supply:{dumps:list(pick('dump').filter(n=>n.side==='own')),enemy_dumps:list(pick('dump').filter(n=>n.side==='enemy')),
   railheads:list(pick('railhead')),hq:list(pick('hq').filter(n=>n.side==='own')),airbases:list(pick('airbase'))},
  nodes:list(all.filter(n=>n.src==='player')),
  enemy_fieldworks:pick('fort').filter(n=>n.side!=='own').length,enemy_hq:list(pick('hq').filter(n=>n.side==='enemy')),
  axes,
  flanks:{neighbours:[...shared].map(([id,n])=>({id,name:find(p,id).name,border_cells:n})),
   open_border_cells:open,open_share:border?round(open/border):0,enemy_outside_re:force(near).re}
 };
}
// The request token protects an exact exchange. A review needs a change in planning
// facts, independent of the file name, history, UI decoration or the last L3 text.
function sortedRows(rows){return rows.map(row=>JSON.stringify(row)).sort()}
function troopFacts(units){
 return sortedRows(units.map(u=>[u.id,u.x,u.y,u.kind,u.name,Object.keys(u.state).sort().map(k=>[k,u.state[k]])]));
}
function taskFacts(p,d){
 return p.tasks.filter(t=>t.owner===d.id).map(({id,level,name,progress})=>({id,level,name,progress}));
}
// Named components of the basis, in the fixed order the key is hashed in. New optional
// planning data is appended only when present, so plans without it keep their old key.
function basisFacts(p,d){
 const zone=new Set(d.cells),inside=u=>zone.has(cell(u.x,u.y)),b=basis(p,d);
 const goals=p.goals.filter(g=>d.goals.includes(g.id)).map(g=>[g.id,g.name.trim(),g.active,g.priority,g.success?.trim()||'',g.due?.trim()||'',
  ...(g.value!=null||g.deadline||g.mandatory?[g.value??null,g.deadline||null,!!g.mandatory]:[])]);
 const flanks=b.flanks.neighbours.map(n=>[n.id,n.border_cells]);
 const rows=[['side',p.side],['zone',[...zone].sort((a,b)=>a-b)],['goals',sortedRows(goals)],['axes',sortedRows(b.axes)],
  ['own',troopFacts(p.assets.filter(u=>u.owner===d.id||inside(u)))],['enemy',troopFacts(p.enemy.filter(inside))],
  ['nodes',sortedRows(p.nodes.filter(inside).map(n=>[n.type,n.x,n.y,n.side,n.name.trim(),n.note?.trim()]))],
  ['markers',sortedRows(nodes(p).filter(n=>n.src==='marker'&&inside(n)).map(n=>[n.type,n.x,n.y,n.side]))],
  ['flanks',sortedRows(flanks)],['outside',b.flanks.enemy_outside_re],['depth',b.enemy_depth],
  ['tasks',sortedRows(taskFacts(p,d).map(t=>[t.level,t.name.trim(),t.progress]))],['evidence',d.evidence?.change||null]];
 const limits=constraintsFor(p,d).map(c=>[c.id,c.text.trim()]);
 if(limits.length)rows.push(['constraints',sortedRows(limits)]);
 return rows;
}
function basisKey(p,d){return 'facts2:'+hash(basisFacts(p,d).map(r=>r[1]))}
function basisParts(p,d){return Object.fromEntries(basisFacts(p,d).map(([k,v])=>[k,hash(v===undefined?null:v)]))}
// A required milestone that was missed, or all required milestones met, ends the current phase.
function phaseEnded(d){
 const req=(d.strategy?.milestones||[]).filter(m=>m.required!==false);
 if(req.some(m=>m.state==='missed'))return 'missed';
 return req.length&&req.every(m=>m.state==='met')?'met':null;
}
function stale(p,d){return !!d.strategy&&(d.strategy.basis!==basisKey(p,d)||!!phaseEnded(d))}
function poolKey(p){return hash(troopFacts(p.assets.filter(u=>u.owner===null)))}
function review(p){
 const missing=p.directions.filter(d=>!d.strategy).map(d=>d.id);
 const changed=p.directions.filter(d=>stale(p,d)).map(d=>d.id);
 const poolChanged=!!p.round?.poolBasis&&p.round.poolBasis!==poolKey(p);
 return {needed:!!(missing.length||changed.length||poolChanged),missing,changed,poolChanged};
}

/* ---------- gate: what must exist before any L3 is written ---------- */
function readiness(p){
 const problems=[],warnings=[];
 const live=p.goals.filter(g=>g.active);
 if(!live.length)problems.push('没有激活的 L4。先确定并激活至少一个总战略。');
 if(!p.directions.length)problems.push('还没有战略方向。先在地图上划出方向。');
 if(!p.enemy.length)problems.push('方案不含敌情。用当前版本 snapshot.py 重新生成快照并导入。');
 for(const d of p.directions){
  if(!d.cells.length)problems.push('「'+d.name+'」尚未划责任区。');
  if(!d.goals.length)problems.push('「'+d.name+'」未关联任何 L4。');
  if(!d.axes.length)warnings.push('「'+d.name+'」没有推进或防御轴线。');
  if(d.cells.length){
   const b=basis(p,d);
   if(!b.own.re)warnings.push('「'+d.name+'」没有配属地面兵力。');
   if(!b.supply.dumps.length&&!b.supply.railheads.some(n=>n.side==='own'))warnings.push('「'+d.name+'」区内没有我方补给堆或铁路终点。');
   if(!b.nodes.some(n=>n.type==='pivot'||n.type==='flank'))warnings.push('「'+d.name+'」未标注行动支点或侧翼要点。');
  }
 }
 for(const g of live)if(!p.directions.some(d=>d.goals.includes(g.id)))problems.push('激活的 L4「'+g.name+'」没有任何方向承担。');
 const loose=force(p.assets.filter(u=>u.owner===null)).re;
 if(loose)warnings.push('全局待分配池还有 '+round(loose,1)+' RE 地面兵力未归属方向。');
 const reviewState=review(p),reuse=!problems.length&&!reviewState.needed;
 if(reuse)problems.push('已有有效 L3，依据未变。请沿用当前方案，禁止无依据重复推理。');
 return {problems,warnings,review:reviewState,reuse};
}

/* ---------- request / reply ---------- */
function brief(p){
 const r=readiness(p);
 check(!r.problems.length,'尚不能划定 L3：\n'+r.problems.join('\n'));
 const total=force(p.assets),foe=force(p.enemy);
 const share=(a,b)=>b?round(a/b,3):0;
 const body={kind:'l3-request',version:VERSION,title:p.title,source:p.source,sha:p.sha,side:p.side,review:r.review,
  measure:'re 为按番号估算的 OCS 团当量，师 3、旅团 1、营 ½，扣除已知损步。它衡量规模，不代表战斗力、AR 或补给状态。cells 为 100 像素规划格，约等于一个六角格。',
  goals:p.goals.map(g=>({id:g.id,name:g.name,active:g.active,priority:g.priority??null,success:g.success||'',due:g.due||'',
   ...(g.value!=null?{value:g.value}:{}),...(g.deadline?{deadline:g.deadline}:{}),...(g.mandatory?{mandatory:true}:{}),
   ...(g.status?{status:g.status}:{}),...(g.conditions?{conditions:g.conditions}:{}),
   directions:p.directions.filter(d=>d.goals.includes(g.id)).map(d=>d.id)})),
  ...(p.intent?{intent:p.intent}:{}),...(p.accounts?.length?{accounts:accountView(p)}:{}),
  poolBasis:poolKey(p),
  totals:{own:total,enemy:foe,unassigned:force(p.assets.filter(u=>u.owner===null)),ratio:{re:ratio(total.re,foe.re),mobile:ratio(total.mobile,foe.mobile)}},
  directions:p.directions.map(d=>{
   const b=basis(p,d);
   return {id:d.id,name:d.name,goals:d.goals,current_l3:d.l3||null,current_role:d.strategy?.role||null,
    basis:basisKey(p,d),tasks:taskFacts(p,d),evidence:d.evidence||null,...b,
    share:{re:share(b.own.re,total.re),mobile:share(b.own.mobile,total.mobile),arty:share(b.own.arty,total.arty),
     air_ready:share(b.own.air_ready,total.air_ready),supply_T:share(b.own.supply_T+b.own.carried_T,total.supply_T+total.carried_T),
     enemy_re:share(b.enemy.re,foe.re)}};
  }),
  warnings:r.warnings,roles:ROLES};
 body.token=hash(body);
 return body;
}
function template(req){
 return {kind:'l3-reply',token:req.token,
  directions:Object.fromEntries(req.directions.map(d=>[d.id,{role:null,l3:'',serves:[],effort:null,objectives:[],pivot:'',flanks:'',supply:'',limits:[],review_when:[],alternatives:'',reason:'',milestones:[],done_when:[],fail_when:[],void_when:[],floor:{}}])),
  deferred:[],transfers:[],notes:''};
}
// Unchanged directions retain their prior answer for the whole-plan checks.
function replyTemplate(p,req){
 const reply=template(req);
 if(p.round){
  reply.deferred=p.round.deferred.filter(x=>p.goals.some(g=>g.id===x.goal&&g.active));
  for(const d of p.directions){
   if(d.strategy?.by!=='model'||req.review.changed.includes(d.id))continue;
   const row=reply.directions[d.id];
   for(const k of Object.keys(row))row[k]=k==='l3'?d.l3:d.strategy[k]??row[k];
  }
 }
 return structuredClone(reply);
}
const strings=a=>Array.isArray(a)&&a.every(text);
/* Optional L3 fields: phase milestones, acceptance conditions and the minimum the direction
   must keep. Absent or empty means "not stated"; assign() reports it without refusing. */
const FLOOR_KEYS=['re','mobile','armor','arty','air_ready','supply_T'];
const L3_LISTS=['done_when','fail_when','void_when'];
const MILESTONE_STATES=['open','met','missed','void'];
function l3Extras(r,tag){
 const out={};
 if(r.milestones!=null){
  check(Array.isArray(r.milestones)&&r.milestones.every(m=>m&&[m.id,m.text,m.by,m.verify].every(text)&&(m.required==null||typeof m.required==='boolean'))&&
   new Set(r.milestones.map(m=>m.id)).size===r.milestones.length,tag+'milestones 每项须有不重复的 id，以及 text、by（时点）和 verify（怎样核验）');
  if(r.milestones.length)out.milestones=r.milestones.map(m=>({id:m.id,text:m.text,by:m.by,verify:m.verify,required:m.required!==false,state:'open'}));
 }
 for(const k of L3_LISTS)if(r[k]!=null){check(strings(r[k]),tag+k+' 须为文字列表');if(r[k].length)out[k]=r[k]}
 if(r.floor!=null){
  check(typeof r.floor==='object'&&!Array.isArray(r.floor)&&Object.entries(r.floor).every(([k,v])=>FLOOR_KEYS.includes(k)&&Number.isFinite(v)&&v>=0),
   tag+'floor 的键须取自 '+FLOOR_KEYS.join(' / ')+'，值为非负数');
  if(Object.keys(r.floor).length)out.floor=r.floor;
 }
 return out;
}
function assign(p,reply){
 check(reply&&reply.kind==='l3-reply','不是 L3 答复文件');
 check(!p.round||reply.token!==p.round.token,'答复已过期，本轮已写入，请沿用当前 L3。');
 const req=brief(p);
 check(reply.token===req.token,'答复对应的请求已过期。方向、L4、兵力或节点有变化，请重新导出请求。');
 const ids=p.directions.map(d=>d.id);
 check(reply.directions&&Object.keys(reply.directions).length===ids.length&&ids.every(id=>reply.directions[id]),'每个方向必须恰有一份 L3');
 const mains=new Map,served=new Set,extras={},floors={};
 let sum=0;
 for(const d of p.directions){
  const r=reply.directions[d.id],tag='「'+d.name+'」';
  extras[d.id]=l3Extras(r,tag);
  for(const [k,v] of Object.entries(extras[d.id].floor||{}))floors[k]=(floors[k]||0)+v;
  check(Object.hasOwn(ROLES,r.role),tag+'角色须为 '+Object.keys(ROLES).join(' / '));
  check(text(r.l3)&&r.l3.length<=300,tag+'缺少一句话 L3，或超过 300 字');
  check(strings(r.serves)&&r.serves.length&&new Set(r.serves).size===r.serves.length&&r.serves.every(g=>d.goals.includes(g)),tag+'serves 须取自该方向已关联的 L4，且不能为空');
  check(typeof r.effort==='number'&&r.effort>=0&&r.effort<=1,tag+'effort 须在 0 到 1 之间');
  check(strings(r.objectives)&&(r.objectives.length||r.role==='reserve'),tag+'缺少阶段目标');
  check(strings(r.review_when)&&r.review_when.length,tag+'缺少复核条件');
  check(strings(r.limits),tag+'limits 须为文字列表');
  for(const k of ['pivot','flanks','supply','reason'])check(text(r[k]),tag+'缺少 '+k);
  check(typeof r.alternatives==='string',tag+'alternatives 须为文字');
  sum+=r.effort;
  for(const g of r.serves){
   served.add(g);
   if(r.role==='main'){check(!mains.has(g),'L4「'+p.goals.find(x=>x.id===g).name+'」有多个主攻方向');mains.set(g,d.id)}
  }
 }
 check(Math.abs(sum-1)<=.02,'各方向 effort 合计须为 1，当前 '+round(sum,3));
 check(Array.isArray(reply.deferred)&&reply.deferred.every(x=>x&&p.goals.some(g=>g.id===x.goal)&&text(x.why)),'deferred 每项须有 goal 和 why');
 const waived=new Set(reply.deferred.map(x=>x.goal));
 for(const g of p.goals.filter(g=>g.active)){
  check(served.has(g.id)||waived.has(g.id),'激活的 L4「'+g.name+'」没有方向承担，也未在 deferred 中说明');
  check(mains.has(g.id)||waived.has(g.id),'激活的 L4「'+g.name+'」没有主攻方向。指定一个，或在 deferred 中说明暂不主动争取的理由');
 }
 check(Array.isArray(reply.transfers)&&reply.transfers.every(t=>t&&text(t.what)&&text(t.why)&&(t.from===null||ids.includes(t.from))&&(t.to===null||ids.includes(t.to))),'transfers 每项须有 from、to、what、why');
 check(typeof(reply.notes??'')==='string','notes 须为文字');
 for(const x of reply.deferred)check(!p.goals.find(g=>g.id===x.goal).mandatory,'「'+p.goals.find(g=>g.id===x.goal).name+'」是玩家指定的强制目标，不能列入 deferred。需要推迟时在 notes 里提出，由玩家解除');
 for(const [k,v] of Object.entries(floors))check(v<=req.totals.own[k]+1e-9,'各方向最低保留量 '+k+' 合计 '+round(v)+'，超过全军现有 '+round(req.totals.own[k]));
 const gaps=[],advice=[];
 for(const d of p.directions){
  const r=reply.directions[d.id],facts=req.directions.find(x=>x.id===d.id),now=facts.share.re,x=extras[d.id];
  d.l3=r.l3.trim();
  d.strategy={by:'model',token:req.token,basis:basisKey(p,d),role:r.role,serves:r.serves,effort:r.effort,objectives:r.objectives,
   pivot:r.pivot,flanks:r.flanks,supply:r.supply,limits:r.limits,review_when:r.review_when,alternatives:r.alternatives,reason:r.reason,
   ...x,parts:basisParts(p,d)};
  const below=Object.entries(x.floor||{}).filter(([k,v])=>facts.own[k]<v).map(([k,v])=>({key:k,floor:v,have:facts.own[k]}));
  gaps.push({id:d.id,name:d.name,role:r.role,effort:r.effort,share_now:now,gap:round(r.effort-now,3),...(below.length?{below_floor:below}:{})});
  const lack=[!x.milestones&&'milestones',!x.done_when&&'done_when',!x.fail_when&&'fail_when',!x.floor&&'floor'].filter(Boolean);
  if(lack.length)advice.push({id:d.id,missing:lack});
 }
 // Transfers stay proposals. Ownership changes only when the player moves assets.
 p.round={token:req.token,poolBasis:poolKey(p),deferred:reply.deferred,transfers:reply.transfers,notes:reply.notes||'',gaps,
  ...(p.accounts?.length?{accountsBasis:accountsKey(p)}:{}),...(advice.length?{advice}:{})};
 return {gaps,deferred:reply.deferred,transfers:reply.transfers,advice};
}

/* ---------- validation and editing ---------- */
function upgrade(p){
 if(p&&p.version==='ocs-directions/1'){
  p={...p,version:VERSION,nodes:[],enemy:[],markers:[],round:null,
   directions:p.directions.map(d=>({...d,strategy:text(d.l3)?{by:'player'}:null}))};
 }
 return p;
}
function validate(p){
 const ids=new Set;
 function register(o){check(text(o.id)&&!ids.has(o.id)&&text(o.name),'名称或 ID 为空，或 ID 重复');ids.add(o.id)}
 const list=a=>Array.isArray(a)&&a.every(text)&&new Set(a).size===a.length;
 check(p.version===VERSION&&p.layout==='gbcb-6.22-linked'&&text(p.title)&&text(p.source)&&text(p.sha)&&['Axis','Allied'].includes(p.side),'需要 GBII + CB 6.22 联图规划文件');
 for(const k of ['assets','goals','tasks','directions','history','nodes','enemy','markers'])check(Array.isArray(p[k]),'缺少列表 '+k);
 p.goals.forEach(g=>{
  register(g);
  check(typeof g.active==='boolean'&&(g.priority==null||(Number.isInteger(g.priority)&&g.priority>0))&&
   ['success','due'].every(k=>g[k]==null||typeof g[k]==='string'),'总战略数据有误');
  check((g.value==null||(Number.isFinite(g.value)&&g.value>=0))&&
   (g.deadline==null||(Number.isInteger(g.deadline.turn)&&g.deadline.turn>=0&&(g.deadline.sop==null||Number.isInteger(g.deadline.sop))))&&
   ['mandatory','delegated'].every(k=>g[k]==null||typeof g[k]==='boolean'),'总战略的 value 须为非负数，deadline 须含整数 turn，mandatory 和 delegated 须为布尔值');
  check(g.status==null||(Object.hasOwn(GOAL_STATES,g.status)&&g.active===(g.status==='active')),'总战略的 status 与 active 不一致');
  check(g.conditions==null||(typeof g.conditions==='object'&&Object.entries(g.conditions).every(([k,v])=>GOAL_CONDITIONS.includes(k)&&strings(v))),
   '总战略的 conditions 只接受 '+GOAL_CONDITIONS.join(' / ')+'，各为文字列表');
 });
 const dirs=new Set(p.directions.map(d=>d.id)), cells=new Set;
 p.directions.forEach(d=>{
  register(d);
  check(typeof d.l3==='string'&&/^#[0-9a-f]{6}$/i.test(d.color),'方向的 L3 须为文字，颜色须有效');
  check(d.strategy===null||(typeof d.strategy==='object'&&['model','player'].includes(d.strategy.by)),'L3 记录格式有误');
  check(!!d.strategy===text(d.l3),'L3 文字和划定记录必须同时存在或同时为空');
  if(d.evidence!=null)check(validEvidence(d.evidence),'复核依据必须包含类型、来源、变化和影响');
  check(list(d.goals)&&d.goals.every(id=>p.goals.some(g=>g.id===id)),'引用了未知总战略');
  check(Array.isArray(d.axes)&&d.axes.every(a=>Array.isArray(a)&&a.length>1&&a.every(pt)),'轴线坐标有误');
  check(Array.isArray(d.cells),'责任区格式有误');
  for(const c of d.cells){
   check(Number.isInteger(c)&&c>=0&&c<N*H/100&&!cells.has(c),'责任区重叠或坐标无效');
   cells.add(c);
  }
 });
 check(new Set(p.directions.map(d=>d.name.trim())).size===p.directions.length,'方向名称重复');
 const unit=u=>pt([u.x,u.y])&&text(u.kind)&&u.state&&typeof u.state==='object'&&(!u.loc||text(u.loc));
 p.assets.forEach(u=>{
  register(u);
  check((u.owner===null||dirs.has(u.owner))&&unit(u),'资产归属或位置无效');
  if('T' in u.state)check(Number.isFinite(u.state.T)&&u.state.T>=0,'库存数值无效');
 });
 // Enemy counters and map markers come from the snapshot and may share numbering with nothing here.
 check(p.enemy.every(u=>text(u.id)&&text(u.name)&&unit(u)),'敌情数据无效');
 check(p.markers.every(m=>text(m.id)&&pt([m.x,m.y])&&Object.hasOwn(DERIVED,m.type)),'地图标志数据无效');
 p.nodes.forEach(n=>{
  register(n);
  check(Object.hasOwn(NODE_TYPES,n.type)&&Object.hasOwn(NODE_SIDES,n.side)&&pt([n.x,n.y])&&typeof(n.note??'')==='string','节点数据无效');
 });
 p.tasks.forEach(t=>{
  register(t);
  check((t.owner===null||dirs.has(t.owner))&&[1,2].includes(t.level)&&Number.isInteger(t.progress)&&t.progress>=0&&t.progress<=100&&list(t.parents)&&typeof t.note==='string','任务数据无效');
 });
 for(const e of p.history)check(text(e.at)&&text(e.label),'历史记录格式无效');
 validatePlanning(p,ids,dirs);
 return p;
}
// A direction is created without an L3. The L3 arrives later through assign() or rewrite().
function direction(name,color,goals=[],id=uid('D')){
 return {id,name,l3:'',strategy:null,color,goals,cells:[],axes:[]};
}
function rewrite(p,id,l3){
 const d=find(p,id);
 check(d.cells.length&&d.goals.length,'先划责任区并关联 L4，再写 L3');
 check(text(l3),'L3 不能为空');
 d.l3=l3.trim();
 d.strategy={...(d.strategy||{}),by:'player',basis:basisKey(p,d),parts:basisParts(p,d)};
}
const EVIDENCE_TYPES={fact:'新增事实或约束',counter:'核算发现的反例',alternative:'未评估的替代方案'};
function validEvidence(e){
 return e&&Object.hasOwn(EVIDENCE_TYPES,e.type)&&[e.source,e.change,e.impact].every(text);
}
function addEvidence(p,id,e){
 const d=find(p,id);
 check(validEvidence(e),'请填写依据来源、具体变化及其影响');
 const clean=s=>s.trim().replace(/\s+/g,' ');
 const change=clean(e.change);
 const line=[id,...predecessors(p,id)];
 const duplicate=p.history.some(h=>line.includes(h.id)&&text(h.evidence?.change)&&clean(h.evidence.change)===change);
 check(!duplicate&&(!d.evidence||clean(d.evidence.change)!==change),'复核内容相同，请写明新的差异，不能只更换来源或说明。');
 d.evidence={type:e.type,source:clean(e.source),change,impact:clean(e.impact)};
}
function task(name,owner,level=1,progress=0,note='',parents=[]){
 return {id:uid('T'),name,owner,level,progress,note,parents};
}
function node(type,name,x,y,side='own',note='',loc=null){
 return {id:uid('N'),type,name,x:Math.round(x),y:Math.round(y),loc,side,note};
}
function blank(s){
 check(Array.isArray(s.assets)&&s.layout==='gbcb-6.22-linked','快照格式不匹配');
 const p={version:VERSION,layout:s.layout,title:'联图规划',side:s.side,source:s.source,sha:s.sha,goals:[],directions:[],tasks:[],history:[],nodes:[],round:null,
  assets:s.assets.map(u=>({...u,owner:null})),enemy:s.enemy||[],markers:s.markers||[]};
 return validate(p);
}
function refresh(p,s){
 const next=blank(s), old=new Map(p.assets.map(x=>[x.id,x]));
 check(s.side===p.side&&s.layout===p.layout,'联图或阵营不匹配');
 const added=[],retained=[];
 for(const u of next.assets){
  const prior=old.get(u.id);
  if(prior&&prior.name===u.name&&prior.kind===u.kind){
   u.owner=prior.owner;retained.push(u.id);old.delete(u.id);
  }else added.push(u.id);
 }
 return {assets:next.assets,enemy:next.enemy,markers:next.markers,added,retained,missing:[...old.values()]};
}
function demo(s){
 const p=blank(s);p.title='T1 · 联图示例';
 p.goals=[['占领莫斯科','第 2 回合结束前有补给的部队进入莫斯科'],['占领斯大林格勒',''],['占领格罗兹尼',''],['占领迈科普','']]
  .map(([name,success],i)=>({id:'G0'+(i+1),name,active:i<2,priority:i+1,success,due:''}));
 const specs=[
 ['莫斯科方向',['G01'],[[2000,400],[8250,400],[9300,2800],[8800,5400],[6100,6300],[4100,6900],[2000,6400]],[[3820,4820],[5450,4680],[7500,4500]],['打通向东推进的主干道','保障 B20.25 桥头','前移补给车队']],
 ['奥廖尔方向',['G01'],[[2000,6400],[4100,6900],[6100,6300],[8800,5400],[9550,9900],[6500,11500],[4550,10800],[2000,11000]],[[3650,9230],[5650,8280],[7250,7440]],['掩护南翼交通线','维持奥廖尔附近通路']],
 ['哈尔科夫方向',['G02','G03','G04'],[[2700,11000],[4550,10800],[6500,11500],[9550,9900],[11400,13500],[9350,16500],[5800,15800],[3200,16700],[2700,14800]],[[3820,13700],[5160,13300],[7400,13000]],['建立东进出发阵地','评估铁路延伸条件']],
 ['亚速海方向',['G03','G04'],[[150,16500],[2700,14800],[3200,16700],[5800,15800],[9350,16500],[10400,18100],[6500,18400],[4050,18800],[3200,20000],[150,19600]],[[2500,17600],[4820,17100],[7930,16900]],['稳定沿岸战线','检查可用运输车辆']]
 ];
 // The example stops after step two on purpose: zones, axes, L4 links and nodes are drawn, no L3 yet.
 specs.forEach(([name,goals,poly,axis,tasks],i)=>{
  const d=direction(name,palette[i],goals,'D0'+(i+1));
  d.cells=area(poly); d.axes=[axis];p.directions.push(d);
  tasks.forEach((t,j)=>p.tasks.push({...task(t,d.id,j?1:2),id:'T0'+(i+1)+'-'+(j+1)}));
 });
 p.nodes=[
  {...node('crossing','B20.25 桥头',3869,4750,'enemy','一级工事，中路纵队必经','B20.25'),id:'N01'},
  {...node('fob','B13.30 前进补给点',3226,4277,'own','中路战斗补给来源','B13.30'),id:'N02'},
  {...node('pivot','B19.26 突击出发阵地',3777,4855,'own','桥头西岸观察与发起格','B19.26'),id:'N03'}];
 const grid=ownerGrid(p);
 for(const u of p.assets)u.owner=grid.get(cell(u.x,u.y))||null;
 return validate(p);
}
function find(p,id){const d=p.directions.find(d=>d.id===id);check(d,'找不到该方向');return d}
function transfer(p,kind,ids,to){
 check(['assets','tasks'].includes(kind)&&ids.length,'请先选择要转交的内容');
 if(to!==null)find(p,to);
 const entries=new Map(p[kind].map(x=>[x.id,x]));
 for(const id of ids){const item=entries.get(id);check(item,'找不到待转交的项目');item.owner=to}
}
function paint(p,id,keys,erase=false){
 const sel=find(p,id), mask=new Set(keys);
 if(erase)sel.cells=sel.cells.filter(k=>!mask.has(k));
 else {
  for(const d of p.directions)d.cells=d.cells.filter(k=>!mask.has(k));
  sel.cells.push(...mask);
 }
}
// The detached part starts without an L3. The remainder keeps its text and shows as needing review.
function split(p,id,child,region,taskIds,carry){
 const d=find(p,id), mask=new Set(region);
 child.cells=d.cells.filter(k=>mask.has(k));
 check(child.cells.length&&child.cells.length<d.cells.length,'请仅圈选原责任区的一部分');
 d.cells=d.cells.filter(k=>!mask.has(k));
 const inside=new Set(child.cells);
 p.directions.push(child);
 if(carry)for(const a of p.assets)if(a.owner===id&&inside.has(cell(a.x,a.y)))a.owner=child.id;
 for(const t of p.tasks)if(t.owner===id&&taskIds.includes(t.id))t.owner=child.id;
}
function merge(p,keep,retire,name){
 check(keep!==retire,'请选择不同的方向');
 const d=find(p,keep), other=find(p,retire);
 d.name=name;d.goals=[...new Set([...d.goals,...other.goals])];
 d.axes.push(...other.axes);d.cells.push(...other.cells);
 for(const x of [...p.tasks,...p.assets])if(x.owner===retire)x.owner=keep;
 inheritShared(p,retire,keep);
 p.directions.splice(p.directions.indexOf(other),1);
}
function combine(p,ids,name,progress){
 const tasks=p.tasks.filter(t=>ids.includes(t.id));
 check(tasks.length>=2&&tasks.every(t=>t.owner===tasks[0].owner&&t.level===tasks[0].level),'请先转交到同一方向，并选取同一级别的任务');
 const t=task(name,tasks[0].owner,tasks[0].level,progress,tasks.map(x=>x.name+' · '+x.progress+'% '+x.note).join('\n'),tasks.map(x=>x.id));
 p.tasks=p.tasks.filter(t=>!ids.includes(t.id)); p.tasks.push(t);
}
function retire(p,id){
 const d=find(p,id);
 for(const item of [...p.tasks,...p.assets])if(item.owner===id)item.owner=null;
 inheritShared(p,id,null);
 p.directions.splice(p.directions.indexOf(d),1);
}
function update(p,label,edit){
 const copy=structuredClone(p);
 const event=edit(copy)||{};
 copy.history.push({at:new Date().toISOString(),label,...event});
 return validate(copy);
}
/* ---------- L4 state, player intent, shared accounts, transfers, reorganisation ----------
   All of this is optional planning data layered on the same plan file. Nothing here moves
   a counter. The player keeps the final say: the model may only do what a goal's
   `delegated` flag or intent.delegated allows. */
const GOAL_STATES={candidate:'候选',active:'激活',paused:'暂停',abandoned:'放弃',achieved:'已达成'};
const GOAL_CONDITIONS=['activate','pause','abandon','resume'];
// from → to → who may decide. 'model' also needs the goal's delegated flag.
const GOAL_MOVES={
 candidate:{active:['player','model'],abandoned:['player']},
 active:{paused:['player','model'],abandoned:['player'],achieved:['player','model']},
 paused:{active:['player','model'],abandoned:['player']},
 abandoned:{active:['player']},
 achieved:{active:['player']}};
function goalState(g){return g.status||(g.active?'active':'paused')}
function goal(p,id){const g=p.goals.find(g=>g.id===id);check(g,'找不到该总战略');return g}
function moveGoal(p,id,to,{by,reason,evidence}={}){
 const g=goal(p,id),from=goalState(g),who=GOAL_MOVES[from]?.[to];
 check(Object.hasOwn(GOAL_STATES,to)&&who,'总战略不能从「'+GOAL_STATES[from]+'」转为「'+(GOAL_STATES[to]||to)+'」');
 check(['player','model'].includes(by)&&text(reason),'须写明由谁决定（player 或 model）和理由');
 check(who.includes(by),'从「'+GOAL_STATES[from]+'」转为「'+GOAL_STATES[to]+'」只能由玩家决定');
 if(by==='model'){
  check(g.delegated===true,'「'+g.name+'」未委托模型调整，只能提出建议');
  check(strings(evidence)&&evidence.length,'模型调整总战略须列出依据');
  const cond={active:from==='paused'?'resume':'activate',paused:'pause',achieved:null}[to];
  check(!cond||g.conditions?.[cond]?.length,'「'+g.name+'」没有预先写明 '+cond+' 条件，模型不能自行'+GOAL_STATES[to]);
 }
 check(!(g.mandatory&&['paused','abandoned'].includes(to)),'「'+g.name+'」是强制目标。玩家先解除强制，再暂停或放弃');
 g.status=to;g.active=to==='active';
 const left=p.directions.filter(d=>d.goals.includes(id)&&!d.goals.some(x=>p.goals.find(o=>o.id===x).active)).map(d=>d.id);
 return {goal:id,from,to,by,reason,...(evidence?.length?{evidence}:{}),...(left.length?{idle_directions:left}:{})};
}
// Priority, value and time limit of a goal. State changes go through moveGoal.
const GOAL_FIELDS=['name','priority','value','deadline','due','success','mandatory','delegated','conditions','source'];
function editGoal(p,id,fields){
 const g=goal(p,id);
 check(fields&&typeof fields==='object'&&Object.keys(fields).length&&Object.keys(fields).every(k=>GOAL_FIELDS.includes(k)),'可改的字段：'+GOAL_FIELDS.join(' / ')+'。激活、暂停、放弃和恢复用状态转换');
 for(const [k,v] of Object.entries(fields)){if(v===null)delete g[k];else g[k]=v}
 return {goal:id,fields:Object.keys(fields)};
}
// Active goals in the order they are to be secured: priority, then value, then the earlier deadline.
function goalOrder(p){
 const far=1e9,when=g=>g.deadline?g.deadline.turn*100+(g.deadline.sop??99):far;
 return p.goals.filter(g=>g.active).sort((a,b)=>(a.priority??far)-(b.priority??far)||(b.value??0)-(a.value??0)||when(a)-when(b)||(a.id<b.id?-1:1))
  .map(g=>({id:g.id,name:g.name,priority:g.priority??null,value:g.value??null,deadline:g.deadline||null,due:g.due||'',mandatory:!!g.mandatory,
   missing:[g.priority==null&&'priority',g.value==null&&'value',!g.deadline&&!text(g.due)&&'deadline',!text(g.success)&&'success'].filter(Boolean)}));
}
function validIntent(p,x){
 const known=new Set(['*',...p.goals.map(g=>g.id),...p.directions.map(d=>d.id)]),ids=new Set;
 const row=(r,hard)=>r&&text(r.id)&&!ids.has(r.id)&&(ids.add(r.id),true)&&text(r.text)&&(!hard||(text(r.source)&&Array.isArray(r.applies)&&r.applies.length&&r.applies.every(a=>known.has(a))));
 return x&&typeof x==='object'&&Array.isArray(x.preferences)&&x.preferences.every(r=>row(r,false))&&
  Array.isArray(x.constraints)&&x.constraints.every(r=>row(r,true))&&
  (x.delegated==null||(Array.isArray(x.delegated)&&x.delegated.every(k=>['L4','ORG'].includes(k))));
}
// preferences: {id,text}. constraints: {id,text,source,applies:['*'|goal id|direction id]} are hard limits.
function setIntent(p,intent){
 check(validIntent(p,intent),'玩家意图须含 preferences 和 constraints。硬约束每项要有 id、text、source 和 applies（* 或已有的 L4、方向号）');
 p.intent=structuredClone(intent);
}
function constraintsFor(p,d){
 return (p.intent?.constraints||[]).filter(c=>c.applies.some(a=>a==='*'||a===d.id||d.goals.includes(a)));
}
/* Shared resources that no single direction owns: the global reserve, shared assets and
   reinforcements. An account holds a total in one unit; `allot` hands part of it to
   directions, `hold` is what stays uncommitted on purpose. Reinforcements not yet arrived
   can be planned against but are flagged unusable. */
const ACCOUNT_KINDS={reserve:'全局预备队',shared:'共享资产',reinforcement:'增援'};
function account(kind,name,unit,total,extra={}){
 return {id:uid('A'),kind,name,unit,total,hold:0,allot:{},...extra};
}
function allotted(a){return Object.values(a.allot).reduce((s,v)=>s+v,0)}
function accountRow(a){
 const out=allotted(a),usable=a.kind!=='reinforcement'||a.arrived===true;
 return {id:a.id,name:a.name,kind:a.kind,unit:a.unit,total:a.total,hold:a.hold||0,allotted:round(out),free:round(a.total-out-(a.hold||0)),usable,
  allot:a.allot,...(a.arrives?{arrives:a.arrives}:{}),...(a.assets?{assets:a.assets}:{})};
}
function accountView(p){return (p.accounts||[]).map(accountRow)}
function accountsKey(p){return hash(sortedRows((p.accounts||[]).map(a=>[a.id,a.kind,a.unit,a.total,a.hold||0,a.arrived===true,Object.entries(a.allot).sort()])))}
function findAccount(p,id){const a=(p.accounts||[]).find(a=>a.id===id);check(a,'找不到该共享账户');return a}
function allot(p,accId,dirId,amount){
 const a=findAccount(p,accId);find(p,dirId);
 check(Number.isFinite(amount)&&amount>=0,'配额须为非负数');
 const free=a.total-allotted(a)-(a.hold||0)+(a.allot[dirId]||0);
 check(amount<=free+1e-9,'「'+a.name+'」可分配 '+round(free)+' '+a.unit+'，不足 '+amount);
 if(amount)a.allot[dirId]=amount;else delete a.allot[dirId];
 return {account:accId,direction:dirId,amount};
}
/* Cross-direction transfers. A request names the lender, the receiver and either listed
   assets or an amount of a shared account. Nothing changes until it is ruled on; approval
   updates lender and receiver in the same step. A rejected request cannot come back under
   another wording or another direction id without new evidence. */
const REQUEST_STATES=['pending','approved','amended','rejected','deferred','returned','void'];
function predecessors(p,id,seen=new Set){
 for(const r of p.reorgs||[])if(r.to.includes(id))for(const f of r.from)if(f!==id&&!seen.has(f)){seen.add(f);predecessors(p,f,seen)}
 return [...seen];
}
// Where a retired direction's commitments went. A split leaves the parent in place.
function successor(p,id){
 for(let n=0;id!==null&&n<50&&!p.directions.some(d=>d.id===id);n++){
  const r=(p.reorgs||[]).find(r=>r.retired.includes(id));
  if(!r)break;
  id=r.heir??null;
 }
 return id;
}
function requestKey(p,r){
 return hash([successor(p,r.from),successor(p,r.to),r.what.assets?[...r.what.assets].sort():[r.what.account,r.what.amount]]);
}
function validWhat(p,w){
 if(!w||typeof w!=='object')return false;
 if(Array.isArray(w.assets))return w.assets.length>0&&new Set(w.assets).size===w.assets.length&&w.assets.every(text)&&w.account==null;
 return text(w.account)&&Number.isFinite(w.amount)&&w.amount>0;
}
function requestTransfer(p,r){
 check(r&&validWhat(p,r.what),'调拨申请的 what 须为 {assets:[编号]} 或 {account, amount}');
 check((r.from===null||text(r.from))&&(r.to===null||text(r.to))&&r.from!==r.to,'须写明出借方 from 和接收方 to，全局池用 null，且二者不同');
 if(r.from!==null)find(p,r.from);
 if(r.to!==null)find(p,r.to);
 check(text(r.why)&&text(r.need_by),'须写明理由 why 和最迟需要的时点 need_by');
 check(strings(r.evidence)&&r.evidence.length,'证据不足：evidence 须列出请求、核算或事件的编号');
 if(r.what.assets){
  const own=new Map(p.assets.map(a=>[a.id,a.owner]));
  for(const id of r.what.assets)check(own.has(id)&&own.get(id)===r.from,'资产 '+id+' 不存在，或不归出借方');
 }else{
  const a=findAccount(p,r.what.account),have=r.from===null?a.total-allotted(a)-(a.hold||0):a.allot[r.from]||0;
  check(r.what.amount<=have+1e-9,'出借方在「'+a.name+'」只有 '+round(have)+' '+a.unit);
 }
 const key=requestKey(p,r),same=(p.requests||[]).filter(x=>requestKey(p,x)===key);
 check(!same.some(x=>['pending','deferred'].includes(x.status)),'同一调拨已提交，尚未裁决。等待答复，不再申请');
 if(same.some(x=>x.status==='rejected')){
  const used=new Set(same.flatMap(x=>x.evidence));
  check(r.evidence.some(e=>!used.has(e))&&text(r.effect),'同一调拨已被驳回。没有新证据并说明它改变哪项裁决（effect）时保持驳回，换措辞或换方向号不算新申请');
 }
 const row={id:r.id||uid('R'),from:r.from,to:r.to,what:structuredClone(r.what),why:r.why.trim(),need_by:r.need_by.trim(),
  ...(text(r.return_by)?{return_by:r.return_by.trim()}:{}),...(text(r.effect)?{effect:r.effect.trim()}:{}),evidence:r.evidence,status:'pending',ruling:null};
 check(!(p.requests||[]).some(x=>x.id===row.id),'申请号重复');
 (p.requests=p.requests||[]).push(row);
 return {request:row.id,key,decider:'ORG',note:'跨方向调拨由方向协调裁决。未委托时由玩家决定'};
}
function moveWhat(p,what,from,to){
 if(what.assets)transfer(p,'assets',what.assets,to);
 else{
  const a=findAccount(p,what.account);
  if(from!==null){
   check((a.allot[from]||0)+1e-9>=what.amount,'出借方配额不足');
   a.allot[from]=round(a.allot[from]-what.amount,6);if(!a.allot[from])delete a.allot[from];
  }else check(a.total-allotted(a)-(a.hold||0)+1e-9>=what.amount,'共享账户空闲不足');
  if(to!==null)a.allot[to]=round((a.allot[to]||0)+what.amount,6);
 }
}
function ruleTransfer(p,id,{decision,by,text:why,amount,assets,wake}={}){
 const r=(p.requests||[]).find(x=>x.id===id);
 check(r,'找不到该调拨申请');
 check(['pending','deferred'].includes(r.status),'该申请已裁决（'+r.status+'），不能再次裁决');
 check(['approve','reject','amend','defer'].includes(decision)&&text(why),'decision 取 approve / reject / amend / defer，并写明理由 text');
 check(by==='player'||(by==='ORG'&&p.intent?.delegated?.includes('ORG')),'越权：跨方向调拨由玩家裁决。玩家在 intent.delegated 里委托 ORG 后，协调职责才能裁决');
 const applied={};
 if(decision==='defer'){check(wake&&typeof wake==='object','defer 须写明 wake');r.status='deferred'}
 else if(decision==='reject')r.status='rejected';
 else{
  const what=structuredClone(r.what);
  if(decision==='amend'){
   if(what.assets){check(Array.isArray(assets)&&assets.length&&assets.length<what.assets.length&&assets.every(a=>what.assets.includes(a)),'改案须给出原申请资产的一个真子集 assets');what.assets=assets}
   else{check(Number.isFinite(amount)&&amount>0&&amount<what.amount,'改案须给出小于原申请的正数 amount');what.amount=amount}
  }
  moveWhat(p,what,r.from,r.to);
  Object.assign(applied,{from:r.from,to:r.to,what});
  r.granted=what;r.status=decision==='amend'?'amended':'approved';
 }
 r.ruling={decision,by,text:why.trim(),...(wake?{wake}:{})};
 return {request:id,decision,by,text:r.ruling.text,...(applied.what?{applied}:{}),...(wake?{wake}:{})};
}
function returnTransfer(p,id){
 const r=(p.requests||[]).find(x=>x.id===id);
 check(r&&['approved','amended'].includes(r.status),'只有已批准的调拨可以归还');
 moveWhat(p,r.granted,r.to,r.from);
 r.status='returned';
 return {request:id,returned:r.granted,to:r.from};
}
/* Reorganisation with an explicit hand-over table. It wraps split / merge / retire and
   records, item by item, where tasks, assets, shared allotments, open and rejected
   requests, evidence history and model budget went. `inherit` lists old → new lineages for
   the decision ledger (ledger.inherit) so earlier attempts and refusals stay attached. */
function reorganize(p,spec){
 check(spec&&['split','merge','retire'].includes(spec.op),'op 取 split / merge / retire');
 const before={tasks:new Map(p.tasks.map(t=>[t.id,t.owner])),assets:new Map(p.assets.map(a=>[a.id,a.owner])),
  effort:Object.fromEntries(p.directions.filter(d=>d.strategy?.effort!=null).map(d=>[d.id,d.strategy.effort]))};
 const rec={op:spec.op,from:[],to:[],retired:[],heir:null,tasks:[],assets:[],conflicts:[],accounts:[],requests:[],l3:[],inherit:[],effort:null};
 const merged=[];
 let shared={accounts:[],requests:[]};
 if(spec.op==='split'){
  const c=spec.child||{};
  check(text(c.name)&&/^#[0-9a-f]{6}$/i.test(c.color||''),'拆分须给出子方向的 name 和 color');
  const child=direction(c.name,c.color,c.goals??[...find(p,spec.id).goals],c.id);
  split(p,spec.id,child,spec.region,spec.tasks||[],!!spec.carry);
  rec.from=[spec.id];rec.to=[spec.id,child.id];
  const zone=new Set(child.cells);
  for(const a of p.assets)if(a.owner===spec.id&&zone.has(cell(a.x,a.y)))
   rec.conflicts.push({asset:a.id,name:a.name,at:where(a),owner:spec.id,zone:child.id,issue:'位于子方向责任区内，仍归原方向。转交或保留由玩家决定'});
  rec.l3=[{id:spec.id,state:find(p,spec.id).strategy?'needs_review':'needs_l3'},{id:child.id,state:'needs_l3'}];
  rec.inherit=[{old:spec.id,new:child.id,what:'子方向继承原方向的复核依据和被拒记录，不继承 L3 和配比'}];
 }else if(spec.op==='merge'){
  const keep=find(p,spec.keep),gone=find(p,spec.retire);
  rec.effort={from:{[keep.id]:before.effort[keep.id]??null,[gone.id]:before.effort[gone.id]??null},
   suggested:before.effort[keep.id]!=null&&before.effort[gone.id]!=null?round(before.effort[keep.id]+before.effort[gone.id],3):null};
  shared=inheritShared(p,spec.retire,spec.keep);
  merge(p,spec.keep,spec.retire,spec.name||keep.name);
  // The same task carried by both directions becomes one entry: same level and same name.
  const seen=new Map;
  for(const t of [...p.tasks]){
   if(t.owner!==spec.keep)continue;
   const k=t.level+'|'+t.name.trim().replace(/\s+/g,' '),first=seen.get(k);
   if(!first){seen.set(k,t);continue}
   const [stay,drop]=before.tasks.get(first.id)===spec.keep||before.tasks.get(t.id)!==spec.keep?[first,t]:[t,first];
   stay.progress=Math.max(stay.progress,drop.progress);
   stay.parents=[...new Set([...stay.parents,...drop.parents,drop.id])];
   if(drop.note&&drop.note!==stay.note)stay.note=[stay.note,drop.note].filter(Boolean).join('\n');
   p.tasks.splice(p.tasks.indexOf(drop),1);seen.set(k,stay);
   merged.push({id:drop.id,into:stay.id});
  }
  rec.from=[spec.keep,spec.retire];rec.to=[spec.keep];rec.retired=[spec.retire];rec.heir=spec.keep;
  rec.l3=[{id:spec.keep,state:keep.strategy?'needs_review':'needs_l3'}];
  rec.inherit=[{old:spec.retire,new:spec.keep,what:'并入方继承被撤方向的复核依据、被拒记录和模型调用预算'}];
 }else{
  find(p,spec.id);
  rec.from=[spec.id];rec.retired=[spec.id];rec.heir=spec.heir??null;
  if(rec.heir!==null)check(rec.heir!==spec.id&&!!find(p,rec.heir),'继承方须为另一个方向');
  shared=inheritShared(p,spec.id,rec.heir);
  retire(p,spec.id);
  if(rec.heir!==null){
   for(const x of [...p.tasks,...p.assets])if(x.owner===null&&(before.tasks.get(x.id)===spec.id||before.assets.get(x.id)===spec.id))x.owner=rec.heir;
   rec.to=[rec.heir];rec.inherit=[{old:spec.id,new:rec.heir,what:'接收方继承被撤方向的复核依据、被拒记录和模型调用预算'}];
  }
 }
 const dead=new Set(rec.retired);
 for(const [id,from] of before.tasks){
  const m=merged.find(m=>m.id===id);
  if(m){rec.tasks.push({id,from,to:rec.heir,rule:'merge',into:m.into});continue}
  const now=p.tasks.find(t=>t.id===id).owner;
  if(now!==from||dead.has(from))rec.tasks.push({id,from,to:now,rule:now===null?'release':dead.has(from)?'inherit':'reassign'});
  else if(rec.from.includes(from))rec.tasks.push({id,from,to:now,rule:'keep'});
 }
 const moved=new Map;
 for(const a of p.assets){
  const from=before.assets.get(a.id);
  if(from===a.owner)continue;
  const k=from+'→'+a.owner,row=moved.get(k)||{from,to:a.owner,count:0,ids:[]};
  row.count++;row.ids.push(a.id);moved.set(k,row);
 }
 rec.assets=[...moved.values()].map(r=>({...r,re:force(p.assets.filter(a=>r.ids.includes(a.id))).re}));
 rec.accounts=shared.accounts;rec.requests=shared.requests;
 (p.reorgs=p.reorgs||[]).push(rec);
 const untouched=p.directions.filter(d=>!rec.to.includes(d.id)).map(d=>d.id);
 return {reorg:p.reorgs.length-1,...rec,unaffected:untouched};
}
// A retired direction's shared allotments and transfer requests follow the heir, or go back
// to the account when there is none. Never both, so nothing is reserved twice.
function inheritShared(p,id,heir){
 const out={accounts:[],requests:[]};
 for(const a of p.accounts||[]){
  const n=a.allot[id];
  if(n==null)continue;
  delete a.allot[id];
  if(heir!==null)a.allot[heir]=round((a.allot[heir]||0)+n,6);
  out.accounts.push({account:a.id,from:id,to:heir,amount:n});
 }
 for(const r of p.requests||[]){
  const hit=['from','to'].filter(k=>r[k]===id);
  if(!hit.length)continue;
  const was={from:r.from,to:r.to},open=['pending','deferred'].includes(r.status);
  for(const k of hit)r[k]=heir;
  r.origin=r.origin||was;
  if(open&&(r.from===r.to||heir===null))r.status='void';
  out.requests.push({id:r.id,was,now:{from:r.from,to:r.to},status:r.status});
 }
 return out;
}
function markMilestone(p,id,ms,state,evidence){
 const d=find(p,id),m=(d.strategy?.milestones||[]).find(m=>m.id===ms);
 check(m,'该方向的 L3 没有这个里程碑');
 check(MILESTONE_STATES.includes(state)&&state!=='open'&&text(evidence),'state 取 met / missed / void，并写明核验依据');
 m.state=state;m.evidence=evidence.trim();
 return {id,milestone:ms,state,phase:phaseEnded(d)};
}
/* Which directions need their L3 looked at again, and why. Neighbours of a changed
   direction are told, not re-planned. Only a change in the unassigned pool or in the
   shared accounts concerns the whole split of effort. */
const PART_NAMES={side:'阵营',zone:'责任区',goals:'L4 的优先级、条件或期限',axes:'轴线',own:'我方兵力或状态',enemy:'区内敌情',nodes:'玩家标注的节点',
 markers:'机场、铁路终点或工事',flanks:'相邻方向',outside:'区外敌军',depth:'敌军纵深',tasks:'任务进度',evidence:'补充的复核依据',constraints:'玩家硬约束'};
function reviewScope(p){
 const out={scope:'none',review:[],reuse:[],notify:[],floor:[],global:{pool:!!p.round?.poolBasis&&p.round.poolBasis!==poolKey(p),
  accounts:!!p.round?.accountsBasis&&p.round.accountsBasis!==accountsKey(p)}};
 const changed=new Set;
 for(const d of p.directions){
  if(!d.cells.length||!d.strategy){out.review.push({id:d.id,name:d.name,need:'l3',reasons:[{part:'missing',text:'尚未划定 L3'}]});changed.add(d.id);continue}
  const reasons=[],own=basis(p,d).own;
  if(d.strategy.basis!==basisKey(p,d)){
   const was=d.strategy.parts,now=basisParts(p,d);
   if(!was)reasons.push({part:'unknown',text:'依据已变，旧记录没有分项指纹，须整体核对'});
   else for(const k of new Set([...Object.keys(was),...Object.keys(now)]))if(was[k]!==now[k])reasons.push({part:k,text:PART_NAMES[k]||k});
  }
  const end=phaseEnded(d);
  if(end)reasons.push({part:'milestone',text:end==='met'?'必要里程碑全部达成，需设新阶段':'必要里程碑未能按期达成'});
  const below=Object.entries(d.strategy.floor||{}).filter(([k,v])=>own[k]<v).map(([k,v])=>({key:k,floor:v,have:own[k]}));
  if(below.length){out.floor.push({id:d.id,below});if(!reasons.some(r=>r.part==='floor'))reasons.push({part:'floor',text:'现有量低于 L3 规定的最低保留量'})}
  if(reasons.length){out.review.push({id:d.id,name:d.name,need:'review',reasons});changed.add(d.id)}
  else out.reuse.push(d.id);
 }
 for(const d of p.directions){
  if(changed.has(d.id)||!d.cells.length)continue;
  const near=basis(p,d).flanks.neighbours.map(n=>n.id).filter(id=>changed.has(id));
  if(near.length)out.notify.push({id:d.id,because:near,text:'相邻方向待复评。本方向依据未变，保留现有 L3'});
 }
 out.scope=out.global.pool||out.global.accounts?'global':out.review.length?'local':'none';
 return out;
}
function validatePlanning(p,ids,dirs){
 if(p.intent!=null)check(validIntent(p,p.intent),'玩家意图记录格式有误');
 if(p.accounts!=null){
  check(Array.isArray(p.accounts),'共享账户须为列表');
  const assets=new Set(p.assets.map(a=>a.id));
  for(const a of p.accounts){
   check(text(a.id)&&!ids.has(a.id)&&text(a.name)&&Object.hasOwn(ACCOUNT_KINDS,a.kind)&&text(a.unit)&&Number.isFinite(a.total)&&a.total>=0,'共享账户须有 id、name、kind、unit 和非负 total');
   ids.add(a.id);
   check(a.allot&&typeof a.allot==='object'&&Object.entries(a.allot).every(([d,v])=>dirs.has(d)&&Number.isFinite(v)&&v>0)&&Number.isFinite(a.hold??0)&&(a.hold??0)>=0,'共享账户的配额须指向已有方向，数量为正');
   check(allotted(a)+(a.hold||0)<=a.total+1e-9,'「'+a.name+'」的配额加保留超过总量，存在重复预留');
   check(a.assets==null||(Array.isArray(a.assets)&&a.assets.every(x=>assets.has(x))),'共享账户引用了未知资产');
   check(a.arrives==null||Number.isInteger(a.arrives.turn),'增援的 arrives 须含整数 turn');
  }
 }
 if(p.requests!=null){
  check(Array.isArray(p.requests)&&new Set(p.requests.map(r=>r.id)).size===p.requests.length,'调拨申请须为列表，编号不重复');
  for(const r of p.requests)check(text(r.id)&&validWhat(p,r.what)&&REQUEST_STATES.includes(r.status)&&[r.from,r.to].every(d=>d===null||dirs.has(d))&&strings(r.evidence),'调拨申请记录格式有误');
 }
 if(p.reorgs!=null)check(Array.isArray(p.reorgs)&&p.reorgs.every(r=>['split','merge','retire'].includes(r.op)&&Array.isArray(r.from)&&Array.isArray(r.to)&&Array.isArray(r.retired)),'重组记录格式有误');
 for(const d of p.directions)if(d.strategy?.milestones)check(d.strategy.milestones.every(m=>text(m.id)&&MILESTONE_STATES.includes(m.state)),'里程碑记录格式有误');
}
root.Plans={VERSION,W,H,N,ROLES,NODE_TYPES,NODE_SIDES,DERIVED,EVIDENCE_TYPES,addEvidence,cell,xy,uid,check,hash,area,ownerGrid,classify,force,nodes,basis,basisKey,stale,readiness,brief,template,replyTemplate,assign,
 upgrade,validate,direction,rewrite,task,node,demo,blank,refresh,find,transfer,paint,split,merge,combine,retire,update,palette,
 FLOOR_KEYS,MILESTONE_STATES,GOAL_STATES,GOAL_MOVES,ACCOUNT_KINDS,REQUEST_STATES,basisParts,review,reviewScope,markMilestone,goalState,goalOrder,editGoal,moveGoal,setIntent,
 constraintsFor,account,allot,accountView,requestTransfer,ruleTransfer,returnTransfer,reorganize,predecessors,successor};
})(globalThis);
