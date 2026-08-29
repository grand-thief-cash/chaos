import unittest
from concurrent.futures import TimeoutError as FuturesTimeout
from unittest.mock import patch
from unittest.mock import Mock

from artemis.consts import DeptServices, TaskStatus
from artemis.core import cfg_mgr
from artemis.core.clients import NoopDeptServiceClient
from artemis.core.context import TaskContext
from artemis.core.task_engine import TaskEngine
from artemis.core.task_registry import registry
from artemis.models.task_req import TaskRunReq
from artemis.engines.task_engine.base import BaseTaskUnit
from artemis.engines.task_engine.download.zh.stock_zh_a_hist_parent import StockZhAHistParent
from artemis.engines.task_engine.download.zh.stock_zh_a_hist_child import StockZhAHistChild
from artemis.engines.task_engine.orchestrator_unit import OrchestratorUnit


class SoftFailWorker(BaseTaskUnit):
    def execute(self, ctx: TaskContext):
        try:
            raise RuntimeError("soft execute failure")
        except Exception as exc:
            ctx.fail(exc, phase="execute")
            return {"ignored": True}


class SoftFailChild(BaseTaskUnit):
    def execute(self, ctx: TaskContext):
        ctx.fail("child soft failure", phase="execute")
        return None


class OptionalDependencySkippedWorker(BaseTaskUnit):
    def execute(self, ctx: TaskContext):
        ctx.skip("vpn_unavailable", phase="execute")
        return None

    def post_process(self, ctx: TaskContext, result):
        raise AssertionError("post_process must not run after SKIPPED")

    def sink(self, ctx: TaskContext, processed):
        raise AssertionError("sink must not run after SKIPPED")


class SoftFailParent(OrchestratorUnit):
    def plan(self, ctx: TaskContext):
        return [{"key": "__test_soft_fail_child__", "params": {}}]


class SuccessChild(BaseTaskUnit):
    def execute(self, ctx: TaskContext):
        return None


class AlwaysFailChild(BaseTaskUnit):
    def execute(self, ctx: TaskContext):
        ctx.fail("bounded source failure", phase="execute")
        return None


class PacedParent(OrchestratorUnit):
    def plan(self, ctx: TaskContext):
        return [
            {"key": "__test_success_child__", "params": {}},
            {"key": "__test_success_child__", "params": {}},
        ]


class TimeoutParent(OrchestratorUnit):
    def plan(self, ctx: TaskContext):
        return [{"key": "__test_success_child__", "params": {"symbol": "000333"}}]


class SkipFailedChildParent(OrchestratorUnit):
    def plan(self, ctx: TaskContext):
        return [
            {"key": "__test_always_fail_child__", "params": {"symbol": "000333", "security_id": 977}},
            {"key": "__test_success_child__", "params": {"symbol": "000338", "security_id": 976}},
        ]


class FakePhoenixBadLastUpdateClient(NoopDeptServiceClient):
    def get_securities(self, *, symbols=None, asset_type="stock", market="zh_a", exchanges=None, limit=20000):
        return {1: {"security_id": 1, "symbol": "600000", "exchange": "SH"}}

    def get_bars_last_update(self, *, asset_type="stock", market="zh_a", period="daily",
                             adjust="nf", security_ids=None):
        return {1: "bad-date"}

def build_req(task_code: str) -> TaskRunReq:
    return TaskRunReq.model_validate(
        {
            "meta": {
                "run_id": 1,
                "task_id": 1,
                "exec_type": "SYNC",
                "task_code": task_code,
            },
            "body": {},
        }
    )


