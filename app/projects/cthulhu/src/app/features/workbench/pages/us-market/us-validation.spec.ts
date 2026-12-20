import {USValidation} from './us-validation';

describe('Research validation',()=>{
  it('does not impute an unavailable comparator',()=>{
    const c=new USValidation();
    expect(c.score(null,4)).toBe('无法评价');
    expect(c.score(0,4)).toContain('0.0%');
  });
});
