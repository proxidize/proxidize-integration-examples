from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace


MODULE_PATH = (
    Path(__file__).resolve().parents[1]
    / "examples"
    / "browser-use-price-monitor"
    / "benchmark.py"
)
SPEC = importlib.util.spec_from_file_location("browser_use_benchmark", MODULE_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("could not load the Browser Use benchmark")
BENCHMARK = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = BENCHMARK
SPEC.loader.exec_module(BENCHMARK)


def agent_output():
    return {
        "status": "ok",
        "product_name": "Demo shoes",
        "price": "129.00",
        "currency": "USD",
        "source_url": "https://example.com/product",
        "observed_country_code": "US",
        "observed_region": "New York",
        "observed_city": "New York",
        "evidence": "The product card showed USD 129.00.",
        "error": "",
    }


class FakeRuns:
    def __init__(self, output=None, status="completed", cost="0.08") -> None:
        self.output = output if output is not None else agent_output()
        self.status = status
        self.cost = cost
        self.created = None

    def create(self, task, **kwargs):
        self.created = {"task": task, **kwargs}
        return SimpleNamespace(id="run-created")

    def wait_for_completion(self, run_id, **kwargs):
        return SimpleNamespace(
            id=run_id,
            status=self.status,
            output=self.output,
            error=None,
            total_cost_usd=self.cost,
        )


class TimeoutRuns(FakeRuns):
    def wait_for_completion(self, run_id, **kwargs):
        raise TimeoutError("cloud run timed out for proxy-secret at 192.0.2.1")


class BrowserUseBenchmarkTests(unittest.TestCase):
    def route(self, label: str, network: str, mode: str):
        return BENCHMARK.monitor.ProxyRoute(
            label=label,
            country_code="US",
            network_type=network,
            session_mode=mode,
            username=f"{label}-sticky" if mode == "sticky" else None,
            username_template=(
                f"{label}-{{session_id}}" if mode == "rotating" else None
            ),
        )

    def config(self, directory: str):
        return BENCHMARK.monitor.MonitorConfig(
            browser_use_api_key="browser-secret",
            target_url="https://example.com/product",
            product_hint="Demo shoes",
            geo_check_url="https://ipwho.is/",
            model="bu-4.0-mini",
            max_cost_usd=Decimal("0.20"),
            timeout_seconds=60,
            endpoint=BENCHMARK.monitor.ProxyEndpoint(
                host="proxy.example",
                port=20000,
                protocol="https",
                password="proxy-secret",
            ),
            database_path=Path(directory) / "unused.sqlite3",
        )

    def test_plan_is_balanced_and_reproducible(self) -> None:
        routes = [
            self.route("mobile-sticky", "mobile", "sticky"),
            self.route("mobile-rotating", "mobile", "rotating"),
            self.route("residential-sticky", "residential", "sticky"),
            self.route("residential-rotating", "residential", "rotating"),
        ]
        first = BENCHMARK.interleaved_plan(routes, 3, 2027)
        second = BENCHMARK.interleaved_plan(routes, 3, 2027)
        self.assertEqual(
            [spec.route.label for spec in first],
            [spec.route.label for spec in second],
        )
        for block in range(1, 4):
            labels = {spec.route.label for spec in first if spec.block_number == block}
            self.assertEqual(labels, {route.label for route in routes})

    def test_valid_trial_records_no_secret_or_run_id(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            config = self.config(directory)
            route = self.route("mobile-sticky", "mobile", "sticky")
            result = BENCHMARK.execute_trial(
                FakeRuns(),
                config,
                BENCHMARK.TrialSpec(1, 1, route),
            )
        serialized = json.dumps(BENCHMARK.asdict(result))
        self.assertEqual(result.outcome, "valid")
        self.assertEqual(result.browser_use_cost_usd, "0.08")
        self.assertNotIn("browser-secret", serialized)
        self.assertNotIn("proxy-secret", serialized)
        self.assertNotIn("run-created", serialized)

    def test_invalid_trial_is_counted_and_redacted(self) -> None:
        bad = agent_output()
        bad["currency"] = "US dollars"
        bad["error"] = "proxy-secret at 192.0.2.1"
        with tempfile.TemporaryDirectory() as directory:
            config = self.config(directory)
            route = self.route("residential-rotating", "residential", "rotating")
            result = BENCHMARK.execute_trial(
                FakeRuns(bad),
                config,
                BENCHMARK.TrialSpec(1, 1, route),
            )
        self.assertEqual(result.outcome, "invalid")
        self.assertEqual(result.failure_code, "extraction_validation")
        serialized = json.dumps(BENCHMARK.asdict(result))
        self.assertNotIn("proxy-secret", serialized)
        self.assertNotIn("192.0.2.1", serialized)

    def test_cloud_timeout_reserves_the_per_run_cap(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            config = self.config(directory)
            route = self.route("mobile-sticky", "mobile", "sticky")
            result = BENCHMARK.execute_trial(
                TimeoutRuns(),
                config,
                BENCHMARK.TrialSpec(1, 1, route),
            )
        self.assertEqual(result.outcome, "cloud_error")
        self.assertEqual(result.failure_code, "cloud_timeout")
        self.assertIsNone(result.browser_use_cost_usd)
        self.assertEqual(result.budget_charge_usd, "0.20")
        self.assertNotIn("proxy-secret", result.error)
        self.assertNotIn("192.0.2.1", result.error)

    def test_summary_reports_route_and_network_rates(self) -> None:
        fixture = MODULE_PATH.parent / "fixtures" / "benchmark-trials.jsonl"
        records = BENCHMARK.read_jsonl(fixture)
        summary = BENCHMARK.summarize(records, planned_trials=4)
        self.assertEqual(summary["overall"]["valid_results"], 3)
        self.assertEqual(summary["overall"]["valid_result_rate"], 0.75)
        self.assertEqual(
            summary["by_network_type"]["mobile"]["valid_result_rate"], 1.0
        )
        self.assertEqual(
            summary["by_network_type"]["residential"]["valid_result_rate"], 0.5
        )

    def test_output_file_refuses_to_mix_runs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "trials.jsonl"
            with BENCHMARK.exclusive_output(path) as handle:
                handle.write("{}\n")
            with self.assertRaisesRegex(ValueError, "already exists"):
                BENCHMARK.exclusive_output(path)


if __name__ == "__main__":
    unittest.main()
