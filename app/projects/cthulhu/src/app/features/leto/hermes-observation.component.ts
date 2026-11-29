import {CommonModule} from '@angular/common';
import {Clipboard} from '@angular/cdk/clipboard';
import {Component, Input, inject} from '@angular/core';

export interface Observation {
  call_id?: string;
  skill?: string;
  skill_file?: string;
  action?: string;
  query?: string;
  urls?: string[];
  sources?: {url: string; title?: string; error?: string}[];
  command?: string;
  command_hidden?: boolean;
  working_dir?: string;
  exit_code?: number;
  output?: string;
  error?: string;
  mcp?: boolean;
  server?: string;
  breakdown?: Record<string, number>;
  compression?: {before: number; after: number};
}

const PROMPT_PARTS: Record<string, string> = {
  system: '系统提示与规则',
  skill_index: 'Skill 目录',
  tool_schemas: '工具定义',
  mcp_schemas: 'MCP 工具定义',
  history: '历史消息与调用记录',
  current_user: '当前用户消息',
  tool_results: '工具返回内容',
};

@Component({
  selector: 'app-hermes-observation',
  standalone: true,
  imports: [CommonModule],
  templateUrl: './hermes-observation.component.html',
  styleUrl: './hermes-observation.component.scss',
})
export class HermesObservationComponent {
  @Input({required: true}) detail!: Observation;
  readonly promptParts = PROMPT_PARTS;
  copied = '';
  private readonly clipboard = inject(Clipboard);

  copy(text: string, field: string): void {
    this.copied = this.clipboard.copy(text) ? field : 'error';
  }
}
