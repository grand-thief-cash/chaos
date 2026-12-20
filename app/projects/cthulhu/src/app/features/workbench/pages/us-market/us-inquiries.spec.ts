import {TestBed} from '@angular/core/testing';
import {USInquiries} from './us-inquiries';

describe('Locked research',()=>{
  it('separates an empty archive from evidence needs',()=>{
    const view=TestBed.createComponent(USInquiries);
    view.componentInstance.cross={cards:[],issuers:[],extra:{},gaps:[{topic:'RATES',fields:['real20']}]};
    view.componentInstance.docket={cards:[],months:[],gaps:{}};
    view.detectChanges();
    expect(view.nativeElement.textContent).toContain('实际利率 20 日变化');
    expect(view.nativeElement.textContent).toContain('暂无可跟踪');
  });
});
