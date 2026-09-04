"""Tests for the AmazingData vendor-SDK runtime patches (lock leak + wait timeout)."""

import threading
import time
import types

from artemis.core.sdk.amazing_data_patch import (
    OwnerTrackingRLock,
    QueryWaitTimeout,
    TimeoutWaitEvent,
    _NoopLock,
    _env_names_in_code,
    apply_amazing_data_patches,
    guard_download_method,
    patch_env_class,
    typed_guard_download_method,
)


class _Logger:
    def __init__(self):
        self.warnings = []

    def warning(self, event):
        self.warnings.append(event)


class _FakeDownload:
    """Mirrors the compiled DownloadInfoData shape: self.lock + download_* methods."""

    def __init__(self, lock):
        self.lock = lock

    def download_ok(self):
        self.lock.acquire()
        try:
            return "ok"
        finally:
            self.lock.release()

    def download_leaky(self):
        # Exactly what the vendor .pyc does on the '查询失败' path: acquire,
        # then raise without ever reaching its trailing lock.release().
        self.lock.acquire()
        raise Exception("查询失败")


def _make_module():
    return types.ModuleType("fake_download_module")


def test_owner_tracking_lock_release_if_owned_by():
    lock = OwnerTrackingRLock(threading.RLock())
    assert lock.release_if_owned_by(threading.get_ident()) == 0

    lock.acquire()
    assert lock.locked()
    # Another thread must not be able to release our levels.
    other = threading.Thread(target=lambda: lock.release_if_owned_by(threading.get_ident()))
    other.start()
    other.join()
    assert lock.locked()
    assert lock.release_if_owned_by(threading.get_ident()) == 1
    assert not lock.locked()


def test_guard_heals_leaked_lock_and_logs():
    import artemis.core.sdk.amazing_data_patch as patch_mod

    orig_logger = patch_mod.logger
    fake = _Logger()
    patch_mod.logger = fake
    try:
        lock = OwnerTrackingRLock(threading.RLock())
        guarded = guard_download_method(_FakeDownload.download_leaky)

        try:
            guarded(_FakeDownload(lock))
        except Exception as e:
            assert "查询失败" in str(e)
        else:
            raise AssertionError("leaky method should still raise")

        # The leaked lock level was force-released after the exception.
        assert not lock.locked()
        assert fake.warnings and fake.warnings[0]["event"] == "amazing_data_lock_force_released"
        assert fake.warnings[0]["method"] == "download_leaky"
    finally:
        patch_mod.logger = orig_logger


def test_guard_noop_when_sdk_released_cleanly():
    lock = OwnerTrackingRLock(threading.RLock())
    guarded = guard_download_method(_FakeDownload.download_ok)
    assert guarded(_FakeDownload(lock)) == "ok"
    assert not lock.locked()
    # A later acquire must not be blocked by a phantom level.
    assert lock.acquire(blocking=False)


def test_guard_noop_on_plain_unwrapped_lock():
    """Unpatched lock (raw RLock): guard must not touch it."""
    lock = threading.RLock()
    lock.acquire()
    guarded = guard_download_method(_FakeDownload.download_leaky)
    try:
        guarded(_FakeDownload(lock))
    except Exception:
        pass
    # Raw RLock still holds the level; the guard correctly left it alone.
    assert lock._is_owned()


def test_timeout_wait_event_raises_after_deadline():
    event = threading.Event()
    wrapped = TimeoutWaitEvent(event, 0.05)
    try:
        wrapped.wait()
    except QueryWaitTimeout:
        pass
    else:
        raise AssertionError("bare wait should have timed out")

    wrapped.set()
    assert wrapped.wait() is True


def test_timeout_wait_event_honors_explicit_timeout():
    event = threading.Event()
    wrapped = TimeoutWaitEvent(event, 0.05)
    # Explicit timeout returns instead of raising (caller owns that decision).
    assert wrapped.wait(timeout=0.01) is False
    assert wrapped.is_set() is False
    wrapped.clear()
    wrapped.set()
    assert wrapped.is_set() is True


def test_timeout_wait_event_zero_disables():
    event = threading.Event()
    wrapped = TimeoutWaitEvent(event, 0)
    # Disabled timeout: bare wait blocks until set; verify with a thread.
    result = {}
    t = threading.Thread(target=lambda: result.setdefault("done", wrapped.wait()))
    t.start()
    t.join(0.2)
    assert not result  # still blocking
    wrapped.set()
    t.join(2)
    assert result.get("done") is True


def test_patch_env_class_rewraps_refresh_event():
    class EnvFake:
        wait_event = threading.Event()
        req_list_len = None

        @classmethod
        def refresh_event(cls):
            cls.wait_event = threading.Event()
            cls.req_list_len = None

    assert patch_env_class(EnvFake, 30) is True
    # refresh_event installs a fresh Event; the patch re-wraps it.
    EnvFake.refresh_event()
    from artemis.core.sdk.amazing_data_patch import TimeoutWaitEvent as _TWE
    assert isinstance(EnvFake.wait_event, _TWE)
    # Idempotent.
    assert patch_env_class(EnvFake, 30) is False


