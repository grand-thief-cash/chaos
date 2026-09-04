from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
import time
from typing import Any, Dict, List, Optional

from artemis.consts import DeptServices, TaskStatus
from artemis.core import TaskContext
from artemis.core.config_manager import cfg_mgr
from artemis.core.task_registry import registry
from .base import BaseTaskUnit


def _run_with_context(context, fn, *args, **kwargs):
    """Run fn with an explicitly propagated OpenTelemetry context in a worker thread."""
    try:
        from opentelemetry import context as otel_ctx
        token = otel_ctx.attach(context)
        try:
            return fn(*args, **kwargs)
        finally:
            otel_ctx.detach(token)
    except ImportError:
        return fn(*args, **kwargs)


class OrchestratorUnit(BaseTaskUnit):
    def plan(self, ctx: TaskContext) -> List[Dict[str, Any]]:
        """Return a list of child specs.
        Each spec should be: {"key": <child_task_code:str>, "params": <dict|None>}
        """
        raise NotImplementedError

    def _report_progress(self, ctx: TaskContext, message: Optional[str] = None):
        total = int(getattr(ctx, "children_total", 0) or 0)
        if total <= 0:
            return

        current = int(getattr(ctx, "children_completed", 0) or 0)

        cronjob_cli = None
        try:
            cronjob_cli = (getattr(ctx, 'dept_http', {}) or {}).get(DeptServices.CRONJOB)
        except Exception:
            cronjob_cli = None

        if cronjob_cli and hasattr(cronjob_cli, 'progress'):
            try:
                cronjob_cli.progress(ctx, current=current, total=total, message=message or f"children {current}/{total} done")
                return
            except Exception:
                pass

        if not cronjob_cli:
            return
        try:
            cronjob_cli.progress(current, total, message=message or f"children {current}/{total} done")
        except Exception:
            if ctx.logger:
                ctx.logger.warning({
                    'event': 'parent_progress_failed',
                    'current': current,
                    'total': total,
                    'run_id': ctx.run_id,
                })

    def _build_child_ctx(self, parent_ctx: TaskContext, child_task_code: str, child_params: Dict[str, Any], child_index: int) -> TaskContext:
        child_ctx: TaskContext = object.__new__(TaskContext)  # type: ignore

        child_run_id = f"{parent_ctx.run_id}:{child_index + 1}"
        child_ctx.task_meta = parent_ctx.task_meta.model_copy(update={'task_code': child_task_code, 'run_id': child_run_id})
        child_ctx.incoming_params = child_params or {}
        child_ctx.params = {}

        child_ctx.start_ts = time.time()
        child_ctx.end_ts = None
        # Inherit run_id so logs can be traced together easily, or keep distinct?
        # Usually child reuses parent run_id for grouping in logs, OR we append suffix.
        # But here we rely on task_meta which shares run_id.

        child_ctx.status = "PENDING"
        child_ctx.error = None
        child_ctx.failed_phase = None
        child_ctx.children_total = 0
        child_ctx.children_completed = 0
        child_ctx.stats = {}

        child_ctx.logger = parent_ctx.logger
        child_ctx.callback = getattr(parent_ctx, "callback", None)
        child_ctx.dept_http = getattr(parent_ctx, "dept_http", {}) # Pass clients down

        child_ctx.exec_cls = registry.get_task(child_task_code)
        if not child_ctx.exec_cls:
            raise ValueError(f"child task '{child_task_code}' not registered")

        return child_ctx

    def _validate_child_spec(self, spec: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(spec, dict):
            raise ValueError(f"child spec must be dict, got: {type(spec)}")
        key = spec.get('key')
        if not key or not isinstance(key, str):
            raise ValueError(f"child spec requires 'key' as str, got: {key!r}")
        params = spec.get('params') or {}
        if not isinstance(params, dict):
            raise ValueError(f"child spec 'params' must be dict, got: {type(params)}")
        validated = {'key': key, 'params': params}
        timeout_seconds = spec.get('timeout_seconds')
        if timeout_seconds is not None:
            try:
                timeout_seconds = float(timeout_seconds)
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"child spec 'timeout_seconds' must be a positive number, got: {timeout_seconds!r}"
                ) from exc
            if timeout_seconds <= 0:
                raise ValueError(
                    f"child spec 'timeout_seconds' must be a positive number, got: {timeout_seconds!r}"
                )
            validated['timeout_seconds'] = timeout_seconds
        return validated

    def _execute_strategy(self, ctx: TaskContext, phase_durations: Dict[str, int]) -> None:
        """Orchestrator strategy: plan -> loop children -> report progress."""

        # 1. Plan
        specs, d = self._run_phase(ctx, 'plan', self.plan, ctx)
        phase_durations['plan'] = d

        specs = specs or []
        if not isinstance(specs, list):
            raise ValueError(f"plan must return List[dict], got: {type(specs)}")

        validated_specs = [self._validate_child_spec(s) for s in specs]
        ctx.mark_child_total(len(validated_specs))
        ctx.stats['children_total'] = ctx.children_total
        ctx.stats['children_completed'] = ctx.children_completed

        try:
            child_interval_seconds = max(
                0.0,
                float((ctx.params or {}).get('child_interval_seconds') or 0),
            )
        except (TypeError, ValueError) as exc:
            raise ValueError('child_interval_seconds must be a non-negative number') from exc
        ctx.stats['child_interval_seconds'] = child_interval_seconds

        raw_continue = (ctx.params or {}).get('continue_on_child_failure', False)
        continue_on_child_failure = (
            raw_continue.strip().lower() in {'1', 'true', 'yes', 'on'}
            if isinstance(raw_continue, str)
            else bool(raw_continue)
        )
        max_child_failures = max(
            1,
            int((ctx.params or {}).get('max_child_failures') or 100),
        )
        max_consecutive_child_failures = max(
            1,
            int((ctx.params or {}).get('max_consecutive_child_failures') or 5),
        )
        child_failures: List[Dict[str, Any]] = []
        consecutive_child_failures = 0
        ctx.stats['children_succeeded'] = 0
        ctx.stats['children_failed'] = 0

        # Initial progress
        self._report_progress(ctx, message=f"children 0/{ctx.children_total} start")

        # 2. Execute Children
        loop_start = time.time()

        for idx, spec in enumerate(validated_specs):
            task_code = spec['key']
            child_params = dict(spec.get('params') or {})

            # Metadata propagation
            child_params.setdefault('_meta', {})
            if isinstance(child_params.get('_meta'), dict):
                child_params['_meta'].setdefault('parent_run_id', ctx.run_id)

            if ctx.logger:
                ctx.logger.info({
                    'event': 'child_start',
                    'child_index': idx,
                    'task_code': task_code,
                    'child_symbol': child_params.get('symbol'),
                    'child_security_id': child_params.get('security_id'),
                    'run_id': ctx.run_id,
                })

            child_ctx = None
            child_timed_out = False
            try:
                child_ctx = self._build_child_ctx(ctx, task_code, child_params, idx)
                child = child_ctx.exec_cls()

                # Run the child with timeout, propagating OTel trace context.
                # A spec may override the engine-wide default (whole-market SDK
                # chunks legitimately need far more than the generic cap).
                worker_task_timeout = (
                    float(spec['timeout_seconds'])
                    if spec.get('timeout_seconds')
                    else cfg_mgr.task_engine_config().worker_task_timeout
                )
                try:
                    from opentelemetry import context as otel_ctx
                    parent_otel_context = otel_ctx.get_current()
                except ImportError:
                    parent_otel_context = None

                pool = ThreadPoolExecutor(max_workers=1)
                future = None
                try:
                    if parent_otel_context is not None:
                        future = pool.submit(_run_with_context, parent_otel_context, child.run, child_ctx)
                    else:
                        future = pool.submit(child.run, child_ctx)
                    try:
                        future.result(timeout=worker_task_timeout)
                    except FuturesTimeout:
                        child_timed_out = True
                        future.cancel()
                        child_ctx.fail(
                            f"child task timed out after {worker_task_timeout}s",
                            phase='execute',
                        )
                        ctx.stats['timed_out_child_index'] = idx
                        if ctx.logger:
                            ctx.logger.warning({
                                'event': 'child_timeout',
                                'child_index': idx,
                                'task_code': task_code,
                                'child_symbol': child_params.get('symbol'),
                                'child_security_id': child_params.get('security_id'),
                                'timeout_s': worker_task_timeout,
                                'run_id': ctx.run_id,
                            })
                finally:
                    # ThreadPoolExecutor.__exit__ always waits for a running
                    # worker. On timeout that recreates the very hang the
                    # timeout is meant to bound, so abandon the worker here.
                    # Network-bound children must also carry their own socket
                    # timeout so the abandoned thread exits shortly afterward.
                    pool.shutdown(
                        wait=not child_timed_out,
                        cancel_futures=child_timed_out,
                    )

                if child_ctx.status != TaskStatus.SUCCESS.value or child_ctx.error:
                    raise RuntimeError(child_ctx.error)

                ctx.inc_child_completed()
                ctx.stats['children_completed'] = ctx.children_completed
                ctx.stats['children_succeeded'] += 1
                consecutive_child_failures = 0
                self._report_progress(ctx)

                if ctx.logger:
                    ctx.logger.info({
                        'event': 'child_success',
                        'child_index': idx,
                        'task_code': task_code,
                        'run_id': ctx.run_id,
                    })

                if child_interval_seconds > 0 and idx + 1 < len(validated_specs):
                    time.sleep(child_interval_seconds)
            except Exception as ce:
                # If a child fails, we log it but usually continue (or fail fast?)
                # Current design: fail parent if any child raises unhandled exception.
                # But BaseTaskUnit.run catches exceptions, so child.run() shouldn't raise unless severe error.
                # However, if child.run() swallows error, we check status.

                # FIX: check if child_ctx was initialized, otherwise ce happened before it
                status = child_ctx.status if child_ctx else "FAILED"
                error_msg = child_ctx.error if child_ctx else str(ce)

                if status != "SUCCESS":
                    failure_msg = f"Child task {task_code} failed at index {idx}: {error_msg}"
                    if continue_on_child_failure and child_ctx and not child_timed_out:
                        consecutive_child_failures += 1
                        failure = {
                            'child_index': idx,
                            'task_code': task_code,
                            'symbol': child_params.get('symbol'),
                            'security_id': child_params.get('security_id'),
                            'index_codes': child_params.get('index_codes'),
                            'error': str(error_msg),
                        }
                        child_failures.append(failure)
                        ctx.stats['children_failed'] = len(child_failures)
                        ctx.stats['child_failures'] = child_failures[:100]
                        ctx.stats['consecutive_child_failures'] = (
                            consecutive_child_failures
                        )

                        if (
                            len(child_failures) >= max_child_failures
                            or consecutive_child_failures
                            >= max_consecutive_child_failures
                        ):
                            ctx.fail(
                                f"child failure circuit breaker opened after "
                                f"{len(child_failures)} total and "
                                f"{consecutive_child_failures} consecutive failures; "
                                f"latest: {failure_msg}",
                                phase='execution_loop',
                            )
                            raise RuntimeError(ctx.error)

                        ctx.inc_child_completed()
                        ctx.stats['children_completed'] = ctx.children_completed
                        self._report_progress(
                            ctx,
                            message=(
                                f"children {ctx.children_completed}/"
                                f"{ctx.children_total} done; "
                                f"failures {len(child_failures)}"
                            ),
                        )
                        if ctx.logger:
                            ctx.logger.warning({
                                'event': 'child_skipped_after_failure',
                                **failure,
                                'failure_count': len(child_failures),
                                'consecutive_failure_count': (
                                    consecutive_child_failures
                                ),
                                'run_id': ctx.run_id,
                            })
                        if (
                            child_interval_seconds > 0
                            and idx + 1 < len(validated_specs)
                        ):
                            time.sleep(child_interval_seconds)
                        continue

                    ctx.fail(failure_msg, phase='execution_loop')
                    # Policy: Fail parent if child failed? Or partial success?
                    # Let's re-raise to fail parent for now to correspond to legacy behavior (conceptually)
                    raise RuntimeError(ctx.error)

        phase_durations['execution_loop'] = int((time.time() - loop_start) * 1000)

        # 3. Post-loop stats
        ctx.stats['children_total'] = ctx.children_total
        ctx.stats['children_completed'] = ctx.children_completed

        raw_fail_after = (ctx.params or {}).get(
            'fail_after_child_failures', False,
        )
        fail_after_child_failures = (
            raw_fail_after.strip().lower() in {'1', 'true', 'yes', 'on'}
            if isinstance(raw_fail_after, str)
            else bool(raw_fail_after)
        )
        if child_failures and fail_after_child_failures:
            failed_indexes = [failure['child_index'] for failure in child_failures]
            ctx.fail(
                f"{len(child_failures)} child task(s) failed after all "
                f"remaining children were attempted; indexes={failed_indexes}",
                phase='execution_loop',
            )
            raise RuntimeError(ctx.error)
