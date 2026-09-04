// 运行时长展示工具：活跃/已结束 runs 页面共用。
// 已结束: end_time - start_time；未结束(或未开始): now - start_time。

/** 解析后端 RFC3339(Nano) 时间串；无效/空值返回 null。 */
function parseTime(v: string | null | undefined): Date | null {
  if (!v) return null;
  const d = new Date(v);
  return isNaN(d.getTime()) ? null : d;
}

/**
 * 计算某个 run 的运行时长（毫秒）。
 * - 已结束（有 end_time 且能解析）: end - start
 * - 进行中（有 start 无 end）: now - start
 * - 未开始 / 缺时间: null
 */
export function runDurationMs(run: { start_time?: string | null; end_time?: string | null }, now: Date = new Date()): number | null {
  const start = parseTime(run.start_time);
  if (!start) return null;
  const end = parseTime(run.end_time) ?? now;
  const ms = end.getTime() - start.getTime();
  return ms >= 0 ? ms : null;
}

/** 人性化格式：不足 1 分钟 -> "12s"；不足 1 小时 -> "23m 45s"；更长 -> "3h 04m"；超 1 天 -> "2d 5h"。 */
export function formatDuration(ms: number | null): string {
  if (ms === null || ms === undefined || isNaN(ms)) return '-';
  if (ms < 0) return '-';
  const totalSec = Math.floor(ms / 1000);
  const d = Math.floor(totalSec / 86400);
  const h = Math.floor((totalSec % 86400) / 3600);
  const m = Math.floor((totalSec % 3600) / 60);
  const s = totalSec % 60;
  if (d > 0) return `${d}d ${h}h`;
  if (h > 0) return `${h}h ${String(m).padStart(2, '0')}m`;
  if (m > 0) return `${m}m ${String(s).padStart(2, '0')}s`;
  return `${s}s`;
}

/** 页面上某一行 run 的时长文案；进行中的 run 会随 now 刷新。 */
export function runDurationText(run: { start_time?: string | null; end_time?: string | null }, now: Date = new Date()): string {
  return formatDuration(runDurationMs(run, now));
}
