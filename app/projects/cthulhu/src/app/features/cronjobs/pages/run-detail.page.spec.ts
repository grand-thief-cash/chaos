import { TestBed } from '@angular/core/testing';
import { ActivatedRoute, provideRouter } from '@angular/router';
import { of } from 'rxjs';
import { NzMessageService } from 'ng-zorro-antd/message';
import { CronjobsApiService } from '../services/cronjobs-api.service';
import { RunDetailPageComponent } from './run-detail.page';

describe('LONGRUN detail', () => {
  it('shows collection and heartbeat before raw requests and requests a cooperative stop', () => {
    const row = {id: 91, task_id: 8, exec_type: 'LONGRUN', status: 'RUNNING',
      heartbeat_at: '2026-10-21T00:00:00Z', control_state: 'RUNNING', longrun_snapshot: {cycles: 4, interval_seconds: 300}};
    const api = jasmine.createSpyObj('CronjobsApiService', ['getRun', 'runProgress', 'cancelRun']);
    api.getRun.and.returnValue(of(row)); api.runProgress.and.returnValue(of(null)); api.cancelRun.and.returnValue(of({stop_requested: true}));
    const messages = jasmine.createSpyObj('NzMessageService', ['success', 'error']);
    TestBed.configureTestingModule({imports: [RunDetailPageComponent], providers: [provideRouter([]),
      {provide: ActivatedRoute, useValue: {snapshot: {paramMap: new Map([['id', '8'], ['runId', '91']])}}},
      {provide: CronjobsApiService, useValue: api}, {provide: NzMessageService, useValue: messages}]});
    const fixture = TestBed.createComponent(RunDetailPageComponent); fixture.detectChanges();
    const root: HTMLElement = fixture.nativeElement;
    expect(root.textContent).toContain('持续采集'); expect(root.textContent).toContain('300 秒');
    expect(root.textContent!.indexOf('心跳')).toBeLessThan(root.textContent!.indexOf('请求'));
    const button = Array.from(root.querySelectorAll('button')).find(b => b.textContent!.includes('停止采集'))!;
    button.click(); expect(api.cancelRun).toHaveBeenCalledWith(91);
    expect(messages.success).toHaveBeenCalledWith('已请求停止，等待工作线程退出');
    fixture.destroy();
  });
});