def test_apply_patches_idempotent_shape():
    """The public entry works against the real SDK and is idempotent (per-type default)."""
    first = apply_amazing_data_patches({"query_wait_timeout": 123})
    assert first["applied"] is True
    assert first["lock_mode"] == "per_type"
    assert first["lock_neutralized"] is True
    assert first["download_methods_guarded"], "expected download methods to be guarded"
    assert "EnvIndustryConstituent" in first["env_classes_patched"]

    second = apply_amazing_data_patches({"query_wait_timeout": 123})
    assert second["applied"] is True
    assert second["lock_neutralized"] is False
    assert second["download_methods_guarded"] == []
    assert second["env_classes_patched"] == []

    # The real global lock is neutralized; the real serialization is per-Env.
    import AmazingData.environment as env_module
    import AmazingData.download_data.download_info_data as dl_module
    assert isinstance(env_module.QueryLock.query_lock, _NoopLock)
    assert dl_module.DownloadInfoData.download_cash_flow._amazing_data_lock_keys == ("EnvCashFlow",)
    # No-Env methods still serialize on their own name.
    assert dl_module.DownloadInfoData.download_margin_summary._amazing_data_lock_keys == (
        "method:download_margin_summary",
    )
    # The real wait_event carries our timeout.
    assert isinstance(env_module.EnvIndustryConstituent.wait_event, TimeoutWaitEvent)
    assert env_module.EnvIndustryConstituent.wait_event._timeout_sec == 123


def test_noop_lock_is_harmless():
    lock = _NoopLock()
    assert lock.acquire() is True
    assert lock.acquire(blocking=False) is True
    lock.release()
    assert lock.locked() is False
    with lock:
        pass


def test_env_names_in_code_finds_nested_references():
    env_names = frozenset({"EnvCashFlow", "EnvBalanceSheet"})

    def download_cash_flow(self, code_list):
        def inner():
            return EnvCashFlow.data
        return inner

    assert _env_names_in_code(download_cash_flow.__code__, env_names) == ["EnvCashFlow"]
    # Nothing referenced -> empty (caller falls back to a method-name key).
    def download_bare(self):
        return 1
    assert _env_names_in_code(download_bare.__code__, env_names) == []


class _TypedFake:
    """Instance shaped like the vendor DownloadInfoData (self.lock + methods)."""

    def __init__(self):
        self.lock = _NoopLock()


# Stand-ins for the vendor Env classes: the scanner detects names referenced
# as bytecode globals (co_names), exactly like the real .pyc does.
class _EnvCashFlow:
    pass


class _EnvBalanceSheet:
    pass


class _EnvKzzCorr:
    pass


_EnvCashFlow.__name__ = "EnvCashFlow"
_EnvBalanceSheet.__name__ = "EnvBalanceSheet"
_EnvKzzCorr.__name__ = "EnvKzzCorr"

# Rebind under the scanned names at module scope so method bytecode references them.
EnvCashFlow = _EnvCashFlow
EnvBalanceSheet = _EnvBalanceSheet
EnvKzzCorr = _EnvKzzCorr

_ENVS = frozenset({"EnvCashFlow", "EnvBalanceSheet", "EnvKzzCorr"})


def _typed_cash_flow(self):
    self.lock.acquire()
    try:
        return EnvCashFlow
    finally:
        self.lock.release()


def _typed_cash_flow_leaky(self):
    self.lock.acquire()
    raise RuntimeError("查询失败")


def _typed_balance_sheet(self):
    self.lock.acquire()
    try:
        return EnvBalanceSheet
    finally:
        self.lock.release()


def _typed_kzz_corr(self):
    return EnvKzzCorr


def test_typed_guard_same_type_serializes():
    guarded = typed_guard_download_method(_typed_cash_flow, _ENVS)
    assert guarded._amazing_data_lock_keys == ("EnvCashFlow",)
    inst = _TypedFake()
    order = []

    def worker():
        guarded(inst)
        order.append("done")

    import artemis.core.sdk.amazing_data_patch as patch_mod
    with patch_mod._get_type_lock("EnvCashFlow"):
        t = threading.Thread(target=worker)
        t.start()
        time.sleep(0.15)
        # Still blocked on the per-type lock held by the main thread.
        assert order == []
        assert t.is_alive()
    t.join(2)
    assert order == ["done"]


def test_typed_guard_different_types_run_in_parallel():
    cash = typed_guard_download_method(_typed_cash_flow, _ENVS)
    balance = typed_guard_download_method(_typed_balance_sheet, _ENVS)
    assert balance._amazing_data_lock_keys == ("EnvBalanceSheet",)
    inst = _TypedFake()
    import artemis.core.sdk.amazing_data_patch as patch_mod

    with patch_mod._get_type_lock("EnvCashFlow"):
        # Holding the cash_flow type lock must NOT block a balance_sheet call.
        result = {}
        t = threading.Thread(target=lambda: result.setdefault("r", balance(inst)))
        t.start()
        t.join(2)
        assert result.get("r") is EnvBalanceSheet


def test_typed_guard_releases_on_exception_and_cannot_leak():
    guarded = typed_guard_download_method(_typed_cash_flow_leaky, _ENVS)
    try:
        guarded(_TypedFake())
    except RuntimeError:
        pass
    import artemis.core.sdk.amazing_data_patch as patch_mod
    # The wrapper's finally released the type lock — a later call is not blocked.
    lock = patch_mod._get_type_lock("EnvCashFlow")
    assert lock.acquire(timeout=0.2) is True
    lock.release()
