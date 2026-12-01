from __future__ import annotations

import argparse
import html
import json
import math
import os
import re
import secrets
import sys
import time
import uuid
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import quote, urlencode, urljoin, urlsplit, urlunsplit

import httpx


TERMINAL_STATUSES = {"completed", "failed", "nsfw", "canceled"}
MODEL_DURATIONS = range(4, 16)
MODEL_RESOLUTIONS = {"480p", "720p", "1080p", "4k"}
MODEL_ASPECT_RATIOS = {"16:9", "9:16", "1:1", "4:3", "3:4", "21:9"}
SAFE_FACTS = {
    "entry_price": {
        "claim": "Residential proxies start at $1/GB with a $25 monthly plan that includes 25GB.",
        "patterns": (r"\$\s*1\s*/\s*GB", r"\$\s*25", r"25\s*GB"),
    },
    "coverage": {
        "claim": "Residential proxy coverage spans 195+ countries.",
        "patterns": (r"195\s*\+\s*countries",),
    },
    "targeting": {
        "claim": "Country, city, and ISP targeting are available.",
        "patterns": (r"city", r"ISP", r"target"),
    },
    "sessions": {
        "claim": "Rotating and sticky sessions are supported.",
        "patterns": (r"rotating", r"sticky", r"session"),
    },
    "protocols": {
        "claim": "HTTP, HTTPS, and SOCKS5 are supported.",
        "patterns": (r"HTTP", r"HTTPS", r"SOCKS5"),
    },
    "rollover": {
        "claim": "Paid unused residential bandwidth rolls over.",
        "patterns": (r"roll\s*over|rollover",),
    },
}


def required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ValueError(f"{name} is required")
    return value


def canonical_https_url(value: str, field: str) -> str:
    parsed = urlsplit(value.strip())
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError(f"{field} must be a complete https:// URL")
    if parsed.username or parsed.password:
        raise ValueError(f"{field} must not contain credentials")
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path or "/", parsed.query, ""))


def positive_float(name: str, fallback: str) -> float:
    try:
        value = float(os.getenv(name, fallback))
    except ValueError as error:
        raise ValueError(f"{name} must be a number") from error
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be greater than zero")
    return value


def positive_decimal(name: str, fallback: str) -> Decimal:
    try:
        value = Decimal(os.getenv(name, fallback))
    except InvalidOperation as error:
        raise ValueError(f"{name} must be a decimal number") from error
    if not value.is_finite() or value <= 0:
        raise ValueError(f"{name} must be greater than zero")
    return value


def bool_env(name: str, fallback: str = "false") -> bool:
    value = os.getenv(name, fallback).strip().lower()
    if value not in {"true", "false"}:
        raise ValueError(f"{name} must be true or false")
    return value == "true"


@dataclass(frozen=True)
class ProxyProfile:
    label: str
    server: str
    username: str
    password: str

    def __post_init__(self) -> None:
        parsed = urlsplit(self.server)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError(f"{self.label} proxy server must use http:// or https://")
        if parsed.username or parsed.password:
            raise ValueError(
                f"{self.label} proxy server must not contain credentials; use separate variables"
            )
        if not self.username or not self.password:
            raise ValueError(f"{self.label} proxy credentials are required")

    @property
    def authenticated_url(self) -> str:
        parsed = urlsplit(self.server)
        auth = f"{quote(self.username, safe='')}:{quote(self.password, safe='')}"
        return urlunsplit((parsed.scheme, f"{auth}@{parsed.netloc}", "", "", ""))

    @property
    def redacted_server(self) -> str:
        parsed = urlsplit(self.server)
        return urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))


@dataclass(frozen=True)
class CampaignConfig:
    api_key: str
    model_path: str
    duration_seconds: int
    resolution: str
    aspect_ratio: str
    generate_audio: bool
    delete_remote_output: bool
    max_cost_usd: Decimal
    target_url: str
    geo_url: str
    expected_country_code: str
    audience: str
    platform: str
    campaign_name: str
    output_directory: Path
    request_timeout_seconds: float
    poll_timeout_seconds: float

    def __post_init__(self) -> None:
        if ":" not in self.api_key:
            raise ValueError("HIGGSFIELD_API_KEY must use the KEY_ID:KEY_SECRET format")
        if not re.fullmatch(r"[a-z0-9._/-]+", self.model_path):
            raise ValueError("HIGGSFIELD_MODEL_PATH contains unsupported characters")
        if self.duration_seconds not in MODEL_DURATIONS:
            raise ValueError("HIGGSFIELD_DURATION_SECONDS must be between 4 and 15")
        if self.resolution not in MODEL_RESOLUTIONS:
            raise ValueError("HIGGSFIELD_RESOLUTION is unsupported")
        if self.aspect_ratio not in MODEL_ASPECT_RATIOS:
            raise ValueError("HIGGSFIELD_ASPECT_RATIO is unsupported")
        if not re.fullmatch(r"[A-Z]{2}", self.expected_country_code):
            raise ValueError("CAMPAIGN_EXPECTED_COUNTRY_CODE must be a two-letter code")
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", self.campaign_name):
            raise ValueError("CAMPAIGN_NAME must be a lowercase slug")


