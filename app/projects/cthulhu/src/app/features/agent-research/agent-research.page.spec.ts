import {ComponentFixture, TestBed, fakeAsync, tick, discardPeriodicTasks} from '@angular/core/testing';
import {ActivatedRoute, Router, convertToParamMap} from '@angular/router';
import {of, Subject, throwError} from 'rxjs';
import {AgentResearchPage} from './agent-research.page';
import {ResearchApiService} from './research-api.service';
import {ResearchPeriodDetail, ResearchReport, ResearchReportItem, ResearchPrompt} from './research.models';

describe('AgentResearchPage', () => {
  let fixture: ComponentFixture<AgentResearchPage>;
  let api: jasmine.SpyObj<ResearchApiService>;
  const successful: ResearchReportItem = {run_id: 'run1', topic_id: 'muyuan', title: '牧原股份周期跟踪', category: 'company', status: 'succeeded', quality_status: 'data_incomplete'};
  const failed: ResearchReportItem = {run_id: 'run1', topic_id: 'copper', title: '铜产业周期', category: 'industry', status: 'failed', error: '来源获取超时'};
  const period: ResearchPeriodDetail = {period: '2026-W43', start_date: '2026-10-19', end_date: '2026-10-25', status: 'partial', completed: 1, total: 2, reports: [successful, failed]};
  const report: ResearchReport = {run_id: 'run1', topic_id: 'muyuan', title: successful.title, category: 'company', period: period.period, generated_at: '2026-10-27T18:00:00+08:00',
    report: {'生成时间': '2026-10-27T16:00:00+08:00', '总体判断': {'周期位置': '供给收缩仍需验证'}, '机会评估': {'当前机会': '成本改善但缺少价格确认'}, '入场观察': {'触发条件': '同口径连续观察'}, '指标跟踪': [{name: '商品猪售价', value: 12.3, unit: '元/公斤', observation_date: '2026-09-30', source_ids: ['S1'], quality: '未核验', status: '数据不足'}], '来源清单': [{'URL': 'https://example.org/filing'}]},
    artifacts: {}, validation: {passed: true, warnings: ['some cited sources have not been read in full by the model'], limitations: ['URL reachability does not prove a source supports the claim; numerical and textual evidence still require review.']}};
  beforeEach(() => {
    api = jasmine.createSpyObj('ResearchApiService', ['periods', 'period', 'report', 'prompt']);
    api.prompt.and.returnValue(of({run_id: 'run1', topic_id: 'muyuan', period: '2026-W43', query: {'任务': '冻结历史 query'}, documents: []}));
    api.periods.and.returnValue(of([period])); api.period.and.returnValue(of(period)); api.report.and.returnValue(of(report));
    TestBed.configureTestingModule({imports: [AgentResearchPage], providers: [
      {provide: ResearchApiService, useValue: api},
      {provide: Router, useValue: {navigate: jasmine.createSpy().and.returnValue(Promise.resolve(true))}},
      {provide: ActivatedRoute, useValue: {snapshot: {queryParamMap: convertToParamMap({})}}}
    ]});
    fixture = TestBed.createComponent(AgentResearchPage);
  });
  afterEach(() => fixture.destroy());
  it('groups the week, preserves failed topics, and prioritizes opportunity and entry evidence', () => {
    fixture.detectChanges();
    const text: string = fixture.nativeElement.textContent;
    expect(text).toContain('2026-10-19 — 2026-10-25'); expect(text).toContain('大盘'); expect(text).toContain('个股研究');
    expect(text).toContain('来源获取超时'); expect(text).toContain('数据不完整'); expect(text).toContain('不等于没有机会');
    const sections = fixture.componentInstance.sections().map(section => section.key);
    expect(sections.slice(0, 3)).toEqual(['总体判断', '机会评估', '入场观察']);
    expect(fixture.nativeElement.querySelectorAll('table tbody tr').length).toBe(1);
    expect(fixture.nativeElement.querySelector('table').textContent).toContain('12.3');
    expect(fixture.nativeElement.querySelector('table').textContent).toContain('2026-09-30');
    expect(fixture.nativeElement.querySelector('table').textContent).toContain('S1');
    expect(text).toContain('尚未完整读取原文');
    expect(fixture.componentInstance.quality('review_required')).toBe('证据待复核');
    expect(fixture.nativeElement.querySelector('a[href="https://example.org/filing"]')).not.toBeNull();
    fixture.componentInstance.openReport(failed); expect(api.report).toHaveBeenCalledTimes(1);
  });
  it('separates the research generation time from later archive publication', () => {
    fixture.detectChanges();
    const metadata = fixture.nativeElement.querySelector('.report-meta').textContent;
    expect(metadata).toContain('研究生成：2026-10-27 16:00');
    expect(metadata).toContain('归档发布：2026-10-27 18:00');
    const withoutClock = {...report, report: {'总体判断': '缺少原研究时钟'}};
    expect(fixture.componentInstance.researchGeneratedAt(withoutClock)).toBeNull();
  });
  it('preserves control-pending progress without treating it as a readable report or failure', () => {
    const pending: ResearchReportItem = {...failed, status: 'control_pending', error: 'worker control pending'};
    api.period.and.returnValue(of({...period, status: 'control_pending', reports: [successful, pending]}));
    fixture.detectChanges();
    const text: string = fixture.nativeElement.textContent;
    expect(text).toContain('等待执行控制恢复');
    expect(text).toContain('当前研究进度已保留');
    expect(text).not.toContain('worker control pending');
    expect(fixture.componentInstance.readable(pending)).toBeFalse();
  });
  it('keeps quota-waiting work visible and unreadable with the Beijing resume time', () => {
    const waiting: ResearchReportItem = {...failed, status: 'waiting_quota', error: 'quota exhausted', resume_after: '2026-10-28T00:00:00Z'};
    api.period.and.returnValue(of({...period, status: 'waiting_quota', resume_after: waiting.resume_after, reports: [successful, waiting]}));
    fixture.detectChanges();
    const text: string = fixture.nativeElement.textContent;
    expect(text).toContain('等待免费配额恢复');
    expect(text).toContain('10-28 08:00');
    expect(text).toContain('到期继续研究');
    expect(text).not.toContain('quota exhausted');
    expect(fixture.componentInstance.readable(waiting)).toBeFalse();
    fixture.componentInstance.openReport(waiting);
    expect(api.report).toHaveBeenCalledTimes(1);
  });
  it('does not allow an older report response to replace a newer selection', () => {
    const first = new Subject<ResearchReport>(), second = new Subject<ResearchReport>();
    api.report.and.returnValues(first, second);
    fixture.detectChanges();
    const other = {...successful, topic_id: 'zijin', title: '紫金矿业'};
    fixture.componentInstance.openReport(other);
    first.next(report);
    expect(fixture.componentInstance.selectedReport).toBeUndefined();
    second.next({...report, topic_id: other.topic_id, title: other.title});
    fixture.detectChanges();
    expect(fixture.componentInstance.selectedReport?.title).toBe('紫金矿业');
  });
  it('explains an empty catalog without inventing reports', () => {
    api.periods.and.returnValue(of([])); fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('第一期研究正在准备');
    expect(api.report).not.toHaveBeenCalled(); expect(api.period).not.toHaveBeenCalled();
  });
  it('retains the last report when a catalog refresh fails', () => {
    fixture.detectChanges(); api.periods.and.returnValue(throwError(() => new Error('offline')));
    fixture.componentInstance.refresh(); fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('已有内容已保留');
    expect(fixture.componentInstance.selectedReport?.topic_id).toBe('muyuan');
  });
  it('allows retry after a report archive read fails', () => {
    api.report.and.returnValue(throwError(() => new Error('offline'))); fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('重试读取');
    expect(fixture.componentInstance.selectedReport).toBeUndefined();
    api.report.and.returnValue(of(report)); fixture.componentInstance.openReport(successful); fixture.detectChanges();
    expect(fixture.componentInstance.reportError).toBe('');
    expect(fixture.componentInstance.selectedReport?.topic_id).toBe('muyuan');
  });
  it('nests complete report groups inside each collapsible week and preserves the reader when collapsed', () => {
    const oldItem = {...successful, run_id: 'old-run', topic_id: 'old-topic', title: '上周牧原'};
    const old = {...period, period: '2026-W42', start_date: '2026-10-12', end_date: '2026-10-18', reports: [oldItem]};
    api.periods.and.returnValue(of([period, old]));
    api.period.and.callFake(key => of(key === old.period ? old : period));
    fixture.detectChanges();
    const page = fixture.componentInstance;
    expect(fixture.nativeElement.querySelectorAll('.period-toggle').length).toBe(2);
    expect(fixture.nativeElement.querySelectorAll('.period-content').length).toBe(1);
    expect(fixture.nativeElement.textContent).not.toContain('本期研究');
    page.togglePeriod(old.period); fixture.detectChanges();
    expect(fixture.nativeElement.querySelectorAll('.period-content').length).toBe(2);
    expect(fixture.nativeElement.textContent).toContain('上周牧原');
    expect(page.selectedItem?.run_id).toBe('run1');
    page.togglePeriod(period.period); fixture.detectChanges();
    const collapsed: HTMLElement = fixture.nativeElement.querySelector('.period-section');
    expect(collapsed.querySelector('.period-content')).toBeNull();
    expect(collapsed.textContent?.trim()).toBe('2026-W43+');
    expect(page.selectedReport?.topic_id).toBe('muyuan');
  });
  it('loads the requested historical week and report from a deep link', () => {
    (TestBed.inject(ActivatedRoute).snapshot as any).queryParamMap = convertToParamMap({period: '2026-W42', topic: 'copper'});
    const older = {...period, period: '2026-W42', reports: [successful, {...failed, status: 'succeeded' as const}]};
    api.periods.and.returnValue(of([period, older])); api.period.and.returnValue(of(older));
    api.report.and.callFake((runId, topicId) => of({...report, period: older.period, topic_id: topicId}));
    fixture.detectChanges();
    expect(api.period).toHaveBeenCalledWith('2026-W42');
    expect(api.report).toHaveBeenCalledWith('run1', 'copper');
    expect(fixture.componentInstance.isExpanded('2026-W42')).toBeTrue();
    expect(fixture.componentInstance.isExpanded('2026-W43')).toBeFalse();
  });
  it('discovers a new week by polling without reopening collapsed weeks or changing the report', fakeAsync(() => {
    fixture.detectChanges(); const page = fixture.componentInstance;
    page.togglePeriod(period.period);
    const newer = {...period, period: '2026-W44', reports: []};
    api.periods.and.returnValue(of([newer, period]));
    tick(30000); fixture.detectChanges();
    expect(page.periods.length).toBe(2);
    expect(page.expandedPeriods.size).toBe(0);
    expect(page.selectedReport?.topic_id).toBe('muyuan');
    expect(api.report).toHaveBeenCalledTimes(1);
    expect(fixture.nativeElement.querySelectorAll('.period-content').length).toBe(0);
    fixture.destroy(); discardPeriodicTasks();
  }));
  it('keeps a week collapsed when its independent pending catalog load finishes', () => {
    const older = {...period, period: '2026-W42'};
    const response = new Subject<ResearchPeriodDetail>();
    api.periods.and.returnValue(of([period, older]));
    api.period.and.callFake(key => key === older.period ? response : of(period));
    fixture.detectChanges(); const page = fixture.componentInstance;
    page.togglePeriod(older.period); page.togglePeriod(older.period);
    response.next(older); fixture.detectChanges();
    expect(page.periodDetails[older.period].reports.length).toBe(2);
    expect(page.isExpanded(older.period)).toBeFalse();
    expect(page.selectedItem?.topic_id).toBe('muyuan');
  });
  it('shows the selected report frozen query and documents as safe readable text or JSON', () => {
    const original: ResearchPrompt = {run_id: 'run1', topic_id: 'muyuan', period: period.period, prompt_key: 'agent_research/original/prompt.json', query_sha256: 'query-hash', prompt_sha256: 'frozen-hash', schema_sha256: 'schema-hash', query: {'任务': 'old prompt <img src=x onerror=alert(1)>', '分层提示文件': []}, documents: [{object_key: 'agent_research/prompt/v1/p0/standard.json', sha256: 'document-hash', document: {'历史规范': 'original v1'}}]};
    api.prompt.and.returnValue(of(original)); fixture.detectChanges();
    expect(api.prompt).not.toHaveBeenCalled();
    fixture.componentInstance.setTab('prompt'); fixture.detectChanges();
    expect(api.prompt).toHaveBeenCalledWith('run1', 'muyuan');
    const text: string = fixture.nativeElement.textContent;
    expect(text).toContain('完整冻结 query'); expect(fixture.nativeElement.querySelector('.prompt-reader .supplement').open).toBeFalse(); expect(fixture.nativeElement.querySelector('.prompt-document').open).toBeFalse(); expect(text).toContain('old prompt <img'); expect(text).toContain('original v1');
    expect(text).toContain('query-hash'); expect(text).toContain('document-hash');
    expect(fixture.nativeElement.querySelector('.prompt-reader img')).toBeNull();
    fixture.componentInstance.promptFormat = 'json'; fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.raw-json').textContent).toContain('old prompt <img');
    expect(fixture.nativeElement.querySelector('.raw-json img')).toBeNull();
    fixture.componentInstance.setTab('report'); fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('article.report')).not.toBeNull();
    expect(api.report).toHaveBeenCalledTimes(1);
  });
  it('never substitutes current templates when a historical prompt is missing', () => {
    api.prompt.and.returnValue(throwError(() => new Error('missing historical query')));
    fixture.detectChanges(); fixture.componentInstance.setTab('prompt'); fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('不会使用当前模板替代');
    expect(fixture.componentInstance.selectedPrompt).toBeUndefined();
    expect(fixture.componentInstance.selectedReport?.topic_id).toBe('muyuan');
  });
  it('cancels older prompt loads when switching reports and rejects mismatched identities', () => {
    const first = new Subject<ResearchPrompt>(), second = new Subject<ResearchPrompt>();
    api.prompt.and.returnValues(first, second); fixture.detectChanges();
    const page = fixture.componentInstance; page.setTab('prompt');
    page.openReport({...successful, topic_id: 'zijin'});
    first.next({run_id: 'run1', topic_id: 'muyuan', period: period.period, query: 'old', documents: []});
    expect(page.selectedPrompt).toBeUndefined();
    second.next({run_id: 'wrong-run', topic_id: 'zijin', period: period.period, query: 'wrong identity', documents: []});
    expect(page.promptError).toContain('不匹配'); expect(page.selectedPrompt).toBeUndefined();
  });

});
