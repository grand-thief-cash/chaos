"""
Base classes for corporate action download tasks (dividend, right_issue, etc.).

BaseCorporateActionParent (registered under the task's public TaskCode) resolves the
PhoenixA registry once, chunks the code list and plans one child per chunk, so a
full-market download reports `children N/M` progress and isolates per-chunk failures.

BaseCorporateActionTask (the child) subclasses define:
  - ACTION_TYPE: str
  - REPORT_PERIOD_FIELD: str  (SDK column for report year, e.g. 'REPORT_PERIOD' / 'RIGHTSISSUE_YEAR')
  - PROGRESS_FIELD: str       (SDK column for progress code, e.g. 'DIV_PROGRESS' / 'PROGRESS')
  - _sdk_call(info_data, code_list, cache_dir, **sdk_date_kwargs) -> result

Child ctx.params (set by the parent): code_list + chunk-scoped security_map; when
absent (standalone/manual run) the child resolves explicit symbols or the full
registry in one batch (legacy behavior).

Parent ctx.params:
  - symbols/exchanges: explicit subset
  - start_date: 'YYYY-MM-DD'  — announcement date start, mapped to SDK begin_date
  - end_date:   'YYYY-MM-DD'  — announcement date end, mapped to SDK end_date
  - codes_per_child: int (default 100)
  - child_timeout_seconds: number (default 900)
  - amazing_data_query_max_attempts / amazing_data_query_initial_backoff_seconds /
    amazing_data_query_max_backoff_seconds: bounded outer retries after the SDK's
    own immediate retries are exhausted

SDK parameter support (per AmazingData_development_guide.md V1.0.24):
  Both corporate action APIs (get_dividend, get_right_issue)
  accept: code_list (required), local_path, is_local, begin_date (optional), end_date (optional)

PhoenixA upserts are idempotent (ON CONFLICT UPDATE), safe for repeated calls.
"""
import os
from abc import abstractmethod
from typing import Any, Dict, List, Iterable

import AmazingData as ad
import pandas as pd

from artemis import consts
from artemis.consts import DeptServices
from artemis.core import TaskContext
from artemis.engines.task_engine.orchestrator_unit import OrchestratorUnit
from artemis.engines.task_engine.worker_unit import WorkerUnit
from artemis.engines.task_engine.download.zh.utils import get_security_map_for_task, get_sdk_date_kwargs, normalize_date_yyyymmdd
from artemis.engines.task_engine.download.zh.amazing_data_query_retry import (
    call_amazing_data_with_retry,
    forwarded_amazing_data_retry_params,
)


# Fields extracted as structured DB columns; excluded from data_json.
CORP_ACTION_METADATA_FIELDS = frozenset({
    'MARKET_CODE', 'ANN_DATE',
})

DEFAULT_CODES_PER_CHILD = 100
DEFAULT_CHILD_TIMEOUT_SEC = 900


class BaseCorporateActionParent(OrchestratorUnit):
    """Whole-market corporate action orchestrator: chunk the registry, plan children."""

    ACTION_TYPE: str = ""
    CHILD_TASK_CODE: str = ""

    def before_execute(self, ctx: TaskContext) -> None:
        from artemis.core.sdk.manager import sdk_mgr
        from artemis.consts import SDK_NAME

        try:
            sdk_mgr.get_sdk(SDK_NAME.AMAZING_DATA)
        except Exception as e:
            ctx.fail(f"failed to acquire AmazingData SDK: {e}", phase='before_execute')
            return

    def plan(self, ctx: TaskContext) -> List[Dict[str, Any]]:
        security_map = get_security_map_for_task(ctx)
        if not security_map:
            ctx.fail(f"empty security_map for {self.ACTION_TYPE} (check PhoenixA /api/v2/securities)", phase='plan')
            return []

        params = ctx.params or {}
        try:
            raw_chunk = params.get('codes_per_child')
            codes_per_child = min(max(int(raw_chunk if raw_chunk is not None else DEFAULT_CODES_PER_CHILD), 1), 2000)
            raw_timeout = params.get('child_timeout_seconds')
            child_timeout = float(raw_timeout) if raw_timeout is not None else DEFAULT_CHILD_TIMEOUT_SEC
        except (TypeError, ValueError) as e:
            ctx.fail(f"invalid chunk configuration for {self.ACTION_TYPE}: {e}", phase='plan')
            return []
        if child_timeout <= 0:
            ctx.fail("child_timeout_seconds must be positive", phase='plan')
            return []

        codes = list(security_map.keys())
        child_specs = []
        for start in range(0, len(codes), codes_per_child):
            chunk = codes[start:start + codes_per_child]
            child_specs.append({
                'key': self.CHILD_TASK_CODE,
                'params': {
                    'code_list': chunk,
                    'security_map': {code: security_map[code] for code in chunk},
                    'start_date': params.get('start_date'),
                    'end_date': params.get('end_date'),
                    **forwarded_amazing_data_retry_params(params),
                },
                'timeout_seconds': child_timeout,
            })

        ctx.logger.info({
            'event': f'{self.ACTION_TYPE}_plan_complete',
            'total_codes': len(codes),
            'codes_per_child': codes_per_child,
            'children': len(child_specs),
            'child_timeout_seconds': child_timeout,
            'run_id': ctx.run_id,
        })
        return child_specs


