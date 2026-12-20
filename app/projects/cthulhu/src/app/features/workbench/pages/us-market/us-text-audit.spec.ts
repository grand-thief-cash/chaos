import {audit} from './us-text-audit';

describe('Single reviewer extraction audit',()=>{
  const claim={key:'EPS',value:'1.25',unit:'USD/share',locator:'table 1'};
  const prediction={claims:[claim],criticalErrors:0,wrongMerges:0,cost:0,waitSeconds:1};
  function sample(){
    return {id:'A',source:'SEC',topic:'earnings',family:'a',category:'TABLE',split:'TEST' as const,
      published:'2021-02-01T00:00Z',retrieved:'2021-02-01T00:01Z',available:'2021-02-01T00:02Z',
      reviewed:'2021-02-02T01:00Z',disputed:false,rechecked:null,failed:false,gold:[claim],
      predictions:{RULE:prediction,MODEL:prediction,REVIEW:prediction}};
  }
  it('counts missing inputs and duplicates and does not inflate joint accuracy',()=>{
    const a=sample(),b={...sample(),id:'B',retrieved:null,available:null};
    b.predictions={RULE:{...prediction,claims:[]},MODEL:{...prediction,claims:[]},REVIEW:{...prediction,claims:[]}};
    a.predictions.MODEL={...prediction,claims:[{...claim,unit:'million'},claim]};
    const result=audit([a,b]).groups[0].scores[1];
    expect(result.expected).toBe(2);expect(result.matched).toBe(1);
    expect(result.joint).toBe(0);expect(result.duplicate).toBe(1);
    expect(result.median).toBe(120);expect(result.threshold).toBeFalse();
  });
  it('rejects family leakage, future availability and missing rechecks',()=>{
    expect(()=>audit([sample(),{...sample(),id:'B',split:'TRAIN'}])).toThrow();
    expect(()=>audit([{...sample(),available:'2099-03-01T01:00Z'}])).toThrow();
    expect(()=>audit([{...sample(),disputed:true}])).toThrow();
    expect(audit([sample()]).missing).toContain('NEGATION');
  });
});
