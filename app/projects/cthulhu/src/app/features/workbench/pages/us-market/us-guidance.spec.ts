import {guidance, USGuidance} from './us-guidance';

describe('Company guidance, not analyst revisions',()=>{
  it('reproduces PRD 14.6 without publishing market breadth',()=>{
    const c=new USGuidance(); c.demo();
    expect(c.result!.valid).toBe(6);
    expect(c.result!.coverage).toBe(60);
    expect(c.result!.diffusion).toBeCloseTo(16.67,2);
    expect(c.result!.sufficient).toBeFalse();
    expect(c.result!.counts['DOWN']).toBe(2);
    expect(c.result!.counts['WITHDRAWN']).toBe(1);
    c.scope='sector';c.calculate();
    expect(c.result!.sufficient).toBeTrue();
  });
  it('respects availability and excludes withdrawal and changed basis',()=>{
    const prior='A|1|2026-06-01T00:00Z|2026-06-02T00:00Z|RANGE|FY26|0|0|https://example.org/a|p1';
    const now='A|2|2026-10-01T00:00Z|2026-10-02T00:00Z|RANGE|FY26|1|2|https://example.org/b|p2';
    const after='A|3|2026-10-04T00:00Z|2026-10-05T00:00Z|WITHDRAWN|FY26|||https://example.org/c|p3';
    const calc=(rows:string[],end='2026-10-04T18:00Z')=>guidance('A',rows.join('\n'),end,'market');
    expect(calc([prior,now,after]).details[0].change!.relative).toBeNull();
    expect(calc([prior,now,now,after]).counts['UP']).toBe(1);
    expect(calc([prior,now,after],'2026-10-06T00:00Z').diffusion).toBeNull();
    expect(calc([prior,now.replace('FY26','FY27')]).valid).toBe(0);
    expect(calc([prior,now],'2026-10-30T00:00Z').valid).toBe(0);
    expect(()=>guidance('A A',now,'2026-10-06T00:00Z','market')).toThrow();
  });
});
