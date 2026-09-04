"""Runtime patches for the compiled AmazingData vendor SDK (.pyc).

Two vendor defects break long-running artemis processes:

1. **Global lock leak.** ``DownloadInfoData.download_*`` methods acquire the
   process-global ``QueryLock.query_lock`` (an RLock shared by every
   DownloadInfoData instance) at entry and only release it at the very end of
   the happy path. The retry-exhaustion branch ``raise Exception('查询失败')``
   exits while still holding the lock, so every later download blocks forever
   on ``lock.acquire()``. Observed 2026-08-30: the 01:00 right_issue failure
   leaked the lock and the 10:00 SWHY-constituent run hung on ``acquire`` for
   hours until the cronjob callback deadline (run 835/838).

2. **Unbounded waits.** ``Env*.wait_event.wait()`` blocks with no timeout; if
   the TGW gateway never delivers a response the calling thread hangs forever,
   the task never finalizes and the cronjob run stays CALLBACK_PENDING until
   the callback deadline marks it FAILED_TIMEOUT.

``apply_amazing_data_patches`` installs, idempotently:

- query-lock protection in one of two modes (config ``per_type_query_locks``,
  default true):
  - **per-type mode** (default): the process-global ``QueryLock.query_lock``
    is neutralized and every ``download_*`` method is wrapped with one
    ``RLock`` per ``Env*`` class it references (detected by scanning the
    method bytecode for Env names). The vendor SDK keeps all per-query state
    (``data``, ``error_list``, ``req_list_len``, ``wait_event``) on class
    attributes of the Env classes, so same-type calls must serialize while
    different types have disjoint state and can run in parallel. Methods that
    reference no Env get a lock keyed by their own name.
  - **global mode** (``per_type_query_locks: false``): an owner-tracking
    wrapper around ``QueryLock.query_lock`` plus per-method guards that
    force-release the lock levels the current thread still holds when the
    method exits, logging ``amazing_data_lock_force_released`` whenever a
    leak is healed;
- a timeout wrapper around every ``Env*.wait_event`` (and around
  ``refresh_event``, which re-installs a fresh Event) raising
  ``QueryWaitTimeout`` so a dead gateway fails the task cleanly instead of
  hanging the worker thread.

The wait timeout is configurable via the SDK config key ``query_wait_timeout``
(seconds, default 600; 0 disables).

Note: ``DownloadInfoData.__init__`` snapshots ``self.lock`` from
``QueryLock.query_lock``, so lock replacement only affects instances created
after the patch — artemis constructs ``InfoData`` per task run, after SDK
init. The mode is fixed by the first call in a process.
"""

import functools
import threading
from typing import Any, Dict, List, Optional

from artemis.log.logger import get_logger

logger = get_logger("sdk.amazing_data.patch")

DEFAULT_QUERY_WAIT_TIMEOUT_SEC = 600


class QueryWaitTimeout(Exception):
    """Raised when an AmazingData Env wait_event does not fire within the timeout."""


class _NoopLock:
    """Pacifies the SDK's process-global lock in per-type mode.

    ``DownloadInfoData.download_*`` acquires ``self.lock`` (the global
    ``QueryLock.query_lock``) around the whole call. In per-type mode the real
    serialization moves to per-Env locks held by our wrapper, so the vendor's
    own acquire/release pair must become harmless no-ops.
    """

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        return True

    def release(self) -> None:
        return None

    def locked(self) -> bool:
        return False

    def __enter__(self) -> "_NoopLock":
        return self

    def __exit__(self, *exc: Any) -> None:
        return None


_type_locks: Dict[str, threading.RLock] = {}
_type_locks_guard = threading.Lock()


def _get_type_lock(key: str) -> threading.RLock:
    with _type_locks_guard:
        lock = _type_locks.get(key)
        if lock is None:
            lock = threading.RLock()
            _type_locks[key] = lock
        return lock


def _env_names_in_code(code: Any, env_names: frozenset) -> List[str]:
    """Collect Env class names referenced anywhere in a method's bytecode.

    Vendor methods reference their Env classes (``EnvCashFlow`` etc.) as
    globals in the outer function or in nested closures, so a recursive scan
    of ``co_names`` finds exactly the shared state a call touches.
    """
    found: set = set()
    stack = [code]
    while stack:
        current = stack.pop()
        for name in current.co_names:
            if name in env_names:
                found.add(name)
        for const in current.co_consts:
            if hasattr(const, "co_name"):
                stack.append(const)
    return sorted(found)


