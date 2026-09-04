import time
from typing import Any, Dict

from artemis.consts import TaskStatus
from artemis.core import cfg_mgr
from artemis.core.context import TaskContext


class BaseTaskUnit:
    def parameter_check(self, ctx: TaskContext):
        # validate required params; override in child
        pass

    def load_dynamic_parameters(self, ctx: TaskContext) -> Dict[str, Any]:
        # fetch dynamic params from sources; override
        return {}























    def merge_parameters(self, ctx: TaskContext):
        # merge defaults + variant + incoming + dynamic
        default_cfg = cfg_mgr.task_default(ctx.task_code)
        # strict policy: task_variant may raise; let it bubble to fail the phase
        variant_cfg = cfg_mgr.task_variant(ctx.task_code, ctx.incoming_params)
        ctx.params = {**default_cfg, **variant_cfg, **ctx.incoming_params, **ctx.params}
        if ctx.logger:
            ctx.logger.info({'event': 'merge_parameters', 'params_keys': list(ctx.params.keys()), 'run_id': ctx.run_id})

    def before_execute(self, ctx: TaskContext):
        # optional hook
        pass

    def execute(self, ctx: TaskContext) -> Any:
        # main work; override
        return None

    def post_process(self, ctx: TaskContext, result: Any) -> Any:
        return result

    def sink(self, ctx: TaskContext, processed: Any):
        # write side effects; override
        pass

    def finalize(self, ctx: TaskContext):
        """Final hook after sink: safe place to set ctx.stats or emit final metrics."""
        pass

    def _run_phase(self, ctx: TaskContext, name: str, fn, *args, **kwargs):
        """Run a single phase with unified logging & timing.
        Returns (result, duration_ms). Exceptions propagate upward after logging.
        """
        start = time.time()
        if ctx.is_cancel_requested():
            raise RuntimeError("task cancellation requested")
        if ctx.logger:
            ctx.logger.debug({'event': 'phase', 'phase': name, 'action': 'enter', 'run_id': ctx.run_id})
        try:
            result = fn(*args, **kwargs)
            if ctx.has_failed():
                raise RuntimeError(ctx.error)
        except Exception as e:
            ctx.fail(e, phase=name)
            raise
        duration_ms = int((time.time() - start) * 1000)
        if ctx.logger:
            ctx.logger.info({'event': 'phase', 'phase': name, 'action': 'ok', 'duration_ms': duration_ms, 'run_id': ctx.run_id})
        return result, duration_ms

    def _pre_run(self, ctx: TaskContext, phase_durations: Dict[str, int]) -> None:
        """Standard preparation phases: checks, loading params, setup."""
        # parameter_check
        _, d = self._run_phase(ctx, 'parameter_check', self.parameter_check, ctx)
        phase_durations['parameter_check'] = d
        # load_task_config (merge)
        _, d = self._run_phase(ctx, 'load_task_config', self.merge_parameters, ctx)
        phase_durations['load_task_config'] = d
        # load_dynamic_parameters
        # Fan-out parents pass an already-resolved singleton collection to each
        # child. Re-running registry/watermark discovery inside the child would
        # expand it back to the full collection and duplicate every download.
        if (ctx.params or {}).get('_orchestrator_prepared_params'):
            phase_durations['load_dynamic_parameters'] = 0
            for key, value in (
                (ctx.params or {}).get('_orchestrator_worker_state') or {}
            ).items():
                setattr(self, key, value)
            if ctx.logger:
                ctx.logger.info({
                    'event': 'load_dynamic_parameters_skipped',
                    'reason': 'orchestrator_prepared_params',
                    'run_id': ctx.run_id,
                })
        else:
            _, d = self._run_phase(ctx, 'load_dynamic_parameters', self.load_dynamic_parameters, ctx)
            phase_durations['load_dynamic_parameters'] = d
        # before_execute
        _, d = self._run_phase(ctx, 'before_execute', self.before_execute, ctx)
        phase_durations['before_execute'] = d

    def _execute_strategy(self, ctx: TaskContext, phase_durations: Dict[str, int]) -> None:
        """Strategy hook. Default behavior is execution worker (execute->process->sink).
        Override this in OrchestratorTaskUnit to do plan->loop.
        """
        # execute
        res, d = self._run_phase(ctx, 'execute', self.execute, ctx)
        phase_durations['execute'] = d
        if getattr(ctx, 'status', None) == TaskStatus.SKIPPED.value:
            return
        # post_process
        processed, d = self._run_phase(ctx, 'post_process', self.post_process, ctx, res)
        phase_durations['post_process'] = d
        # sink
        _, d = self._run_phase(ctx, 'sink', self.sink, ctx, processed)
        phase_durations['sink'] = d

    def _post_run(self, ctx: TaskContext, phase_durations: Dict[str, int]) -> None:
        """Finalization phases."""
        # finalize (no result expected)
        _, d = self._run_phase(ctx, 'finalize', self.finalize, ctx)
        phase_durations['finalize'] = d

    def run(self, ctx: TaskContext):
        ctx.set_status(TaskStatus.RUNNING.value)
        if ctx.logger:
            ctx.logger.info({'event': 'task_start', 'task_code': ctx.task_code, 'run_id': ctx.run_id})
        phase_durations = {}
        try:
            self._pre_run(ctx, phase_durations)
            self._execute_strategy(ctx, phase_durations)
            self._post_run(ctx, phase_durations)

            if ctx.has_failed():
                raise RuntimeError(ctx.error)

            if getattr(ctx, 'status', None) == TaskStatus.SKIPPED.value:
                ctx.stats['phase_durations_ms'] = phase_durations
                ctx.stats['total_duration_ms'] = sum(phase_durations.values())
                if ctx.logger:
                    ctx.logger.info({
                        'event': 'task_skipped',
                        'task_code': ctx.task_code,
                        'run_id': ctx.run_id,
                        'reason': ctx.stats.get('skip_reason'),
                        'durations_ms': phase_durations,
                    })
                return

            ctx.set_status(TaskStatus.SUCCESS.value)
            # persist durations into stats for external API consumers
            ctx.stats['phase_durations_ms'] = phase_durations
            ctx.stats['total_duration_ms'] = sum(phase_durations.values())
            if ctx.logger:
                ctx.logger.info({
                    'event': 'task_success',
                    'task_code': ctx.task_code,
                    'run_id': ctx.run_id,
                    'durations_ms': phase_durations,
                    'total_ms': ctx.stats['total_duration_ms']
                })
        except Exception as e:
            ctx.fail(e, phase=ctx.failed_phase)
            # capture partial durations
            ctx.stats['phase_durations_ms'] = phase_durations
            ctx.emit_failure_log(phase_durations)
            raise
        finally:
            ctx.close()