class BaseCorporateActionTask(WorkerUnit):
    """One chunk of a corporate action download (or a legacy standalone batch)."""

    ACTION_TYPE: str = ""
    REPORT_PERIOD_FIELD: str = ""  # SDK column name for the report year
    PROGRESS_FIELD: str = ""       # SDK column name for the progress code

    def before_execute(self, ctx: TaskContext) -> None:
        from artemis.core.sdk.manager import sdk_mgr
        from artemis.consts import SDK_NAME

        try:
            sdk_mgr.get_sdk(SDK_NAME.AMAZING_DATA)
        except Exception as e:
            ctx.fail(f"failed to acquire AmazingData SDK: {e}", phase='before_execute')
            return

        self._info_data = ad.InfoData()

    def execute(self, ctx):
        from artemis.core.config_manager import cfg_mgr

        task_engine_cfg = cfg_mgr.task_engine_config()
        # AmazingData concatenates local_path with its own relative folders;
        # preserve the required trailing separator explicitly.
        cache_dir = os.path.join(os.path.abspath(task_engine_cfg.amazing_data_cache_dir), "")
        os.makedirs(cache_dir, exist_ok=True)

        try:
            params = ctx.params or {}
            security_map = params.get('security_map')
            code_list = params.get('code_list')
            if code_list and isinstance(security_map, dict) and security_map:
                # Parent-planned chunk: registry already resolved, chunk-scoped map.
                code_list = [str(c) for c in code_list]
            else:
                # Standalone/manual run: resolve explicit symbols or the full
                # registry in one batch (legacy single-call behavior).
                security_map = get_security_map_for_task(ctx)
                if not security_map:
                    ctx.fail(f"empty security_map for {self.ACTION_TYPE} (check PhoenixA /api/v2/securities)", phase='execute')
                    return None
                code_list = list(security_map.keys())
            self._security_map = security_map

            # Convert our start_date/end_date to SDK begin_date/end_date
            sdk_date_kwargs = get_sdk_date_kwargs(ctx)

            ctx.logger.info({
                'event': f'{self.ACTION_TYPE}_execute_start',
                'code_count': len(code_list),
                'chunked_by_parent': bool(params.get('security_map')),
                'sdk_date_kwargs': sdk_date_kwargs,
                'run_id': ctx.run_id,
            })

            return call_amazing_data_with_retry(
                ctx,
                self.ACTION_TYPE,
                lambda: self._sdk_call(self._info_data, code_list, cache_dir, **sdk_date_kwargs),
            )
        except Exception as e:
            ctx.fail(f"fetch {self.ACTION_TYPE} failed: {e}", phase='execute')
            return None

    @abstractmethod
    def _sdk_call(self, info_data, code_list, cache_dir, **sdk_date_kwargs):
        """Call the specific SDK method. Override in subclass.

        sdk_date_kwargs may contain begin_date and/or end_date (int),
        mapped from our unified start_date/end_date params.
        """
        raise NotImplementedError

    def _normalize_result(self, result) -> Iterable[pd.DataFrame]:
        if isinstance(result, dict):
            return result.values()
        elif isinstance(result, pd.DataFrame):
            return [result]
        return []

    def _get_all_metadata_fields(self) -> frozenset:
        """All fields that become structured columns (excluded from data_json)."""
        extra = set()
        if self.REPORT_PERIOD_FIELD:
            extra.add(self.REPORT_PERIOD_FIELD)
        if self.PROGRESS_FIELD:
            extra.add(self.PROGRESS_FIELD)
        return CORP_ACTION_METADATA_FIELDS | extra

    def post_process(self, ctx: TaskContext, result) -> List[Dict[str, Any]]:
        processed = []
        skipped_empty_ann = 0
        skipped_no_security_id = 0
        frames = self._normalize_result(result)
        all_meta = self._get_all_metadata_fields()
        security_map = getattr(self, '_security_map', {})

        for df in frames:
            if not isinstance(df, pd.DataFrame) or df.empty:
                continue
            for row in df.to_dict('records'):
                symbol_val = row.get('MARKET_CODE', '')
                if pd.isna(symbol_val):
                    continue
                market_code = str(symbol_val).strip()
                if not market_code:
                    continue
                sec_info = security_map.get(market_code)
                if not sec_info:
                    # MARKET_CODE not in registry → cannot resolve security_id.
                    # Skip (Phase 3 orphan defense: registry is the only source).
                    skipped_no_security_id += 1
                    continue
                security_id = sec_info["security_id"]

                ann_date_val = row.get('ANN_DATE', '')
                ann_date = normalize_date_yyyymmdd('' if pd.isna(ann_date_val) else str(ann_date_val).strip())

                report_period_val = row.get(self.REPORT_PERIOD_FIELD, '') if self.REPORT_PERIOD_FIELD else ''
                report_period_raw = '' if pd.isna(report_period_val) else str(report_period_val).strip()
                report_period = normalize_date_yyyymmdd(report_period_raw)

                progress_val = row.get(self.PROGRESS_FIELD, '') if self.PROGRESS_FIELD else ''
                progress_code = '' if pd.isna(progress_val) else str(progress_val).strip()

                if not ann_date:
                    skipped_empty_ann += 1
                    continue

                # Build data_json from all non-metadata columns
                data_fields = {}
                for col, val in row.items():
                    if col in all_meta:
                        continue
                    if pd.isna(val):
                        continue
                    if hasattr(val, 'item'):
                        val = val.item()
                    data_fields[col] = val

                processed.append({
                    'security_id': security_id,
                    'source': consts.DataSource.DS_AMAZING_DATA.value,
                    'action_type': self.ACTION_TYPE,
                    'report_period': report_period,
                    'ann_date': ann_date,
                    'progress_code': progress_code,
                    'data_json': data_fields,
                })

        # Deduplicate by unique key (last occurrence wins).
        seen = {}
        for i, rec in enumerate(processed):
            key = (rec.get('security_id', 0), rec.get('source', ''),
                   rec.get('action_type', ''), rec.get('report_period', ''),
                   rec.get('ann_date', ''))
            seen[key] = i
        if len(seen) < len(processed):
            deduped = [processed[i] for i in sorted(seen.values())]
            ctx.logger.info({
                'event': f'{self.ACTION_TYPE}_dedup',
                'before': len(processed),
                'after': len(deduped),
                'run_id': ctx.run_id,
            })
            processed = deduped

        ctx.logger.info({
            'event': f'{self.ACTION_TYPE}_post_process_done',
            'total_records': len(processed),
            'skipped_empty_ann_date': skipped_empty_ann,
            'skipped_no_security_id': skipped_no_security_id,
            'run_id': ctx.run_id,
        })
        if skipped_empty_ann > 0:
            ctx.logger.warning({
                'event': f'{self.ACTION_TYPE}_skipped_empty_ann_date',
                'skipped_count': skipped_empty_ann,
                'run_id': ctx.run_id,
                'reason': 'ann_date is empty, skipping to avoid unique key collision',
            })
        if skipped_no_security_id > 0:
            ctx.logger.warning({
                'event': f'{self.ACTION_TYPE}_skipped_no_security_id',
                'skipped_count': skipped_no_security_id,
                'run_id': ctx.run_id,
                'reason': 'MARKET_CODE not in security_registry; ensure STOCK_ZH_A_LIST has upserted it',
            })
        return processed

    def sink(self, ctx, processed: List[Dict[str, Any]]):
        if not processed:
            ctx.logger.info({'event': f'{self.ACTION_TYPE}_sink_skip', 'reason': 'empty', 'run_id': ctx.run_id})
            return

        phoenixA_client = ctx.dept_http.get(DeptServices.PHOENIXA)

        batch_size = 500
        for i in range(0, len(processed), batch_size):
            batch = processed[i:i + batch_size]
            ok = phoenixA_client.upsert_corporate_actions(
                batch,
                data_source=consts.DataSource.DS_AMAZING_DATA.value,
                action_type=self.ACTION_TYPE,
                run_id=ctx.run_id,
            )
            if ok is False:
                ctx.fail(f"failed to sink {self.ACTION_TYPE} batch {i // batch_size} to phoenixA", phase='sink')
                return

        ctx.logger.info({
            'event': f'{self.ACTION_TYPE}_sink_done',
            'total_records': len(processed),
            'run_id': ctx.run_id,
        })