def typed_guard_download_method(fn: Any, env_names: frozenset) -> Any:
    """Wrap a DownloadInfoData method with one lock per Env class it touches.

    Same-type calls serialize (their Env class holds the shared query state);
    different types run in parallel (disjoint state, gateway multiplexes by
    task_id). Methods sharing an Env (e.g. download_kzz_call and
    download_kzz_corr both use EnvKzzCorr) therefore share that Env's lock.
    Locks are always acquired in sorted-key order, so no lock-order cycle is
    possible, and released in reverse in ``finally`` — the wrapper cannot leak.
    """
    keys = tuple(_env_names_in_code(fn.__code__, env_names))
    if not keys:
        keys = (f"method:{getattr(fn, '__name__', 'download')}",)

    @functools.wraps(fn)
    def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        locks = [_get_type_lock(key) for key in keys]
        for lock in locks:
            lock.acquire()
        try:
            return fn(self, *args, **kwargs)
        finally:
            for lock in reversed(locks):
                lock.release()

    wrapper._amazing_data_guarded = True  # type: ignore[attr-defined]
    wrapper._amazing_data_lock_keys = keys  # type: ignore[attr-defined]
    return wrapper


class OwnerTrackingRLock:
    """Drop-in wrapper for the SDK's global RLock that tracks the owning thread.

    Mirrors RLock semantics (same-thread reentrancy counts levels). Adds
    ``release_if_owned_by`` for the download-method guards.
    """

    def __init__(self, inner: Any):
        self._inner = inner
        self._owner: Optional[int] = None
        self._depth = 0

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        ok = self._inner.acquire(blocking, timeout)
        if ok:
            tid = threading.get_ident()
            if self._owner == tid:
                self._depth += 1
            else:
                self._owner = tid
                self._depth = 1
        return ok

    def release(self) -> None:
        self._depth = max(0, self._depth - 1)
        if self._depth == 0:
            self._owner = None
        self._inner.release()

    def locked(self) -> bool:
        return self._depth > 0

    def release_if_owned_by(self, tid: int) -> int:
        """Release every level currently held by ``tid``. Returns levels released."""
        if self._owner != tid or self._depth <= 0:
            return 0
        depth = self._depth
        for _ in range(depth):
            self._inner.release()
        self._owner = None
        self._depth = 0
        return depth

    def __enter__(self) -> "OwnerTrackingRLock":
        self.acquire()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.release()


class TimeoutWaitEvent:
    """Drop-in wrapper for ``threading.Event`` that bounds the SDK's bare wait()."""

    def __init__(self, event: Any, timeout_sec: float):
        self._event = event
        self._timeout_sec = timeout_sec

    def wait(self, timeout: Optional[float] = None) -> bool:
        # An explicit timeout argument belongs to the caller: honor it and
        # return the result. Only the SDK's bare wait() gets our deadline.
        if timeout is not None:
            return self._event.wait(timeout)
        effective = self._timeout_sec
        if not effective or effective <= 0:
            return self._event.wait()
        if not self._event.wait(effective):
            raise QueryWaitTimeout(
                f"AmazingData query did not respond within {effective}s "
                "(TGW gateway timeout; task will fail instead of hanging)"
            )
        return True

    def set(self) -> Any:
        return self._event.set()

    def clear(self) -> Any:
        return self._event.clear()

    def is_set(self) -> bool:
        return self._event.is_set()


def guard_download_method(fn: Any) -> Any:
    """Wrap a DownloadInfoData method so leaked lock levels are released on exit.

    The compiled SDK releases the global lock only on the happy path; on the
    ``raise Exception('查询失败')`` path the lock stays held by the current
    thread. The wrapper's ``finally`` releases whatever levels this thread
    still holds via ``self.lock`` (ownership tracking makes this a no-op when
    the SDK already released, or when another thread owns the lock).
    """

    @functools.wraps(fn)
    def wrapper(self, *args: Any, **kwargs: Any) -> Any:
        try:
            return fn(self, *args, **kwargs)
        finally:
            lock = getattr(self, "lock", None)
            if isinstance(lock, OwnerTrackingRLock):
                released = lock.release_if_owned_by(threading.get_ident())
                if released:
                    logger.warning({
                        "event": "amazing_data_lock_force_released",
                        "method": getattr(fn, "__name__", "download"),
                        "levels_released": released,
                    })
    wrapper._amazing_data_guarded = True  # type: ignore[attr-defined]
    return wrapper


