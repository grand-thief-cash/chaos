import {ComponentFixture, TestBed} from '@angular/core/testing';
import {ResearchValueComponent} from './research-value.component';
describe('ResearchValueComponent', () => {
  let fixture: ComponentFixture<ResearchValueComponent>;
  beforeEach(() => {TestBed.configureTestingModule({imports: [ResearchValueComponent]}); fixture = TestBed.createComponent(ResearchValueComponent);});
  it('renders nested evidence and missing values as readable facts', () => {
    fixture.componentInstance.value = {'供给判断': {'最新值': 0, '是否满足': false, '待核验': null}, '原始来源': ['https://example.org/report']};
    fixture.detectChanges();
    const text = fixture.nativeElement.textContent;
    expect(text).toContain('供给判断'); expect(text).toContain('0'); expect(text).toContain('否'); expect(text).toContain('数据不足 / 未提供');
    const link = fixture.nativeElement.querySelector('a');
    expect(link.getAttribute('href')).toBe('https://example.org/report');
    expect(link.getAttribute('rel')).toBe('noopener noreferrer');
  });
  it('distinguishes corrected source verification from the original model claim', () => {
    fixture.componentInstance.value = {source_id: 'S8', verification_status: '仅搜索摘要', model_claimed_verification_status: '已访问原文', source_reviews: [{evidence_ref: 'review.json', manual_review: ['原声明已根据原生证据更正']}]};
    fixture.detectChanges();
    const text = fixture.nativeElement.textContent;
    expect(text).toContain('仅搜索摘要');
    expect(text).toContain('模型原始核验声明');
    expect(text).toContain('来源证据复核');
    expect(text).toContain('执行证据归档路径');
    expect(text).toContain('人工复核意见');
  });
  it('escapes untrusted report HTML and never creates script-protocol links', () => {
    fixture.componentInstance.value = {'内容': '<img src=x onerror=alert(1)>', '链接': 'javascript:alert(1)'};
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('img')).toBeNull();
    expect(fixture.nativeElement.querySelector('a')).toBeNull();
    expect(fixture.nativeElement.textContent).toContain('<img');
    expect(fixture.componentInstance.safeLink('data:text/html,test')).toBeNull();
  });
});
