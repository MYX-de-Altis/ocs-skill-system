// Synthetic four-direction fixture. No player snapshot or save is required.
const centers = [[3820,4820],[3650,9230],[3820,13700],[2500,17600]];
globalThis.SNAPSHOT = {
  layout: 'gbcb-6.22-linked', side: 'Axis', source: 'synthetic-demo', sha: 'demo-only',
  assets: centers.flatMap(([x,y],i) => [
    {id:'unit-'+i, name:'Demo '+i+' ID', kind:'地面', x,y, state:{}},
    {id:'supply-'+i, name:'Demo supply '+i, kind:'补给', x,y, state:{T:4}}
  ]),
  enemy: centers.map(([x,y],i) => ({
    id:'other-'+i, name:'Demo '+i+' RD', kind:'地面', x:x+500,y, state:{}
  }))
};
