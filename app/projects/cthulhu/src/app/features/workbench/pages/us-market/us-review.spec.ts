import {USReview} from './us-review';

describe('US research review journal',()=>{
  const key='chaos.us-research.review.v1';
  let old:string|null;
  beforeEach(()=>{old=localStorage.getItem(key);localStorage.removeItem(key);});
  afterEach(()=>{if(old!==null)localStorage.setItem(key,old);else localStorage.removeItem(key);});
  function register(){
    const c=new USReview();
    c.input={subject:'XYZ',source:'https://www.sec.gov/test',locator:'table 2',version:'v1',
      published:'2025-01-01T01:00Z',claim:'sales',question:'persistent?',alternative:'timing',
      test:'three filings',failure:'withdrawn',due:'2030-01-01T00:00Z'};
    c.approved=true;c.register();return c;
  }
  it('retains original evidence and forbids early success',()=>{
    const now=spyOn(Date,'now').and.returnValue(Date.parse('2026-02-01T00:00Z'));
    const c=register();
    c.choose(c.active[0]);c.support='https://www.sec.gov/check';c.note='checked';
    c.review('TRACKING');
    c.choose(c.active[0]);c.support='https://www.sec.gov/later';c.note='proof';c.observed='2030-01-02T00:00Z';
    c.review('SUPPORTED');
    expect(c.rows.length).toBe(2);
    now.and.returnValue(Date.parse('2030-01-03T00:00Z'));
    expect(c.overdue).toBe(1);
    c.review('SUPPORTED');
    expect(new USReview().active[0].state).toBe('SUPPORTED');
    expect(c.rows[0].state).toBe('PENDING');
  });
  it('records withdrawals separately and links corrections',()=>{
    spyOn(Date,'now').and.returnValue(Date.parse('2026-02-01T00:00Z'));
    const c=register();
    const original=c.active[0];
    c.choose(original);c.support='https://www.sec.gov/cancel';c.note='cancelled';
    c.review('WITHDRAWN');c.correct(c.active[0]);
    c.input={...original,version:'v2',claim:'new'};c.approved=true;c.register();
    expect(c.rows.map(r=>r.state)).toEqual(['PENDING','WITHDRAWN','PENDING']);
    expect(c.active.length).toBe(1);
    expect(c.active[0].parent).toBe(2);
  });
  it('leaves damaged storage untouched',()=>{
    localStorage.setItem(key,'broken');
    const c=register();
    expect(c.blocked).toBeTrue();
    expect(localStorage.getItem(key)).toBe('broken');
  });
});
