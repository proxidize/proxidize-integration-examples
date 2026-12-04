from __future__ import annotations

import argparse
import importlib.util
import json
import math
import random
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Protocol


MONITOR_PATH = Path(__file__).with_name("price_monitor.py")
MONITOR_SPEC = importlib.util.spec_from_file_location(
    "browser_use_price_monitor_core", MONITOR_PATH
)
if MONITOR_SPEC is None or MONITOR_SPEC.loader is None:
    raise RuntimeError("could not load the Browser Use price monitor core")
monitor = importlib.util.module_from_spec(MONITOR_SPEC)
sys.modules[MONITOR_SPEC.name] = monitor
MONITOR_SPEC.loader.exec_module(monitor)


class RunsClient(Protocol):
    def create(self, task: str, **kwargs: Any) -> Any: ...

    def wait_for_completion(self, run_id: object, **kwargs: Any) -> Any: ...


@dataclass(frozen=True)
class TrialSpec:
    trial_number: int
    block_number: int
    route: Any


@dataclass(frozen=True)
class TrialResult:
    schema_version: int
    trial_number: int
    block_number: int
    route: str
    network_type: str
    session_mode: str
    expected_country: str
    outcome: str
    failure_code: str | None
    error: str | None
    geo_match: bool | None
    source_match: bool | None
    observed_country: str | None
    observed_region: str | None
    observed_city: str | None
    product: str | None
    price: str | None
    currency: str | None
    duration_seconds: float
    browser_use_cost_usd: str | None
    budget_charge_usd: str
    started_at: str


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def decimal_value(name: str, value: object, *, allow_zero: bool = False) -> Decimal:
    try:
        parsed = Decimal(str(value))
    except InvalidOperation as error:
        raise ValueError(f"{name} must be a decimal number") from error
    if not parsed.is_finite() or parsed < 0 or (parsed == 0 and not allow_zero):
        qualifier = "zero or greater" if allow_zero else "greater than zero"
        raise ValueError(f"{name} must be {qualifier}")
    return parsed


def bounded_integer(name: str, value: int, lower: int, upper: int) -> int:
    if not lower <= value <= upper:
        raise ValueError(f"{name} must be between {lower} and {upper}")
    return value


def interleaved_plan(
    routes: list[Any], runs_per_route: int, seed: int
) -> list[TrialSpec]:
    bounded_integer("runs_per_route", runs_per_route, 1, 250)
    if not routes:
        raise ValueError("at least one route is required")
    rng = random.Random(seed)
    plan: list[TrialSpec] = []
    trial_number = 1
    for block_number in range(1, runs_per_route + 1):
        block = list(routes)
        rng.shuffle(block)
        for route in block:
            plan.append(
                TrialSpec(
                    trial_number=trial_number,
                    block_number=block_number,
                    route=route,
                )
            )
            trial_number += 1
    return plan


def parse_cloud_cost(value: object) -> Decimal | None:
    if value in (None, ""):
        return None
    return decimal_value("Browser Use cost", value, allow_zero=True)


def safe_agent_fields(output: object, config: Any, route: Any) -> dict[str, Any]:
    if not isinstance(output, dict):
        return {
            "geo_match": None,
            "source_match": None,
            "observed_country": None,
        }
    observed_country = str(output.get("observed_country_code", "")).strip().upper()
    source_value = str(output.get("source_url", "")).strip()
    source_match = False
    if source_value:
        try:
            source_match = (
                monitor.canonical_https_url(source_value, "agent source_url")
                == config.target_url
            )
        except ValueError:
            source_match = False
    return {
        "geo_match": observed_country == route.country_code,
        "source_match": source_match,
        "observed_country": observed_country or None,
    }


def failure_code(error: BaseException) -> str:
    message = str(error).lower()
    if "country" in message or "city" in message:
        return "geo_validation"
    if "source_url" in message or "configured target" in message:
        return "source_validation"
    if "price" in message or "currency" in message or "product" in message:
        return "extraction_validation"
    if "structured object" in message or "schema" in message or "fields" in message:
        return "schema_validation"
    if "timeout" in message or "timed out" in message:
        return "cloud_timeout"
    return "local_validation"


