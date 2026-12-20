"""US editions are dispatched by the existing single research worker."""
import logging
import time
from .us_agent import ENDPOINT, MODEL
from .us_deep import invoke

log = logging.getLogger(__name__)


class Deferred(RuntimeError):
    """Leave the sealed file pending. Contention must not create a fallback note."""


class MarketSchedule:
    def __init__(self, workbench, transport, generate=invoke, clock=time.monotonic):
        self.workbench, self.transport = workbench, transport
        self.generate, self.clock = generate, clock
        self.next_poll = 0
        self.status = {"state": "starting", "model": MODEL}

    def ask(self, prompt):
        gate = self.workbench.execution_gate
        if not gate.acquire(blocking=False):
            raise Deferred()
        try:
            # A local-only task must never inherit a newly selected remote provider.
            routes = self.workbench.settings().connections
            route = next((r for r in routes if r.mode == "hermes" and r.model == MODEL
                          and r.base_url.rstrip("/") == ENDPOINT), None)
            if route is None:
                raise OSError("US research requires the registered local model")
            return self.generate(prompt, route.base_url.rstrip("/"))
        finally:
            gate.release()

    def tick(self):
        if self.clock() < self.next_poll:
            return
        try:
            result = self.transport(self.ask)
            self.status = dict(result, model=MODEL)
            delay = 3 if result["state"] in ("busy","pending") else 60
        except Exception as exc:
            self.status = {"state":"error", "model":MODEL}
            delay = 30
            log.warning("US research deferred (%s)", type(exc).__name__)
        self.status["checked_at"] = int(time.time())
        self.next_poll = self.clock() + delay
