import {USReview,peerOutcome} from './us-review';

describe('US research review journal',()=>{
  const key='chaos.us-research.review.v1';
  let old:string|null;
  beforeEach(()=>{old=localStorage.getItem(key);localStorage.removeItem(key);});
  afterEach(()=>{if(old!==null)localStorage.setItem(key,old);else localStorage.removeItem(key);});
  it('distinguishes unparsed topics from negative evidence',()=>{
    const view=new USReview();
    const row={topic:'FINANCING',target:'DIFFICULTY',hits:0,percent:null,silent:0,cases:[],denominator:0};
    expect(view.themeShare(row,5)).toBe('无可解析样本');
    expect(view.themeShare({...row,denominator:2,percent:0,silent:1},5)).toContain('0 / 2 家 · 0%');
  });
  function register(){
    const c=new USReview();
    c.input={subject:'XYZ',source:'https://www.sec.gov/test',locator:'table 2',version:'v1',
      published:'2025-01-01T01:00Z',claim:'sales',question:'persistent?',alternative:'timing',
      test:'three filings',failure:'withdrawn',due:'2030-01-01T00:00Z'};
    c.approved=true;c.register();return c;
  }
  it('locks model and report identity only on human registration and protects pending drafts',()=>{
    const c=new USReview();
    spyOn(Date,'now').and.returnValue(Date.parse('2026-12-20T00:00Z'));
    c.editor={nativeElement:document.createElement('details')};
    const question={title:'why',topic:'CREDIT',main:'lag',rival:'mix',boundary:'unknown',tags:[],
      test:'next five spreads',invalidation:'divergence',sources:[{key:'F',label:'statement',ref:'doc'}]};
    const card={question,session:'2026-12-18',snapshot:'digest',version:'questions-v1',
      rules:'rc4',model:'model / session',source:'https://www.federalreserve.gov/'};
    c.fromResearch(card);
    expect(c.input.claim).toBe('');
    expect(c.rows.length).toBe(0);
    c.fromResearch({...card,snapshot:'different'});
    expect(c.error).toContain('未覆盖');
    c.input.claim='verified';c.input.published='2026-12-01T00:00Z';c.input.due='2030-01-01T00:00Z';
    c.approved=true;c.register();
    expect(c.rows[0].rule).toBe('rc4 · questions-v1 · CREDIT · model / session · digest');
    expect(c.rows[0].state).toBe('PENDING');
  });
  it('keeps overdue reviews visible and separately counts same-day reviews',()=>{
    const now=spyOn(Date,'now').and.returnValue(Date.parse('2026-02-01T00:00Z'));
    const c=register();
    c.choose(c.active[0]);c.support='https://www.sec.gov/t';c.note='checked';c.review('TRACKING');
    now.and.returnValue(Date.parse('2030-01-02T00:00Z'));
    expect(c.recentReviews.length).toBe(1);
    c.onlyChallenges=true;
    expect(c.recentReviews.length).toBe(0);
    c.choose(c.active[0]);c.support='https://www.sec.gov/end';c.note='opposite';c.observed='2030-01-01T23:00Z';
    c.review('REJECTED');
    expect(c.recentReviews[0].state).toBe('REJECTED');
    expect(c.evidenceGroups[0].due).toBe(1);
    expect(c.evidenceGroups[0].onTime).toBe(0);
  });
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
  it('restores review history only in an empty profile',async()=>{
    spyOn(Date,'now').and.returnValue(Date.parse('2026-02-01T00:00Z'));
    const c=register();
    c.choose(c.active[0]);c.support='https://www.sec.gov/check';c.note='checked';
    c.review('TRACKING');
    const file=new File([JSON.stringify(c.rows)],'evidence.json');
    await c.restore(file);
    expect(c.error).toContain('恢复失败');
    localStorage.removeItem(key);
    const reader=new USReview();
    await reader.restore(file);
    expect(reader.rows.length).toBe(2);
    expect(reader.monthly[0].total).toBe(1);
    expect(reader.monthly[0].counts.get('TRACKING')).toBe(1);
  });
  it('rejects changed sources masquerading as a review',async()=>{
    const c=register();
    c.choose(c.active[0]);c.support='https://www.sec.gov/check';c.note='checked';
    c.review('TRACKING');
    c.rows[1].source='https://example.org';
    localStorage.removeItem(key);
    await new USReview().restore(new File([JSON.stringify(c.rows)],'bad.json'));
    expect(localStorage.getItem(key)).toBeNull();
  });
  it('leaves damaged storage untouched',()=>{
    localStorage.setItem(key,'broken');
    const c=register();
    expect(c.blocked).toBeTrue();
    expect(localStorage.getItem(key)).toBe('broken');
  });
});

describe('SEC filing drafts',()=>{
  it('drafts competing explanations without confirming a claim or approval',()=>{
    const c=new USReview();
    const editor=document.createElement('details');
    editor.scrollIntoView=()=>{};
    c.draftStudy({symbol:'A',source:'https://www.sec.gov/Archives/edgar/data/1/a.htm',
      status:'REVIEW_REQUIRED',accession:'abc',digest:'def'},
      {topic:'ORDERS',cue:'NEGATED',locator:'block 1',main:'SUPPLY',rival:'TIMING',
       created:'today',evidence:'id',status:'MATCHED'},editor);
    expect(c.input.question).toContain('供应');
    expect(c.input.alternative).toContain('交付');
    expect(c.input.claim).toBe('');
    expect(c.approved).toBeFalse();
  });
  it('keeps the original draft and requires fresh confirmation',()=>{
    const c=new USReview();
    const editor=document.createElement('details');
    const row={symbol:'PFE',status:'REVIEW_REQUIRED',accession:'a',digest:'v1',
      source:'https://www.sec.gov/Archives/edgar/data/78003/item.htm',form:'8-K'};
    c.approved=true;
    c.prepare(row,editor);
    expect(c.approved).toBeFalse();
    expect(editor.open).toBeTrue();
    expect(c.input.published).toBe('');
    expect(c.input.claim).toBe('');
    c.prepare({...row,symbol:'MSFT'},editor);
    expect(c.input.subject).toBe('PFE');
    expect(c.error).toBeTruthy();
  });
});

describe('Order review',()=>{
  it('requires two independent explicit statements in the locked window',()=>{
    const a={view:'DELAY' as const,source:'https://example.com/a',disclosed:'2026-02-02',locator:'p1'};
    const b={...a,source:'https://example.com/b'};
    const silent={...a,view:'SILENT' as const};
    const stable={...b,view:'STABLE' as const};
    const start=Date.parse('2026-02-01'),end=Date.parse('2026-04-02');
    expect(peerOutcome([a,silent,silent],start,end)).toBe('INSUFFICIENT');
    expect(peerOutcome([a,a,silent],start,end)).toBe('INSUFFICIENT');
    expect(peerOutcome([a,b,silent],start,end)).toBe('SUPPORTED');
    expect(peerOutcome([a,stable,silent],start,end)).toBe('MIXED');
    expect(peerOutcome([{...stable,source:a.source},stable,silent],start,end)).toBe('REJECTED');
    expect(peerOutcome([a,{...b,disclosed:'2026-04-03'},silent],start,end)).toBe('INSUFFICIENT');
  });
});