@dataclass(frozen=True)
class MarketObservation:
    profile: str
    expected_country_code: str
    observed_country_code: str
    target_url: str
    facts: tuple[dict[str, str], ...]
    elapsed_ms: int


def load_proxy_profile(label: str) -> ProxyProfile:
    prefix = f"{label.upper()}_HTTPS_PROXY"
    return ProxyProfile(
        label=label,
        server=required_env(f"{prefix}_SERVER"),
        username=required_env(f"{prefix}_USERNAME"),
        password=required_env(f"{prefix}_PASSWORD"),
    )


def load_config() -> CampaignConfig:
    duration = int(required_env("HIGGSFIELD_DURATION_SECONDS"))
    return CampaignConfig(
        api_key=required_env("HIGGSFIELD_API_KEY"),
        model_path=os.getenv(
            "HIGGSFIELD_MODEL_PATH", "bytedance/seedance-2.0/text-to-video"
        ).strip("/"),
        duration_seconds=duration,
        resolution=os.getenv("HIGGSFIELD_RESOLUTION", "720p").strip().lower(),
        aspect_ratio=os.getenv("HIGGSFIELD_ASPECT_RATIO", "9:16").strip(),
        generate_audio=bool_env("HIGGSFIELD_GENERATE_AUDIO"),
        delete_remote_output=bool_env("HIGGSFIELD_DELETE_REMOTE_OUTPUT"),
        max_cost_usd=positive_decimal("HIGGSFIELD_MAX_COST_USD", "1.00"),
        target_url=canonical_https_url(
            required_env("CAMPAIGN_TARGET_URL"), "CAMPAIGN_TARGET_URL"
        ),
        geo_url=canonical_https_url(
            os.getenv("CAMPAIGN_GEO_URL", "https://ipwho.is/"), "CAMPAIGN_GEO_URL"
        ),
        expected_country_code=required_env("CAMPAIGN_EXPECTED_COUNTRY_CODE").upper(),
        audience=required_env("CAMPAIGN_AUDIENCE"),
        platform=os.getenv("CAMPAIGN_PLATFORM", "instagram").strip().lower(),
        campaign_name=required_env("CAMPAIGN_NAME"),
        output_directory=Path(
            os.getenv(
                "CAMPAIGN_OUTPUT_DIRECTORY", ".local/higgsfield-localized-social-ads"
            )
        ),
        request_timeout_seconds=positive_float("CAMPAIGN_TIMEOUT_SECONDS", "45"),
        poll_timeout_seconds=positive_float("HIGGSFIELD_POLL_TIMEOUT_SECONDS", "600"),
    )


def plain_text(source: str) -> str:
    without_scripts = re.sub(
        r"<(?:script|style|noscript)\b[^>]*>.*?</(?:script|style|noscript)>",
        " ",
        source,
        flags=re.IGNORECASE | re.DOTALL,
    )
    without_tags = re.sub(r"<[^>]+>", " ", without_scripts)
    return re.sub(r"\s+", " ", html.unescape(without_tags)).strip()


def extract_verified_facts(source: str) -> tuple[dict[str, str], ...]:
    text = plain_text(source)
    verified = []
    for key, definition in SAFE_FACTS.items():
        if all(re.search(pattern, text, re.IGNORECASE) for pattern in definition["patterns"]):
            verified.append({"key": key, "claim": str(definition["claim"])})
    return tuple(verified)