def execute_trial(
    runs: RunsClient,
    config: Any,
    spec: TrialSpec,
) -> TrialResult:
    route = spec.route
    username = route.username_for_observation()
    started_at = utc_now()
    started_clock = time.monotonic()
    cost: Decimal | None = None
    output: object = None
    base_fields: dict[str, Any] = {
        "schema_version": 1,
        "trial_number": spec.trial_number,
        "block_number": spec.block_number,
        "route": route.label,
        "network_type": route.network_type,
        "session_mode": route.session_mode,
        "expected_country": route.country_code,
        "started_at": started_at.isoformat(),
    }
    model_params = (
        None
        if config.model in {"bu-fast", "bu-ultrafast"}
        else {"reasoning": {"effort": "low"}}
    )
    stage = "create"
    try:
        created = runs.create(
            monitor.build_task(config, route),
            model=config.model,
            model_params=model_params,
            output_schema=monitor.OUTPUT_SCHEMA,
            browser_settings={
                "proxyCountryCode": None,
                "customProxy": config.endpoint.browser_use_settings(username),
                "record": False,
            },
            max_cost_usd=str(config.max_cost_usd),
        )
        stage = "wait"
        completed = runs.wait_for_completion(
            created.id,
            timeout=config.timeout_seconds,
            interval=2,
        )
        cost = parse_cloud_cost(getattr(completed, "total_cost_usd", None))
        output = getattr(completed, "output", None)
        if monitor.status_value(completed.status) != "completed":
            detail = str(getattr(completed, "error", None) or completed.status)
            raise RuntimeError(f"Browser Use run did not complete: {detail[:500]}")
        stage = "validate"
        observation = monitor.validate_agent_output(
            output,
            target_url=config.target_url,
            route=route,
            run_id=str(completed.id),
            cost_usd=cost,
        )
        duration = round(time.monotonic() - started_clock, 3)
        return TrialResult(
            **base_fields,
            outcome="valid",
            failure_code=None,
            error=None,
            geo_match=True,
            source_match=True,
            observed_country=observation.observed_country_code,
            observed_region=observation.observed_region,
            observed_city=observation.observed_city,
            product=observation.product_name,
            price=str(observation.price),
            currency=observation.currency,
            duration_seconds=duration,
            browser_use_cost_usd=str(cost) if cost is not None else None,
            budget_charge_usd=str(cost if cost is not None else config.max_cost_usd),
        )
    except Exception as error:
        duration = round(time.monotonic() - started_clock, 3)
        safe_fields = safe_agent_fields(output, config, route)
        code = failure_code(error)
        cloud_failure = stage in {"create", "wait"}
        return TrialResult(
            **base_fields,
            outcome="cloud_error" if cloud_failure else "invalid",
            failure_code=(
                code
                if cloud_failure and code == "cloud_timeout"
                else "cloud_run"
                if cloud_failure
                else code
            ),
            error=monitor.redact_error(
                error,
                [
                    config.browser_use_api_key,
                    config.endpoint.password,
                    username,
                ],
            ),
            geo_match=safe_fields["geo_match"],
            source_match=safe_fields["source_match"],
            observed_country=safe_fields["observed_country"],
            observed_region=None,
            observed_city=None,
            product=None,
            price=None,
            currency=None,
            duration_seconds=duration,
            browser_use_cost_usd=str(cost) if cost is not None else None,
            budget_charge_usd=str(cost if cost is not None else config.max_cost_usd),
        )


def percentile(values: list[float], probability: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, math.ceil(probability * len(ordered)) - 1)
    return round(ordered[index], 3)


def ratio(numerator: int, denominator: int) -> float | None:
    if denominator == 0:
        return None
    return round(numerator / denominator, 4)


def summarize_group(records: list[dict[str, Any]]) -> dict[str, Any]:
    valid = [record for record in records if record["outcome"] == "valid"]
    geo_checked = [record for record in records if record.get("geo_match") is not None]
    known_costs = [
        Decimal(record["browser_use_cost_usd"])
        for record in records
        if record.get("browser_use_cost_usd") is not None
    ]
    total_known_cost = sum(known_costs, Decimal("0"))
    return {
        "executed_trials": len(records),
        "valid_results": len(valid),
        "valid_result_rate": ratio(len(valid), len(records)),
        "geo_matches": sum(record.get("geo_match") is True for record in records),
        "geo_match_rate": ratio(
            sum(record.get("geo_match") is True for record in records),
            len(geo_checked),
        ),
        "p50_duration_seconds": percentile(
            [float(record["duration_seconds"]) for record in records], 0.50
        ),
        "p95_duration_seconds": percentile(
            [float(record["duration_seconds"]) for record in records], 0.95
        ),
        "known_cost_trials": len(known_costs),
        "total_known_browser_use_cost_usd": str(total_known_cost),
        "browser_use_cost_per_valid_result_usd": (
            str(total_known_cost / len(valid)) if valid else None
        ),
        "failure_counts": {
            code: sum(record.get("failure_code") == code for record in records)
            for code in sorted(
                {
                    str(record["failure_code"])
                    for record in records
                    if record.get("failure_code")
                }
            )
        },
    }


