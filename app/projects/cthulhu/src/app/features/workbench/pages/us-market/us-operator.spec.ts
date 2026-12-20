import {USOperator} from './us-operator';

describe('System event workbench',()=>{
  it('requires an explicit feed check and never serializes credentials',()=>{
    const c=new USOperator();
    c.token='not-in-payload';
    c.action='CHECK';
    c.values={rule_id:'r',reason:'ok',reference:'origin',complete:true};
    expect(()=>c.payload()).toThrow();
    c.values['feed_gap']=false;
    c.preview();
    expect(c.local).not.toContain(c.token);
    expect(JSON.parse(c.local).feed_gap).toBeFalse();
    c.ngOnDestroy();
    expect(c.token).toBe('');
  });
});