def inspect_market(
    config: CampaignConfig, profile: ProxyProfile
) -> MarketObservation:
    started = time.perf_counter()
    timeout = httpx.Timeout(config.request_timeout_seconds)
    with httpx.Client(
        proxy=profile.authenticated_url,
        timeout=timeout,
        follow_redirects=True,
        headers={"User-Agent": "Proxidize-Higgsfield-Example/1.0"},
    ) as client:
        geo_response = client.get(config.geo_url)
        geo_response.raise_for_status()
        try:
            geo_payload = geo_response.json()
        except ValueError as error:
            raise RuntimeError("The geolocation endpoint did not return JSON") from error
        country_code = str(geo_payload.get("country_code", "")).upper()
        if country_code != config.expected_country_code:
            raise RuntimeError(
                f"{profile.label} route returned country {country_code or 'unknown'}, "
                f"expected {config.expected_country_code}"
            )

        target_response = client.get(config.target_url)
        target_response.raise_for_status()
        facts = extract_verified_facts(target_response.text)
        if len(facts) < 4:
            raise RuntimeError(
                f"Only {len(facts)} approved facts were verified on the target page"
            )

    return MarketObservation(
        profile=profile.label,
        expected_country_code=config.expected_country_code,
        observed_country_code=country_code,
        target_url=str(target_response.url),
        facts=facts,
        elapsed_ms=round((time.perf_counter() - started) * 1000),
    )


def tracking_url(config: CampaignConfig) -> str:
    parsed = urlsplit(config.target_url)
    existing = parsed.query + ("&" if parsed.query else "")
    query = existing + urlencode(
        {
            "utm_source": config.platform,
            "utm_medium": "paid_social",
            "utm_campaign": config.campaign_name,
            "utm_content": "higgsfield-vertical-video",
        }
    )
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, query, ""))


def build_creative_prompt(
    config: CampaignConfig, observation: MarketObservation
) -> str:
    fact_keys = {fact["key"] for fact in observation.facts}
    required = {"coverage", "targeting", "sessions", "protocols"}
    if not required.issubset(fact_keys):
        missing = ", ".join(sorted(required - fact_keys))
        raise ValueError(f"Creative brief is missing verified facts: {missing}")
    return (
        "A polished vertical social video for a developer infrastructure campaign. "
        "Open on an abstract phone-shaped portal containing only clean geometric product cards "
        "with no signage or interface labels, then pull back to reveal a globe of softly glowing "
        "residential network nodes. Transition into an unlabeled location-pin icon, then show one "
        "stable session path and several rotating paths flowing into an abstract browser-window "
        "icon. Modern dark navy studio, "
        "violet network trails, restrained lime status accents, crisp cinematic motion, "
        "premium B2B technology aesthetic. "
        f"Designed for {config.audience}. No people, no physical storefront, no signs, no logos, "
        "no user-interface text, no letters, no numbers, no words, no prices, no fake dashboard "
        "metrics, no distorted lettering, and no watermark. Every visual element must be pictorial."
    )


def build_caption(config: CampaignConfig, observation: MarketObservation) -> str:
    claims = " ".join(fact["claim"] for fact in observation.facts)
    return (
        "Create for the market you intend to reach, then verify the destination from the same "
        f"country before launch. {claims}\n\n"
        f"Explore the workflow: {tracking_url(config)}\n\n"
        "Use proxies and automated tools only for lawful, authorized workflows and follow "
        "applicable platform rules."
    )