class TaskErrorPropagationTests(unittest.TestCase):
    def setUp(self):
        task_map = {
            "__test_soft_fail_worker__": SoftFailWorker,
            "__test_soft_fail_child__": SoftFailChild,
            "__test_optional_dependency_skipped__": OptionalDependencySkippedWorker,
            "__test_soft_fail_parent__": SoftFailParent,
            "__test_success_child__": SuccessChild,
            "__test_always_fail_child__": AlwaysFailChild,
            "__test_paced_parent__": PacedParent,
            "__test_timeout_parent__": TimeoutParent,
            "__test_skip_failed_child_parent__": SkipFailedChildParent,
            "__test_hist_parent_bad_update__": StockZhAHistParent,
        }
        self.patchers = [
            patch.object(
                cfg_mgr,
                "task_default",
                lambda task_code: (
                    {"start_date": "2024-01-01", "fields": "date,open"}
                    if str(task_code) == "__test_hist_parent_bad_update__"
                    else {"child_interval_seconds": 2}
                    if str(task_code) == "__test_paced_parent__"
                    else {
                        "continue_on_child_failure": True,
                        "max_child_failures": 10,
                        "max_consecutive_child_failures": 3,
                    }
                    if str(task_code) == "__test_skip_failed_child_parent__"
                    else {}
                ),
            ),
            patch.object(cfg_mgr, "task_variant", lambda task_code, incoming_params: {}),
            patch.object(TaskContext, "build_dept_http_client", lambda self, service_name: NoopDeptServiceClient()),
            patch.object(registry, "get_task", lambda task_code: task_map.get(str(task_code))),
        ]
        for patcher in self.patchers:
            patcher.start()
        self.addCleanup(self._cleanup_patchers)

    def _cleanup_patchers(self):
        for patcher in reversed(self.patchers):
            patcher.stop()

    def test_caught_execute_error_is_returned_in_sync_result(self):
        result = TaskEngine().run(build_req("__test_soft_fail_worker__"))

        self.assertEqual(result["status"], TaskStatus.FAILED.value)
        self.assertEqual(result["error"], "soft execute failure")
        self.assertEqual(result["stats"]["failed_phase"], "execute")

    def test_optional_dependency_skip_is_a_clean_terminal_result(self):
        result = TaskEngine().run(
            build_req("__test_optional_dependency_skipped__"),
        )

        self.assertEqual(result["status"], TaskStatus.SKIPPED.value)
        self.assertIsNone(result["error"])
        self.assertEqual(result["stats"]["skip_reason"], "vpn_unavailable")
        self.assertEqual(result["stats"]["skipped_phase"], "execute")

    def test_soft_failure_emits_single_framework_failure_log(self):
        logger = Mock()

        with patch("artemis.core.context.get_logger", return_value=logger):
            result = TaskEngine().run(build_req("__test_soft_fail_worker__"))

        self.assertEqual(result["error"], "soft execute failure")

        error_events = [
            call.args[0].get("event")
            for call in logger.error.call_args_list
            if call.args and isinstance(call.args[0], dict)
        ]
        self.assertEqual(error_events, ["task_failed"])

    def test_orchestrator_child_soft_failure_bubbles_to_parent_result(self):
        result = TaskEngine().run(build_req("__test_soft_fail_parent__"))

        self.assertEqual(result["status"], TaskStatus.FAILED.value)
        self.assertEqual(result["error"], "Child task __test_soft_fail_child__ failed at index 0: child soft failure")
        self.assertEqual(result["stats"]["failed_phase"], "execution_loop")
        self.assertEqual(result["stats"]["children_total"], 1)
        self.assertEqual(result["stats"]["children_completed"], 0)

    def test_orchestrator_paces_successful_children(self):
        with patch(
            "artemis.engines.task_engine.orchestrator_unit.time.sleep",
        ) as sleep:
            result = TaskEngine().run(build_req("__test_paced_parent__"))

        self.assertEqual(result["status"], TaskStatus.SUCCESS.value)
        self.assertEqual(result["stats"]["children_completed"], 2)
        self.assertEqual(result["stats"]["child_interval_seconds"], 2.0)
        sleep.assert_called_once_with(2.0)

    def test_orchestrator_timeout_does_not_wait_for_running_worker(self):
        class FakeFuture:
            def __init__(self):
                self.cancelled = False

            def result(self, timeout=None):
                raise FuturesTimeout()

            def cancel(self):
                self.cancelled = True

        class FakeExecutor:
            def __init__(self):
                self.future = FakeFuture()
                self.shutdown_args = None

            def submit(self, *_args, **_kwargs):
                return self.future

            def shutdown(self, *, wait=True, cancel_futures=False):
                self.shutdown_args = (wait, cancel_futures)

        executor = FakeExecutor()
        with patch(
            "artemis.engines.task_engine.orchestrator_unit.ThreadPoolExecutor",
            return_value=executor,
        ):
            result = TaskEngine().run(build_req("__test_timeout_parent__"))

        self.assertEqual(result["status"], TaskStatus.FAILED.value)
        self.assertIn("timed out", result["error"])
        self.assertEqual(result["stats"]["timed_out_child_index"], 0)
        self.assertTrue(executor.future.cancelled)
        self.assertEqual(executor.shutdown_args, (False, True))

    def test_orchestrator_can_skip_bounded_child_failure(self):
        result = TaskEngine().run(build_req("__test_skip_failed_child_parent__"))

        self.assertEqual(result["status"], TaskStatus.SUCCESS.value)
        self.assertEqual(result["stats"]["children_completed"], 2)
        self.assertEqual(result["stats"]["children_succeeded"], 1)
        self.assertEqual(result["stats"]["children_failed"], 1)
        self.assertEqual(
            result["stats"]["child_failures"][0]["symbol"],
            "000333",
        )

    def test_baostock_history_child_reconnects_and_retries_receive_failure(self):
        class QueryResult:
            def __init__(self, error_code, error_msg="", rows=None):
                self.error_code = error_code
                self.error_msg = error_msg
                self.rows = rows or []
                self.index = 0

            def next(self):
                return self.index < len(self.rows)

            def get_row_data(self):
                row = self.rows[self.index]
                self.index += 1
                return row

        ctx = Mock()
        ctx.params = {
            "bs_code": "sz.000333",
            "symbol": "000333",
            "security_id": 977,
            "start_date": "2010-01-01",
            "end_date": "2026-08-29",
            "bs_period": "d",
            "bs_adjust": "3",
            "fields": "date,open,high,low,close",
            "baostock_socket_timeout_seconds": 30,
            "baostock_query_max_attempts": 3,
            "baostock_retry_backoff_seconds": 1,
        }
        ctx.stats = {}
        ctx.run_id = "retry-test"

        failed = QueryResult("10002007", "network receive failed")
        succeeded = QueryResult(
            "0",
            "success",
            [["2026-08-28", "1", "2", "0.5", "1.5"]],
        )
        login_result = type("LoginResult", (), {"error_code": "0"})()

        with patch(
            "artemis.engines.task_engine.download.zh.stock_zh_a_hist_child.configure_baostock_socket_timeout",
        ), patch(
            "artemis.engines.task_engine.download.zh.stock_zh_a_hist_child.bs.query_history_k_data_plus",
            side_effect=[failed, succeeded],
        ) as query, patch(
            "artemis.engines.task_engine.download.zh.stock_zh_a_hist_child.reconnect_baostock",
            return_value=login_result,
        ) as reconnect, patch(
            "artemis.engines.task_engine.download.zh.stock_zh_a_hist_child.time.sleep",
        ) as sleep:
            frame = StockZhAHistChild().execute(ctx)

        self.assertEqual(len(frame), 1)
        self.assertEqual(frame.iloc[0]["symbol"], "000333")
        self.assertEqual(ctx.stats["baostock_query_attempts"], 2)
        self.assertEqual(query.call_count, 2)
        reconnect.assert_called_once_with(30.0)
        sleep.assert_called_once_with(1.0)

    def test_hist_parent_invalid_last_update_is_not_swallowed(self):
        def build_client(self, service_name):
            if service_name == DeptServices.PHOENIXA:
                return FakePhoenixBadLastUpdateClient()
            return NoopDeptServiceClient()

        with patch.object(TaskContext, "build_dept_http_client", build_client), \
             patch("artemis.engines.task_engine.download.zh.stock_zh_a_hist_parent.login_baostock", return_value=type("LoginResult", (), {"error_code": "0"})()), \
             patch("artemis.engines.task_engine.download.zh.stock_zh_a_hist_parent.logout_baostock", return_value=None):
            result = TaskEngine().run(
                TaskRunReq.model_validate(
                    {
                        "meta": {
                            "run_id": 1,
                            "task_id": 1,
                            "exec_type": "SYNC",
                            "task_code": "__test_hist_parent_bad_update__",
                        },
                        "body": {"period": "daily", "adjust": "qfq"},
                    }
                )
            )

        self.assertEqual(result["status"], TaskStatus.FAILED.value)
        self.assertEqual(result["stats"]["failed_phase"], "plan")
        self.assertEqual(result["error"], "Invalid last_update format from PhoenixA for symbol=600000: bad-date")


if __name__ == "__main__":
    unittest.main()
