import { PressureHistory } from '../models/pressure-history.model';
import { HttpClient, HttpContext, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable, catchError, of, forkJoin, switchMap, timer, filter, take, timeout, throwError } from 'rxjs';
import { environment } from '../../../../environments/environment';
import { USChartSeries, USRiskNoticeFeed, USRiskOverview } from '../models/us-risk.model';
import { SKIP_GLOBAL_ERROR_NOTIFICATION } from '../../../core/errors/error-notification.interceptor';

@Injectable({ providedIn: 'root' })
export class USRiskApiService {
  private readonly http = inject(HttpClient);

  refreshInputs(): Observable<unknown> {
    const base=environment.cronjobApiBase;
    return this.http.get<{items:{id:number;name:string}[]}>(base+'/tasks?limit=200').pipe(
      switchMap(result=>{
        const jobs=['us_risk_quotes_once','us_risk_daily_history'].map(name=>result.items.find(t=>t.name===name));
        if(jobs.some(j=>!j))return throwError(()=>new Error('采集任务不存在'));
        return forkJoin(jobs.map(job=>this.http.post<{run_id:number}>(base+'/tasks/'+job!.id+'/trigger',{})));
      }),
      switchMap(runs=>timer(0,2000).pipe(switchMap(()=>forkJoin(runs.map(run=>this.http.get<{status:string}>(base+'/runs/'+run.run_id)))),
        filter(rows=>rows.every(r=>['SUCCESS','FAILED','TIMEOUT','CANCELED','SKIPPED'].includes(r.status))),take(1),
        switchMap(rows=>rows.some(r=>['FAILED','TIMEOUT','CANCELED'].includes(r.status))?throwError(()=>new Error('采集失败')): [rows]))),timeout(120000));
  }
  getNotices(): Observable<USRiskNoticeFeed> {
    return this.http.get<USRiskNoticeFeed>(environment.aegisApiBase + '/api/v1/risk/us/notices', {
      params: new HttpParams().set('macro_events', 'true').set('policy_events', 'true').set('risk_signal', 'true'),
      context: new HttpContext().set(SKIP_GLOBAL_ERROR_NOTIFICATION, true),
    });
  }
  getOverview(): Observable<USRiskOverview> {
    return this.http.get<USRiskOverview>(environment.aegisApiBase + '/api/v1/risk/us/overview', {
      params: new HttpParams().set('macro_events', 'true').set('policy_events', 'true').set('risk_signal', 'true').set('macro_context', 'true'),
    });
  }
  getPressureHistory(days=30):Observable<PressureHistory> {
    return this.http.get<PressureHistory>(environment.aegisApiBase+'/api/v1/risk/us/pressure-history',{
      params:new HttpParams().set('days',days),context:new HttpContext().set(SKIP_GLOBAL_ERROR_NOTIFICATION,true)});
  }
  getCardSeries(): Observable<Record<string,USChartSeries|null>> {
    return forkJoin(Object.fromEntries(['VIX','US2Y','US10Y','US30Y','BRENT','DXY'].map(metric=>[metric,this.getSeries(metric,'daily',30).pipe(catchError(()=>of(null)))])));
  }
  getSeries(metric: string, frequency: 'daily'|'quote', days: number): Observable<USChartSeries> {
    const params = new HttpParams().set('metric', metric).set('frequency', frequency).set('days', days);
    return this.http.get<USChartSeries>(environment.aegisApiBase + '/api/v1/risk/us/series', {params});
  }
}