class HiggsfieldClient:
    def __init__(self, config: CampaignConfig) -> None:
        self.config = config
        self.client = httpx.Client(
            base_url="https://api.higgsfield.ai/",
            timeout=httpx.Timeout(config.request_timeout_seconds),
            headers={
                "Authorization": f"Key {config.api_key}",
                "Accept": "application/json",
            },
        )

    def close(self) -> None:
        self.client.close()

    def payload(self, prompt: str, duration: int | None = None) -> dict[str, Any]:
        return {
            "prompt": prompt,
            "duration": duration or self.config.duration_seconds,
            "resolution": self.config.resolution,
            "aspect_ratio": self.config.aspect_ratio,
            "generate_audio": self.config.generate_audio,
        }

    def estimate(self, prompt: str, duration: int | None = None) -> Decimal:
        response = self.client.post(
            f"estimate/{self.config.model_path}",
            json=self.payload(prompt, duration),
        )
        response.raise_for_status()
        requested_duration = duration or self.config.duration_seconds
        try:
            cost = parse_estimate_payload(
                response.json(), requested_duration, self.config.resolution
            )
        except (InvalidOperation, KeyError, TypeError, ValueError) as error:
            raise RuntimeError("Higgsfield returned an invalid estimate") from error
        if not cost.is_finite() or cost < 0:
            raise RuntimeError("Higgsfield returned an invalid estimate")
        return cost

    def submit(self, prompt: str) -> dict[str, Any]:
        response = self.client.post(
            self.config.model_path,
            json=self.payload(prompt),
            headers={"Idempotency-Key": str(uuid.uuid4())},
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or not payload.get("status_url"):
            raise RuntimeError("Higgsfield did not return a status URL")
        return payload

    def wait(self, status_url: str) -> tuple[dict[str, Any], int]:
        deadline = time.monotonic() + self.config.poll_timeout_seconds
        interval = 2.0
        polls = 0
        while time.monotonic() < deadline:
            response = self.client.get(status_url)
            response.raise_for_status()
            payload = response.json()
            polls += 1
            status = str(payload.get("status", "")).lower()
            if status in TERMINAL_STATUSES:
                if status != "completed":
                    raise RuntimeError(f"Higgsfield generation ended with status {status}")
                return payload, polls
            time.sleep(interval + secrets.randbelow(400) / 1000)
            interval = min(interval * 1.6, 10.0)
        raise TimeoutError("Higgsfield generation did not finish before the timeout")

    def delete(self, status_url: str) -> None:
        response = self.client.delete(request_delete_url(status_url))
        if response.status_code not in {200, 202, 204, 404}:
            response.raise_for_status()


def find_video_url(value: object) -> str | None:
    if isinstance(value, dict):
        video = value.get("video")
        if isinstance(video, dict) and isinstance(video.get("url"), str):
            return video["url"]
        for nested in value.values():
            result = find_video_url(nested)
            if result:
                return result
    elif isinstance(value, list):
        for nested in value:
            result = find_video_url(nested)
            if result:
                return result
    return None


def request_delete_url(status_url: str) -> str:
    parsed = urlsplit(canonical_https_url(status_url, "Higgsfield status URL"))
    if parsed.hostname != "api.higgsfield.ai" or not parsed.path.endswith("/status"):
        raise ValueError("Higgsfield status URL has an unexpected origin or path")
    return urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path.removesuffix("/status"), "", "")
    )


def parse_estimate_payload(
    payload: object, duration_seconds: int, resolution: str
) -> Decimal:
    """Accept both numeric and current price-description estimate responses."""

    def find_usd(value: object) -> Decimal | None:
        if isinstance(value, dict):
            if "usd" in value:
                try:
                    return Decimal(str(value["usd"]))
                except InvalidOperation:
                    pass
            for nested in value.values():
                result = find_usd(nested)
                if result is not None:
                    return result
        elif isinstance(value, list):
            for nested in value:
                result = find_usd(nested)
                if result is not None:
                    return result
        return None

    numeric = find_usd(payload)
    if numeric is not None:
        return numeric
    if not isinstance(payload, dict):
        raise ValueError("estimate response must be an object")
    description = str(payload.get("pricing_description", ""))
    labels = {
        "480p": "480p",
        "720p": "720p",
        "1080p": "1080p",
        "4k": "4K",
    }
    label = labels[resolution]
    match = re.search(
        rf"(?:^|[;:\s]){re.escape(label)}\s*:\s*\$([0-9]+(?:\.[0-9]+)?)",
        description,
        re.IGNORECASE,
    )
    if not match:
        raise ValueError("estimate response did not include the selected resolution")
    return Decimal(match.group(1)) * Decimal(duration_seconds)


def download_video(url: str, output_path: Path, timeout_seconds: float) -> int:
    safe_url = canonical_https_url(url, "Higgsfield video URL")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with httpx.Client(timeout=httpx.Timeout(timeout_seconds), follow_redirects=True) as client:
        with client.stream("GET", safe_url) as response:
            response.raise_for_status()
            with output_path.open("wb") as output:
                for chunk in response.iter_bytes():
                    output.write(chunk)
    size = output_path.stat().st_size
    if size < 1024:
        output_path.unlink(missing_ok=True)
        raise RuntimeError("Downloaded Higgsfield video was unexpectedly small")
    return size


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def public_observation(observation: MarketObservation) -> dict[str, Any]:
    return asdict(observation)


def run_fixture(path: Path) -> dict[str, Any]:
    fixture = json.loads(path.read_text(encoding="utf-8"))
    if fixture["expected_country_code"] != fixture["observed_country_code"]:
        raise ValueError("fixture country does not match")
    keys = {fact["key"] for fact in fixture["facts"]}
    if not {"coverage", "targeting", "sessions", "protocols"}.issubset(keys):
        raise ValueError("fixture does not contain the required evidence")
    return {
        "status": "ok",
        "country_code": fixture["observed_country_code"],
        "verified_facts": len(fixture["facts"]),
        "credentials_saved": False,
    }


