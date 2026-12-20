import {cards,score,USPractice} from './us-practice';

describe('US market timed practice',()=>{
  it('covers at least three examples per direction and three exceptional conditions',()=>{
    expect(cards.length).toBe(12);
    for(const direction of [0,1,2])expect(cards.filter(c=>c.key[0]===direction).length).toBeGreaterThanOrEqual(3);
    for(const code of [4,5,6])expect(cards.some(c=>c.key[3]===code)).toBeTrue();
  });
  it('requires five correct answers by the deadline',()=>{
    const item=cards[0];
    expect(score(item,item.key,30)).toBeTrue();
    expect(score(item,item.key,30.001)).toBeFalse();
    expect(score(item,item.key.slice(0,4),1)).toBeFalse();
  });
  it('cannot skip a card and resets answers without persisting a result',()=>{
    const c=new USPractice();
    c.start();
    expect(new Set(c.deck).size).toBe(12);
    const title=document.createElement('h3');
    c.next(title);
    expect(c.results.length).toBe(0);
    for(let i=0;i<12;i++){
      c.selected=c.current!.key.slice();
      c.next(title);
      expect(c.selected).toEqual([-1,-1,-1,-1,-1]);
    }
    expect(c.hits).toBe(12);
    expect(c.current).toBeUndefined();
    c.start();
    expect(c.hits).toBe(0);
  });
});
