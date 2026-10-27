import {CommonModule} from '@angular/common';
import {Component, Input} from '@angular/core';

@Component({
  selector: 'app-research-value', standalone: true, imports: [CommonModule],
  template: `
    <ng-template #node let-data let-level="level">
      <ng-container [ngSwitch]="kind(data)">
        <span *ngSwitchCase="'missing'" class="missing">数据不足 / 未提供</span>
        <ng-container *ngSwitchCase="'scalar'">
          <a *ngIf="safeLink(data) as link; else plain" [href]="link" target="_blank" rel="noopener noreferrer">{{text(data)}}</a>
          <ng-template #plain><span class="scalar">{{text(data)}}</span></ng-template>
        </ng-container>
        <ol *ngSwitchCase="'array'" class="values">
          <li *ngFor="let entry of array(data)"><ng-container *ngTemplateOutlet="node; context: {$implicit: entry, level: level + 1}"></ng-container></li>
          <li *ngIf="!array(data).length" class="missing">暂无记录</li>
        </ol>
        <dl *ngSwitchCase="'object'" class="fields" [class.deep]="level > 0">
          <div *ngFor="let entry of entries(data)" class="field">
            <ng-container *ngIf="level < 2 || kind(entry.value) === 'scalar' || kind(entry.value) === 'missing'; else nested">
              <dt>{{label(entry.key)}}</dt><dd><ng-container *ngTemplateOutlet="node; context: {$implicit: entry.value, level: level + 1}"></ng-container></dd>
            </ng-container>
            <ng-template #nested><details><summary>{{label(entry.key)}} <span class="hint">展开详情</span></summary>
              <ng-container *ngTemplateOutlet="node; context: {$implicit: entry.value, level: level + 1}"></ng-container>
            </details></ng-template>
          </div>
          <div *ngIf="!entries(data).length" class="missing">暂无记录</div>
        </dl>
      </ng-container>
    </ng-template>
    <ng-container *ngTemplateOutlet="node; context: {$implicit: value, level: 0}"></ng-container>
  `,
  styles: [`
    :host{display:block;min-width:0;color:#34435a;line-height:1.8}
    .scalar{white-space:pre-wrap;overflow-wrap:anywhere}.missing,.hint{color:#8592a7}
    .hint{font-size:12px;font-weight:400;margin-left:8px}a{overflow-wrap:anywhere;color:#176b9b}dl,dd{margin:0}
    .fields{display:grid;gap:12px}.field{min-width:0}dt{font-size:12px;font-weight:600;color:#697a90;margin-bottom:2px}
    .deep{border-left:2px solid #e9eef4;padding-left:14px;margin-top:5px}.values{padding-left:22px;margin:0;display:grid;gap:10px}
    .values>li::marker{color:#8796aa}details{border:1px solid #e8edf3;border-radius:8px;padding:8px 12px}
    summary{cursor:pointer;font-weight:500}details[open]>summary{margin-bottom:12px}
  `]
})
export class ResearchValueComponent {
  @Input() value: unknown;
  kind(value: unknown): 'missing'|'array'|'object'|'scalar' {
    if (value === null || value === undefined || value === '') return 'missing';
    if (Array.isArray(value)) return 'array';
    return typeof value === 'object' ? 'object' : 'scalar';
  }
  entries(value: unknown): {key: string; value: unknown}[] {
    return value && typeof value === 'object' && !Array.isArray(value) ? Object.entries(value).map(([key, item]) => ({key, value: item})) : [];
  }
  array(value: unknown): unknown[] { return Array.isArray(value) ? value : []; }
  label(key: string): string {
    const labels: Record<string, string> = {model_claimed_verification_status: '模型原始核验声明', evidence_ref: '执行证据归档路径', source_reviews: '来源证据复核', manual_review: '人工复核意见', publisher: '发布机构', supports: '支持的指标', execution_provenance: '原生执行记录', name: '名称', value: '数值', unit: '单位', observation_date: '统计日期', source_ids: '来源编号', source_id: '来源编号', quality: '数据质量', frequency: '频率', status: '状态', interpretation: '解释', reason: '判断理由', trigger: '触发条件', evidence_ids: '证据编号', counter_evidence: '反证', published_at: '发布日期', source_name: '来源名称', title: '标题', url: '原始链接', URL: '原始链接', verification_status: '核验状态', evidence_type: '证据类型', inputs: '计算输入', result: '计算结果', operation: '计算方法', confidence: '置信度', warnings: '待复核事项', limitations: '校验范围与限制', errors: '校验错误', passed: '程序检查是否通过', quality_status: '数据质量状态', program_link_check: '链接可访问性检查', calculation_checks: '计算复核', reachable: '是否可访问', status_code: 'HTTP 状态码', scope: '检查范围', error: '错误', recomputed: '程序复算结果', checked: '是否已检查'};
    return labels[key] ?? key;
  }
  text(value: unknown): string {
    const labels: Record<string, string> = {data_incomplete: '数据不完整', review_required: '证据待复核', unverified: '未核验', unknown: '未知', pct_change: '变化率', add: '加法', subtract: '减法', multiply: '乘法', divide: '除法'};
    return value === true ? '是' : value === false ? '否' : labels[String(value)] ?? String(value);
  }
  safeLink(value: unknown): string | null {
    if (typeof value !== 'string' || !/^https?:\/\/\S+$/i.test(value)) return null;
    try { const url = new URL(value); return ['https:', 'http:'].includes(url.protocol) ? url.href : null; } catch { return null; }
  }
}
