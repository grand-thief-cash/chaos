export type ResearchStatus = 'queued' | 'running' | 'succeeded' | 'partial' | 'failed' | 'skipped' | 'waiting_quota' | 'control_pending';
export interface ResearchPeriod { period: string; start_date: string; end_date: string; status: ResearchStatus; completed: number; total: number; generated_at?: string; resume_after?: string | null; }
export interface ResearchReportItem { run_id: string; topic_id: string; title: string; category: string; status: ResearchStatus; summary?: string; generated_at?: string; resume_after?: string | null; quality_status?: string; object_key?: string | null; error?: string; }
export interface ResearchPeriodDetail extends ResearchPeriod { reports: ResearchReportItem[]; }
export interface ResearchReport { run_id: string; topic_id: string; category: string; title: string; period: string; generated_at: string; report: Record<string, unknown>; artifacts: Record<string, unknown>; validation: Record<string, unknown>; }

/** Frozen execution input, independent of the current prompt template version. */
export interface ResearchPromptDocument { object_key?: string; key?: string; sha256?: string; document?: unknown; content?: unknown; [key: string]: unknown; }
export interface ResearchPrompt { run_id: string; topic_id: string; period: string; prompt_sha256?: string; schema_sha256?: string; prompt_key?: string; query_sha256?: string; query: unknown; documents: ResearchPromptDocument[]; [key: string]: unknown; }
