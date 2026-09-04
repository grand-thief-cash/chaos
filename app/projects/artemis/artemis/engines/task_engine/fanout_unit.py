from copy import deepcopy
import inspect
from typing import Any, Dict, List, Type

from artemis.core import TaskContext
from artemis.engines.task_engine.orchestrator_unit import OrchestratorUnit
from artemis.engines.task_engine.worker_unit import WorkerUnit


class FanoutOrchestratorUnit(OrchestratorUnit):
    """Turn one resolved collection into an exact one-child-per-item plan.

    Subclasses retain their original worker implementation as ``worker_cls``.
    Dynamic registry and watermark discovery runs once in the parent. Each
    child receives a deep-copied singleton collection plus the same resolved
    parameters, so download, normalization and sink behavior stay unchanged.
    """

    worker_cls: Type[WorkerUnit]
    child_task_code: str
    fanout_param: str
    preserve_partial_success = False

    def __getattr__(self, name: str) -> Any:
        """Keep helper methods on the unchanged public task class available.

        Fan-out conversion must not make callers rewrite direct uses of worker
        helpers (including static methods used by validation and tests).
        Resolve the original descriptor against this instance so regular,
        static and class methods retain their Python binding semantics.
        """
        descriptor = inspect.getattr_static(self.worker_cls, name)
        if hasattr(descriptor, '__get__'):
            return descriptor.__get__(self, type(self))
        return descriptor

    def parameter_check(self, ctx: TaskContext) -> Any:
        return self.worker_cls.parameter_check(self, ctx)

    def before_execute(self, ctx: TaskContext) -> Any:
        # The parent run performs discovery and then plans leaves; acquiring a
        # downloader here would duplicate child setup. A direct legacy call,
        # however, must still expose the old worker hook.
        if getattr(self, '_fanout_orchestrator_running', False):
            return None
        return self.worker_cls.before_execute(self, ctx)

    def execute(self, ctx: TaskContext) -> Any:
        return self.worker_cls.execute(self, ctx)

    def post_process(self, ctx: TaskContext, result: Any) -> Any:
        return self.worker_cls.post_process(self, ctx, result)

    def sink(self, ctx: TaskContext, processed: Any) -> Any:
        return self.worker_cls.sink(self, ctx, processed)

    def run(self, ctx: TaskContext) -> Any:
        self._fanout_orchestrator_running = True
        try:
            return super().run(ctx)
        finally:
            self._fanout_orchestrator_running = False

    def load_dynamic_parameters(self, ctx: TaskContext) -> None:
        worker = self.worker_cls()
        worker.load_dynamic_parameters(ctx)
        # A few legacy workers cache resolved registry identities on ``self``
        # for post-processing. Carry that state to the leaf instance as data.
        if worker.__dict__:
            state = deepcopy(worker.__dict__)
            ctx.params['_orchestrator_worker_state'] = state
            # Preserve the old direct-call lifecycle on the unchanged public
            # class as well as transporting state into each prepared leaf.
            for key, value in deepcopy(state).items():
                setattr(self, key, value)

    def fanout_items(self, ctx: TaskContext) -> List[Any]:
        raw = (ctx.params or {}).get(self.fanout_param) or []
        if not isinstance(raw, (list, tuple)):
            raise ValueError(
                f"{self.fanout_param} must be a list or tuple, got {type(raw)}"
            )
        return list(raw)

    def child_params(self, ctx: TaskContext, item: Any) -> Dict[str, Any]:
        params = deepcopy(ctx.params or {})
        params[self.fanout_param] = [deepcopy(item)]
        params['_orchestrator_prepared_params'] = True
        # Promote identity only for progress/audit logs. Worker behavior still
        # reads the original singleton collection above.
        if isinstance(item, dict):
            for key in ('symbol', 'security_id', 'exchange'):
                if item.get(key) is not None:
                    params[key] = item[key]
        return params

    def plan(self, ctx: TaskContext) -> List[Dict[str, Any]]:
        items = self.fanout_items(ctx)
        if self.preserve_partial_success and items:
            # The legacy workers continued across unavailable symbols and only
            # failed when every source failed. Keep that exact aggregate rule.
            ctx.params['continue_on_child_failure'] = True
            ctx.params['max_child_failures'] = len(items)
            ctx.params['max_consecutive_child_failures'] = len(items)

        timeout = (ctx.params or {}).get('child_timeout_seconds')
        specs: List[Dict[str, Any]] = []
        for item in items:
            child_code = getattr(
                self.child_task_code, 'value', self.child_task_code,
            )
            spec: Dict[str, Any] = {
                'key': str(child_code),
                'params': self.child_params(ctx, item),
            }
            if timeout is not None:
                spec['timeout_seconds'] = timeout
            specs.append(spec)
        return specs
