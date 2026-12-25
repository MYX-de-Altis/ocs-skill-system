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
function basisKey(p,d){
 const zone=new Set(d.cells),inside=u=>zone.has(cell(u.x,u.y)),b=basis(p,d);
 const goals=p.goals.filter(g=>d.goals.includes(g.id)).map(g=>[g.id,g.name.trim(),g.active,g.priority,g.success?.trim()||'',g.due?.trim()||'']);
 const flanks=b.flanks.neighbours.map(n=>[n.id,n.border_cells]);
 return 'facts2:'+hash([p.side,[...zone].sort((a,b)=>a-b),sortedRows(goals),sortedRows(b.axes),
  troopFacts(p.assets.filter(u=>u.owner===d.id||inside(u))),troopFacts(p.enemy.filter(inside)),
  sortedRows(p.nodes.filter(inside).map(n=>[n.type,n.x,n.y,n.side,n.name.trim(),n.note?.trim()])),
  sortedRows(nodes(p).filter(n=>n.src==='marker'&&inside(n)).map(n=>[n.type,n.x,n.y,n.side])),
  sortedRows(flanks),b.flanks.enemy_outside_re,b.enemy_depth,
  sortedRows(taskFacts(p,d).map(t=>[t.level,t.name.trim(),t.progress])),d.evidence?.change||null]);
}
function stale(p,d){return !!d.strategy&&d.strategy.basis!==basisKey(p,d)}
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
   directions:p.directions.filter(d=>d.goals.includes(g.id)).map(d=>d.id)})),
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
  directions:Object.fromEntries(req.directions.map(d=>[d.id,{role:null,l3:'',serves:[],effort:null,objectives:[],pivot:'',flanks:'',supply:'',limits:[],review_when:[],alternatives:'',reason:''}])),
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
   for(const k of Object.keys(row))row[k]=k==='l3'?d.l3:d.strategy[k];
  }
 }
 return structuredClone(reply);
}
const strings=a=>Array.isArray(a)&&a.every(text);
function assign(p,reply){
 check(reply&&reply.kind==='l3-reply','不是 L3 答复文件');
 check(!p.round||reply.token!==p.round.token,'答复已过期，本轮已写入，请沿用当前 L3。');
 const req=brief(p);
 check(reply.token===req.token,'答复对应的请求已过期。方向、L4、兵力或节点有变化，请重新导出请求。');
 const ids=p.directions.map(d=>d.id);
 check(reply.directions&&Object.keys(reply.directions).length===ids.length&&ids.every(id=>reply.directions[id]),'每个方向必须恰有一份 L3');
 const mains=new Map,served=new Set;
 let sum=0;
 for(const d of p.directions){
  const r=reply.directions[d.id],tag='「'+d.name+'」';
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
 const gaps=[];
 for(const d of p.directions){
  const r=reply.directions[d.id],now=req.directions.find(x=>x.id===d.id).share.re;
  d.l3=r.l3.trim();
  d.strategy={by:'model',token:req.token,basis:basisKey(p,d),role:r.role,serves:r.serves,effort:r.effort,objectives:r.objectives,
   pivot:r.pivot,flanks:r.flanks,supply:r.supply,limits:r.limits,review_when:r.review_when,alternatives:r.alternatives,reason:r.reason};
  gaps.push({id:d.id,name:d.name,role:r.role,effort:r.effort,share_now:now,gap:round(r.effort-now,3)});
 }
 // Transfers stay proposals. Ownership changes only when the player moves assets.
 p.round={token:req.token,poolBasis:poolKey(p),deferred:reply.deferred,transfers:reply.transfers,notes:reply.notes||'',gaps};
 return {gaps,deferred:reply.deferred,transfers:reply.transfers};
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
 d.strategy={...(d.strategy||{}),by:'player',basis:basisKey(p,d)};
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
 const duplicate=p.history.some(h=>h.id===id&&text(h.evidence?.change)&&clean(h.evidence.change)===change);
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
 p.directions.splice(p.directions.indexOf(d),1);
}
function update(p,label,edit){
 const copy=structuredClone(p);
 const event=edit(copy)||{};
 copy.history.push({at:new Date().toISOString(),label,...event});
 return validate(copy);
}
root.Plans={VERSION,W,H,N,ROLES,NODE_TYPES,NODE_SIDES,DERIVED,EVIDENCE_TYPES,addEvidence,cell,xy,uid,check,hash,area,ownerGrid,classify,force,nodes,basis,basisKey,stale,readiness,brief,template,replyTemplate,assign,
 upgrade,validate,direction,rewrite,task,node,demo,blank,refresh,find,transfer,paint,split,merge,combine,retire,update,palette};
})(globalThis);