def summarize(
    records: list[dict[str, Any]], *, planned_trials: int | None = None
) -> dict[str, Any]:
    by_route: dict[str, list[dict[str, Any]]] = {}
    by_network: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        by_route.setdefault(str(record["route"]), []).append(record)
        by_network.setdefault(str(record["network_type"]), []).append(record)
    reserved = sum(
        (Decimal(str(record["budget_charge_usd"])) for record in records),
        Decimal("0"),
    )
    return {
        "schema_version": 1,
        "planned_trials": planned_trials,
        "executed_trials": len(records),
        "budget_charged_or_reserved_usd": str(reserved),
        "overall": summarize_group(records),
        "by_network_type": {
            key: summarize_group(value) for key, value in sorted(by_network.items())
        },
        "by_route": {
            key: summarize_group(value) for key, value in sorted(by_route.items())
        },
        "method_notes": [
            "Routes are interleaved once per randomized block to reduce time-of-day bias.",
            "Each trial has one agent attempt and no automatic retry.",
            "Only locally validated structured outputs count as valid results.",
            "Unknown cloud costs reserve the full per-run cap before another trial starts.",
            "The dataset excludes proxy usernames, passwords, API keys, exit IPs, browser recordings, and raw agent output.",
        ],
    }


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f"{path}:{line_number} is not valid JSON") from error
        if not isinstance(value, dict):
            raise ValueError(f"{path}:{line_number} must contain one JSON object")
        records.append(value)
    if not records:
        raise ValueError(f"{path} contains no benchmark records")
    return records


def exclusive_output(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        return path.open("x", encoding="utf-8")
    except FileExistsError as error:
        raise ValueError(
            f"output already exists: {path}; choose a new file to avoid mixing runs"
        ) from error


def plan_payload(
    routes: list[Any], runs_per_route: int, seed: int, max_total_cost: Decimal
) -> dict[str, Any]:
    plan = interleaved_plan(routes, runs_per_route, seed)
    return {
        "routes": [
            {
                "label": route.label,
                "network_type": route.network_type,
                "session_mode": route.session_mode,
                "country_code": route.country_code,
            }
            for route in routes
        ],
        "runs_per_route": runs_per_route,
        "planned_trials": len(plan),
        "seed": seed,
        "hard_total_cost_cap_usd": str(max_total_cost),
        "execution_order": [spec.route.label for spec in plan],
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Reproducible Browser Use mobile-vs-residential benchmark"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    plan = subparsers.add_parser("plan", help="show a credential-free run plan")
    plan.add_argument("routes", type=Path)
    plan.add_argument("--runs-per-route", type=int, default=10)
    plan.add_argument("--seed", type=int, default=2027)
    plan.add_argument("--max-total-cost-usd", required=True)
    plan.add_argument("--route", action="append", default=[])

    run = subparsers.add_parser("run", help="execute a paid, authorized benchmark")
    run.add_argument("--runs-per-route", type=int, default=10)
    run.add_argument("--seed", type=int, default=2027)
    run.add_argument("--max-total-cost-usd", required=True)
    run.add_argument("--route", action="append", default=[])
    run.add_argument(
        "--output",
        type=Path,
        default=Path(".local/browser-use-benchmark/trials.jsonl"),
    )
    run.add_argument("--confirm-paid-run", action="store_true")
    run.add_argument("--confirm-authorized-target", action="store_true")

    summary = subparsers.add_parser(
        "summarize", help="summarize an existing sanitized JSONL dataset"
    )
    summary.add_argument("path", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "summarize":
        print(json.dumps(summarize(read_jsonl(args.path)), indent=2))
        return 0

    max_total_cost = decimal_value(
        "--max-total-cost-usd", args.max_total_cost_usd
    )
    if args.command == "plan":
        routes = monitor.selected_routes(
            monitor.load_routes(args.routes), args.route
        )
        print(
            json.dumps(
                plan_payload(
                    routes,
                    args.runs_per_route,
                    args.seed,
                    max_total_cost,
                ),
                indent=2,
            )
        )
        return 0

    if not args.confirm_paid_run or not args.confirm_authorized_target:
        raise ValueError(
            "live execution requires --confirm-paid-run and "
            "--confirm-authorized-target"
        )
    config, all_routes = monitor.load_config()
    routes = monitor.selected_routes(all_routes, args.route)
    plan = interleaved_plan(routes, args.runs_per_route, args.seed)
    if max_total_cost < config.max_cost_usd:
        raise ValueError(
            "--max-total-cost-usd must be at least the configured "
            "BROWSER_USE_MAX_COST_USD per-run cap"
        )

    from browser_use_sdk.v4 import BrowserUse

    results: list[dict[str, Any]] = []
    budget_used_or_reserved = Decimal("0")
    with exclusive_output(args.output) as output_file:
        with BrowserUse(api_key=config.browser_use_api_key) as client:
            for spec in plan:
                if budget_used_or_reserved + config.max_cost_usd > max_total_cost:
                    break
                result = execute_trial(client.runs, config, spec)
                record = asdict(result)
                output_file.write(json.dumps(record, sort_keys=True) + "\n")
                output_file.flush()
                results.append(record)
                budget_used_or_reserved += Decimal(result.budget_charge_usd)

    report = summarize(results, planned_trials=len(plan))
    summary_path = args.output.with_suffix(".summary.json")
    summary_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    if len(results) != len(plan):
        print(
            "benchmark stopped before all planned trials because the conservative "
            "budget guard reached its limit",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"error: {monitor.redact_error(error, [])}", file=sys.stderr)
        raise SystemExit(1)