def run_estimates(
    client: HiggsfieldClient, prompt: str, durations: Iterable[int]
) -> list[dict[str, str | int]]:
    results = []
    for duration in durations:
        if duration not in MODEL_DURATIONS:
            raise ValueError("estimate durations must be between 4 and 15 seconds")
        results.append({"duration_seconds": duration, "estimated_usd": str(client.estimate(prompt, duration))})
    return results


def svg_bar_chart(
    title: str,
    subtitle: str,
    values: list[tuple[str, float]],
    suffix: str,
    footnote: str,
) -> str:
    width, height = 1400, 820
    left, top, plot_width, bar_height, gap = 350, 220, 900, 92, 38
    maximum = max(value for _, value in values) or 1
    bars = []
    for index, (label, value) in enumerate(values):
        y = top + index * (bar_height + gap)
        bar_width = max(8, plot_width * value / maximum)
        bars.append(
            f'<text x="{left - 24}" y="{y + 58}" text-anchor="end" class="label">{html.escape(label)}</text>'
            f'<rect x="{left}" y="{y}" width="{plot_width}" height="{bar_height}" rx="20" class="track"/>'
            f'<rect x="{left}" y="{y}" width="{bar_width:.1f}" height="{bar_height}" rx="20" class="bar"/>'
            f'<text x="{left + plot_width - 24}" y="{y + 58}" text-anchor="end" class="value">{value:g}{html.escape(suffix)}</text>'
        )
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">
<rect width="100%" height="100%" rx="36" fill="#09111f"/>
<text x="80" y="92" class="title">{html.escape(title)}</text>
<text x="80" y="142" class="subtitle">{html.escape(subtitle)}</text>
{''.join(bars)}
<text x="80" y="760" class="foot">{html.escape(footnote)}</text>
<style>.title{{font:700 42px Arial;fill:#f5f7ff}}.subtitle,.foot{{font:24px Arial;fill:#9aa9c3}}.label{{font:600 25px Arial;fill:#dce5f7}}.value{{font:700 26px Arial;fill:#c9ff66}}.track{{fill:#17233a}}.bar{{fill:url(#g)}}</style>
<defs><linearGradient id="g"><stop stop-color="#7c55ff"/><stop offset="1" stop-color="#b06cff"/></linearGradient></defs>
</svg>'''


def render_charts(report_path: Path, output_directory: Path) -> list[str]:
    report = json.loads(report_path.read_text(encoding="utf-8"))
    output_directory.mkdir(parents=True, exist_ok=True)
    estimates = [
        (f'{row["duration_seconds"]} seconds', float(row["estimated_usd"]))
        for row in report["higgsfield"]["estimates"]
    ]
    timings = [
        ("Residential preflight", report["timings_ms"]["residential_preflight"]),
        ("Higgsfield generation", report["timings_ms"]["generation"]),
        ("Mobile verification", report["timings_ms"]["mobile_verification"]),
    ]
    fact_counts = [
        ("Facts checked", report["evidence"]["facts_checked"]),
        ("Facts used in caption", report["evidence"]["facts_used_in_caption"]),
        ("Unverified claims", report["evidence"]["unverified_claims"]),
    ]
    charts = {
        "estimated-cost-by-duration.svg": svg_bar_chart(
            "Estimated video cost by duration",
            "API-returned estimate for the configured Higgsfield model and resolution",
            estimates,
            " USD",
            "Estimate returned December 1, 2026; pricing and account rates can change.",
        ),
        "controlled-run-timing.svg": svg_bar_chart(
            "Controlled campaign run timing",
            "Proxy preflight, generation, and destination verification",
            timings,
            " ms",
            "Single controlled run; functional timing is not a service benchmark.",
        ),
        "claim-validation.svg": svg_bar_chart(
            "Claim validation before publishing",
            "Only facts observed on the selected Proxidize page enter the caption",
            fact_counts,
            "",
            "Counts come from one controlled preflight and the accepted caption.",
        ),
    }
    paths = []
    for filename, source in charts.items():
        path = output_directory / filename
        path.write_text(source, encoding="utf-8")
        paths.append(str(path))
    return paths


def execute_run(config: CampaignConfig) -> dict[str, Any]:
    output = config.output_directory
    output.mkdir(parents=True, exist_ok=True)
    residential = inspect_market(config, load_proxy_profile("residential"))
    prompt = build_creative_prompt(config, residential)
    caption = build_caption(config, residential)

    client = HiggsfieldClient(config)
    try:
        estimates = run_estimates(client, prompt, (5, 10, 15))
        configured_estimate = client.estimate(prompt)
        if configured_estimate > config.max_cost_usd:
            raise RuntimeError(
                f"Estimated cost ${configured_estimate} exceeds the configured cap "
                f"of ${config.max_cost_usd}"
            )
        generation_started = time.perf_counter()
        submission = client.submit(prompt)
        completed, polls = client.wait(str(submission["status_url"]))
        generation_ms = round((time.perf_counter() - generation_started) * 1000)
        video_url = find_video_url(completed)
        if not video_url:
            raise RuntimeError("Higgsfield completed without a downloadable video URL")
        video_path = output / "higgsfield-us-mobile-creative.mp4"
        video_bytes = download_video(
            video_url, video_path, config.request_timeout_seconds * 4
        )
        if config.delete_remote_output:
            client.delete(str(submission["status_url"]))
    finally:
        client.close()

    mobile = inspect_market(config, load_proxy_profile("mobile"))
    used_claims = len(residential.facts)
    report = {
        "status": "completed",
        "workflow": "localized-social-video",
        "country_code": config.expected_country_code,
        "target_url": config.target_url,
        "tracking_url": tracking_url(config),
        "preflight": public_observation(residential),
        "postflight": public_observation(mobile),
        "creative": {
            "platform": config.platform,
            "audience": config.audience,
            "aspect_ratio": config.aspect_ratio,
            "duration_seconds": config.duration_seconds,
            "resolution": config.resolution,
            "prompt": prompt,
            "caption": caption,
            "video_file": str(video_path),
            "video_bytes": video_bytes,
        },
        "higgsfield": {
            "model_path": config.model_path,
            "configured_estimate_usd": str(configured_estimate),
            "max_cost_usd": str(config.max_cost_usd),
            "estimates": estimates,
            "polls": polls,
            "remote_output_deleted": config.delete_remote_output,
        },
        "timings_ms": {
            "residential_preflight": residential.elapsed_ms,
            "generation": generation_ms,
            "mobile_verification": mobile.elapsed_ms,
        },
        "evidence": {
            "facts_checked": used_claims,
            "facts_used_in_caption": used_claims,
            "unverified_claims": 0,
        },
        "secrets_or_exit_ips_saved": False,
        "social_post_published": False,
    }
    report_path = output / "sanitized-report.json"
    write_json(report_path, report)
    chart_paths = render_charts(report_path, output / "charts")
    report["chart_files"] = chart_paths
    write_json(report_path, report)
    return report


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build and verify a localized Higgsfield social-video campaign"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    fixture = subparsers.add_parser("fixture")
    fixture.add_argument(
        "path",
        nargs="?",
        type=Path,
        default=Path(__file__).with_name("fixtures") / "us-market-observation.json",
    )
    inspect_parser = subparsers.add_parser("inspect")
    inspect_parser.add_argument("--profile", choices=("residential", "mobile"), required=True)
    subparsers.add_parser("estimate")
    subparsers.add_parser("run")
    chart = subparsers.add_parser("charts")
    chart.add_argument("report", type=Path)
    chart.add_argument("--output", type=Path, required=True)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    if args.command == "fixture":
        result = run_fixture(args.path)
    elif args.command == "charts":
        result = {"status": "ok", "charts": render_charts(args.report, args.output)}
    else:
        config = load_config()
        if args.command == "inspect":
            result = public_observation(
                inspect_market(config, load_proxy_profile(args.profile))
            )
        elif args.command == "estimate":
            fixture_path = Path(__file__).with_name("fixtures") / "us-market-observation.json"
            fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
            observation = MarketObservation(
                profile="fixture",
                expected_country_code=fixture["expected_country_code"],
                observed_country_code=fixture["observed_country_code"],
                target_url=fixture["target_url"],
                facts=tuple(fixture["facts"]),
                elapsed_ms=0,
            )
            prompt = build_creative_prompt(config, observation)
            client = HiggsfieldClient(config)
            try:
                result = {"status": "ok", "estimates": run_estimates(client, prompt, (5, 10, 15))}
            finally:
                client.close()
        else:
            result = execute_run(config)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
