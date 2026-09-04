"""
Base classes for financial statement download tasks (orchestrator + chunk children).

Eliminates duplication across balance_sheet, cashflow, income, profit_express, profit_notice tasks.

BaseFinancialStatementParent (registered under the task's public TaskCode) resolves
the PhoenixA registry once, chunks the code list and plans one child per chunk, so a
full-market download reports `children N/M` progress and isolates per-chunk failures
instead of one opaque multi-hour SDK call.

BaseFinancialStatementTask (the child) subclasses define:
  - STATEMENT_TYPE: str
  - SDK_METHOD_NAME: str
  - _sdk_call(info_data, code_list, cache_dir, **sdk_date_kwargs) -> result
  - (optional) _get_metadata_overrides(row) -> dict  for tasks with missing fields
  - (optional) _normalize_result(result) -> iterable of DataFrames

Child ctx.params (set by the parent):
  - code_list: list[str]  — this chunk's AmazingData codes
  - security_map: dict    — MARKET_CODE → {symbol, exchange, security_id} for the chunk
  When absent (standalone/manual run), the child falls back to resolving the full
  registry in one batch (legacy behavior).

Parent ctx.params:
  - symbols/exchanges: explicit subset (same semantics as before)
  - start_date: 'YYYY-MM-DD'  — reporting period start, mapped to SDK begin_date
  - end_date:   'YYYY-MM-DD'  — reporting period end, mapped to SDK end_date
  - codes_per_child: int (default 100)
  - child_timeout_seconds: number (default 900; the engine-wide 180s worker cap
    is far too tight for a whole-market SDK chunk)
  - amazing_data_query_max_attempts / amazing_data_query_initial_backoff_seconds /
    amazing_data_query_max_backoff_seconds: bounded outer retries after the SDK's
    own immediate retries are exhausted

SDK parameter support (per AmazingData_development_guide.md V1.0.24):
  All 5 financial APIs (balance_sheet, cash_flow, income, profit_express, profit_notice)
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


# Fields extracted as structured DB columns; everything else goes into data_json.
METADATA_FIELDS = frozenset({
    'MARKET_CODE', 'SECURITY_NAME', 'STATEMENT_TYPE', 'REPORT_TYPE',
    'REPORTING_PERIOD', 'ANN_DATE', 'ACTUAL_ANN_DATE', 'COMP_TYPE_CODE',
})

DEFAULT_CODES_PER_CHILD = 100
DEFAULT_CHILD_TIMEOUT_SEC = 900


class BaseFinancialStatementParent(OrchestratorUnit):
    """Whole-market financial statement orchestrator: chunk the registry, plan children."""

    STATEMENT_TYPE: str = ""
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
            ctx.fail(f"empty security_map for {self.STATEMENT_TYPE} (check PhoenixA /api/v2/securities)", phase='plan')
            return []

        params = ctx.params or {}
        try:
            raw_chunk = params.get('codes_per_child')
            codes_per_child = min(max(int(raw_chunk if raw_chunk is not None else DEFAULT_CODES_PER_CHILD), 1), 2000)
            raw_timeout = params.get('child_timeout_seconds')
            child_timeout = float(raw_timeout) if raw_timeout is not None else DEFAULT_CHILD_TIMEOUT_SEC
        except (TypeError, ValueError) as e:
            ctx.fail(f"invalid chunk configuration for {self.STATEMENT_TYPE}: {e}", phase='plan')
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
            'event': f'{self.STATEMENT_TYPE}_plan_complete',
            'total_codes': len(codes),
            'codes_per_child': codes_per_child,
            'children': len(child_specs),
            'child_timeout_seconds': child_timeout,
            'run_id': ctx.run_id,
        })
        return child_specs


class BaseFinancialStatementTask(WorkerUnit):
    """One chunk of a financial statement download (or a legacy standalone batch)."""

    # Subclasses MUST set these
    STATEMENT_TYPE: str = ""
    SDK_METHOD_NAME: str = ""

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
        # The vendor SDK concatenates local_path with "infodata/..." instead
        # of using os.path.join, so the separator is part of its input contract.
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
                    ctx.fail(f"empty security_map for {self.STATEMENT_TYPE} (check PhoenixA /api/v2/securities)", phase='execute')
                    return None
                code_list = list(security_map.keys())
            self._security_map = security_map

            # Convert our start_date/end_date to SDK begin_date/end_date
            sdk_date_kwargs = get_sdk_date_kwargs(ctx)

            ctx.logger.info({
                'event': f'{self.STATEMENT_TYPE}_execute_start',
                'code_count': len(code_list),
                'chunked_by_parent': bool(params.get('security_map')),
                'sdk_date_kwargs': sdk_date_kwargs,
                'run_id': ctx.run_id,
            })

            return call_amazing_data_with_retry(
                ctx,
                self.STATEMENT_TYPE,
                lambda: self._sdk_call(self._info_data, code_list, cache_dir, **sdk_date_kwargs),
            )
        except Exception as e:
            ctx.fail(f"fetch {self.STATEMENT_TYPE} failed: {e}", phase='execute')
            return None

    @abstractmethod
    def _sdk_call(self, info_data, code_list, cache_dir, **sdk_date_kwargs):
        """Call the specific SDK method. Override in subclass.

        sdk_date_kwargs may contain begin_date and/or end_date (int),
        mapped from our unified start_date/end_date params.
        """
        raise NotImplementedError

    def _normalize_result(self, result) -> Iterable[pd.DataFrame]:
        """Convert SDK result into an iterable of DataFrames.
        - dict of DataFrames (balance_sheet, cashflow, income): iterate values
        - single DataFrame (profit_express, profit_notice): wrap in list
        """
        if isinstance(result, dict):
            return result.values()
        elif isinstance(result, pd.DataFrame):
            return [result]
        else:
            return []

    def _get_metadata_overrides(self, row) -> Dict[str, Any]:
        """Override for tasks where some metadata fields are absent from SDK data.
        Returns partial dict to merge into the record.
        Default extracts all standard metadata fields.
        """

        def _str(val):
            if pd.isna(val):
                return ''
            return str(val).strip()

        def _int(val):
            if pd.isna(val):
                return 0
            try:
                return int(float(val))
            except (ValueError, TypeError):
                return 0

        return {
            'report_type': _str(row.get('REPORT_TYPE')),
            'statement_code': _str(row.get('STATEMENT_TYPE')),
            'security_name': _str(row.get('SECURITY_NAME')),
            'ann_date': normalize_date_yyyymmdd(_str(row.get('ANN_DATE'))),
            'actual_ann_date': normalize_date_yyyymmdd(_str(row.get('ACTUAL_ANN_DATE'))),
            'comp_type_code': _int(row.get('COMP_TYPE_CODE')),
        }

    def post_process(self, ctx: TaskContext, result) -> List[Dict[str, Any]]:
        processed = []
        frames = self._normalize_result(result)
        security_map = getattr(self, '_security_map', {})

        for df in frames:
            if not isinstance(df, pd.DataFrame) or df.empty:
                continue
            for row in df.to_dict('records'):
                symbol_val = row.get('MARKET_CODE', '')
                if pd.isna(symbol_val):
                    continue
                market_code = str(symbol_val).strip()
                sec_info = security_map.get(market_code)
                if not sec_info:
                    # MARKET_CODE not in registry → cannot resolve security_id.
                    # Skip (Phase 3 orphan defense: registry is the only source).
                    continue
                security_id = sec_info["security_id"]

                period_val = row.get('REPORTING_PERIOD', '')
                if pd.isna(period_val):
                    continue
                reporting_period = normalize_date_yyyymmdd(str(period_val).strip())
                if not reporting_period:
                    continue

                # Build data_json from all non-metadata columns
                data_fields = {}
                for col, val in row.items():
                    if col in METADATA_FIELDS:
                        continue
                    if pd.isna(val):
                        continue
                    if hasattr(val, 'item'):
                        val = val.item()
                    data_fields[col] = val

                record = {
                    'security_id': security_id,
                    'source': consts.DataSource.DS_AMAZING_DATA.value,
                    'statement_type': self.STATEMENT_TYPE,
                    'reporting_period': reporting_period,
                    'data_json': data_fields,
                }
                record.update(self._get_metadata_overrides(row))
                processed.append(record)

        # Deduplicate by unique key (last occurrence wins).
        # SDK may return duplicate rows for the same (security_id, reporting_period, report_type, statement_code).
        seen = {}
        for i, rec in enumerate(processed):
            key = (rec.get('security_id', 0), rec.get('source', ''),
                   rec.get('statement_type', ''), rec.get('reporting_period', ''),
                   rec.get('report_type', ''), rec.get('statement_code', ''))
            seen[key] = i
        if len(seen) < len(processed):
            deduped = [processed[i] for i in sorted(seen.values())]
            ctx.logger.info({
                'event': f'{self.STATEMENT_TYPE}_dedup',
                'before': len(processed),
                'after': len(deduped),
                'run_id': ctx.run_id,
            })
            processed = deduped

        ctx.logger.info({
            'event': f'{self.STATEMENT_TYPE}_post_process_done',
            'total_records': len(processed),
            'run_id': ctx.run_id,
        })
        return processed

    def sink(self, ctx, processed: List[Dict[str, Any]]):
        if not processed:
            ctx.logger.info({'event': f'{self.STATEMENT_TYPE}_sink_skip', 'reason': 'empty', 'run_id': ctx.run_id})
            return

        phoenixA_client = ctx.dept_http.get(DeptServices.PHOENIXA)

        batch_size = 500
        for i in range(0, len(processed), batch_size):
            batch = processed[i:i + batch_size]
            ok = phoenixA_client.upsert_financial_statements(
                batch,
                data_source=consts.DataSource.DS_AMAZING_DATA.value,
                statement_type=self.STATEMENT_TYPE,
                run_id=ctx.run_id,
            )
            if ok is False:
                ctx.fail(f"failed to sink {self.STATEMENT_TYPE} batch {i // batch_size} to phoenixA", phase='sink')
                return

        ctx.logger.info({
            'event': f'{self.STATEMENT_TYPE}_sink_done',
            'total_records': len(processed),
            'run_id': ctx.run_id,
        })

