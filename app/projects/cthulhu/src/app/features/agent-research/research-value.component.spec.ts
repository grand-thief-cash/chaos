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
  it('escapes untrusted report HTML and never creates script-protocol links', () => {
    fixture.componentInstance.value = {'内容': '<img src=x onerror=alert(1)>', '链接': 'javascript:alert(1)'};
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('img')).toBeNull();
    expect(fixture.nativeElement.querySelector('a')).toBeNull();
    expect(fixture.nativeElement.textContent).toContain('<img');
    expect(fixture.componentInstance.safeLink('data:text/html,test')).toBeNull();
  });
});