def patch_download_classes(dl_module: Any, env_names: frozenset = frozenset(), per_type: bool = False) -> List[str]:
    """Guard every ``download_*`` method on every class in the download module."""
    patched: List[str] = []
    for attr_name in dir(dl_module):
        cls = getattr(dl_module, attr_name)
        if not isinstance(cls, type):
            continue
        for name in list(vars(cls)):
            if not name.startswith("download_"):
                continue
            fn = vars(cls)[name]
            if getattr(fn, "_amazing_data_guarded", False):
                continue
            guarded = typed_guard_download_method(fn, env_names) if per_type else guard_download_method(fn)
            setattr(cls, name, guarded)
            patched.append(f"{cls.__name__}.{name}")
    return patched


def neutralize_global_lock(query_lock_holder: Any) -> bool:
    """Replace ``query_lock_holder.query_lock`` with a no-op (per-type mode)."""
    if query_lock_holder is None:
        return False
    lock = getattr(query_lock_holder, "query_lock", None)
    if lock is None or isinstance(lock, _NoopLock):
        return False
    query_lock_holder.query_lock = _NoopLock()
    return True


def patch_global_lock(query_lock_holder: Any) -> bool:
    """Wrap ``query_lock_holder.query_lock`` (the QueryLock class) once."""
    lock = getattr(query_lock_holder, "query_lock", None)
    if lock is None or isinstance(lock, OwnerTrackingRLock):
        return False
    query_lock_holder.query_lock = OwnerTrackingRLock(lock)
    return True


def patch_env_class(cls: type, timeout_sec: float) -> bool:
    """Bound one Env class's ``wait_event`` wait; re-wrap after refresh_event swaps it."""
    if not hasattr(cls, "wait_event") or not hasattr(cls, "refresh_event"):
        return False
    if getattr(cls, "_amazing_data_wait_timeout", None) is not None:
        return False  # already patched
    cls.wait_event = TimeoutWaitEvent(cls.wait_event, timeout_sec)

    orig_refresh = cls.refresh_event

    @functools.wraps(orig_refresh)
    def refresh_event(cls_inner: type, _orig=orig_refresh, _timeout=timeout_sec) -> Any:
        result = _orig.__func__(cls_inner)
        if not isinstance(cls_inner.wait_event, TimeoutWaitEvent):
            cls_inner.wait_event = TimeoutWaitEvent(cls_inner.wait_event, _timeout)
        return result

    cls.refresh_event = classmethod(refresh_event)
    cls._amazing_data_wait_timeout = timeout_sec  # type: ignore[attr-defined]
    return True


def _config_bool(value: Any, default: bool) -> bool:
    """YAML gives bools; tolerate the usual string spellings from other sources."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def apply_amazing_data_patches(config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Install all patches. Idempotent; safe to call on every SDK init.

    ``config`` is the ``sdk.amazing_data`` mapping from artemis config;
    ``query_wait_timeout`` bounds each Env wait_event (default 600s, 0
    disables); ``per_type_query_locks`` selects the lock mode (default true =
    per-Env-type locks, false = the legacy global owner-tracking lock).
    """
    config = config or {}
    timeout_sec = float(config.get("query_wait_timeout", DEFAULT_QUERY_WAIT_TIMEOUT_SEC))
    per_type = _config_bool(config.get("per_type_query_locks"), True)
    try:
        import AmazingData.download_data.download_info_data as dl_module
        import AmazingData.environment as env_module
    except Exception as e:  # pragma: no cover - only when SDK layout changes
        logger.error({"event": "amazing_data_patch_import_failed", "error": str(e)})
        return {"applied": False, "reason": f"import failed: {e}"}

    if per_type:
        lock_neutralized = neutralize_global_lock(getattr(env_module, "QueryLock", None))
        env_name_set = frozenset(
            name for name in dir(env_module)
            if isinstance(getattr(env_module, name), type) and name.startswith("Env")
        )
        downloads = patch_download_classes(dl_module, env_names=env_name_set, per_type=True)
        lock_wrapped = False
    else:
        lock_neutralized = False
        lock_wrapped = patch_global_lock(getattr(env_module, "QueryLock", None))
        downloads = patch_download_classes(dl_module)

    envs = [name for name in dir(env_module)
            if isinstance(getattr(env_module, name), type)
            and patch_env_class(getattr(env_module, name), timeout_sec)]
    result = {
        "applied": True,
        "lock_mode": "per_type" if per_type else "global_owner_tracking",
        "lock_wrapped": lock_wrapped,
        "lock_neutralized": lock_neutralized,
        "download_methods_guarded": downloads,
        "env_classes_patched": envs,
        "query_wait_timeout_sec": timeout_sec,
    }
    if lock_wrapped or lock_neutralized or downloads or envs:
        logger.info({"event": "amazing_data_patches_applied", **result})
    return result
