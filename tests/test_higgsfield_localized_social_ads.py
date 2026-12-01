from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path


MODULE_PATH = (
    Path(__file__).resolve().parents[1]
    / "examples"
    / "higgsfield-localized-social-ads"
    / "campaign.py"
)
SPEC = importlib.util.spec_from_file_location("higgsfield_localized_social_ads", MODULE_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("could not load the Higgsfield campaign example")
CAMPAIGN = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = CAMPAIGN
SPEC.loader.exec_module(CAMPAIGN)


class HiggsfieldLocalizedSocialAdsTests(unittest.TestCase):
    def config(self):
        return CAMPAIGN.CampaignConfig(
            api_key="key-id:key-secret",
            model_path="bytedance/seedance-2.0/text-to-video",
            duration_seconds=5,
            resolution="720p",
            aspect_ratio="9:16",
            generate_audio=False,
            delete_remote_output=False,
            max_cost_usd=Decimal("1.00"),
            target_url="https://proxidize.com/residential-proxies-pricing/",
            geo_url="https://ipwho.is/",
            expected_country_code="US",
            audience="US developers",
            platform="instagram",
            campaign_name="higgsfield-us-mobile-creative",
            output_directory=Path(".local/test"),
            request_timeout_seconds=30,
            poll_timeout_seconds=120,
        )

    def observation(self):
        return CAMPAIGN.MarketObservation(
            profile="residential",
            expected_country_code="US",
            observed_country_code="US",
            target_url="https://proxidize.com/residential-proxies-pricing/",
            facts=tuple(
                {"key": key, "claim": value["claim"]}
                for key, value in CAMPAIGN.SAFE_FACTS.items()
            ),
            elapsed_ms=100,
        )

    def test_proxy_url_encodes_credentials_and_redacts_them(self) -> None:
        proxy = CAMPAIGN.ProxyProfile(
            label="mobile",
            server="https://proxy.example:20000",
            username="account/sessions",
            password="private:value",
        )
        self.assertIn("account%2Fsessions:private%3Avalue@", proxy.authenticated_url)
        self.assertEqual(proxy.redacted_server, "https://proxy.example:20000")

    def test_rejects_credentials_embedded_in_public_urls(self) -> None:
        with self.assertRaisesRegex(ValueError, "must not contain credentials"):
            CAMPAIGN.canonical_https_url(
                "https://user:password@example.com/", "TARGET"
            )

    def test_extracts_only_allowlisted_facts(self) -> None:
        source = """
        <main>$1/GB, $25 for 25GB. 195+ countries. City and ISP targeting.
        Rotating and sticky sessions. HTTP, HTTPS and SOCKS5. Unused data rollover.
        Guaranteed access to every website.</main>
        """
        facts = CAMPAIGN.extract_verified_facts(source)
        self.assertEqual({fact["key"] for fact in facts}, set(CAMPAIGN.SAFE_FACTS))
        self.assertNotIn("Guaranteed", json.dumps(facts))

    def test_prompt_uses_a_visual_brief_without_fake_text_or_metrics(self) -> None:
        prompt = CAMPAIGN.build_creative_prompt(self.config(), self.observation())
        self.assertIn("no letters", prompt)
        self.assertIn("no physical storefront", prompt)
        self.assertIn("no fake dashboard metrics", prompt)
        self.assertNotIn("$1/GB", prompt)

    def test_tracking_url_has_campaign_parameters(self) -> None:
        url = CAMPAIGN.tracking_url(self.config())
        self.assertIn("utm_source=instagram", url)
        self.assertIn("utm_medium=paid_social", url)
        self.assertNotIn("key-secret", url)

    def test_builds_the_documented_request_deletion_url(self) -> None:
        delete_url = CAMPAIGN.request_delete_url(
            "https://api.higgsfield.ai/requests/request-id/status"
        )
        self.assertEqual(
            delete_url, "https://api.higgsfield.ai/requests/request-id"
        )
        with self.assertRaisesRegex(ValueError, "unexpected origin"):
            CAMPAIGN.request_delete_url(
                "https://example.com/requests/request-id/status"
            )

    def test_parses_numeric_and_description_estimates(self) -> None:
        numeric = CAMPAIGN.parse_estimate_payload({"estimate": {"usd": "0.25"}}, 5, "720p")
        self.assertEqual(numeric, Decimal("0.25"))
        description = CAMPAIGN.parse_estimate_payload(
            {
                "type": "description",
                "pricing_description": (
                    "Standard rates: 480p: $0.0804; 720p: $0.1735; "
                    "1080p: $0.4293; 4K: $0.8907."
                ),
            },
            5,
            "720p",
        )
        self.assertEqual(description, Decimal("0.8675"))

    def test_fixture_and_chart_outputs_are_sanitized(self) -> None:
        fixture = MODULE_PATH.with_name("fixtures") / "us-market-observation.json"
        result = CAMPAIGN.run_fixture(fixture)
        self.assertEqual(result["verified_facts"], 6)
        with tempfile.TemporaryDirectory() as directory:
            report = {
                "higgsfield": {
                    "estimates": [
                        {"duration_seconds": 5, "estimated_usd": "0.50"},
                        {"duration_seconds": 10, "estimated_usd": "1.00"},
                        {"duration_seconds": 15, "estimated_usd": "1.50"},
                    ]
                },
                "timings_ms": {
                    "residential_preflight": 100,
                    "generation": 5000,
                    "mobile_verification": 120,
                },
                "evidence": {
                    "facts_checked": 6,
                    "facts_used_in_caption": 6,
                    "unverified_claims": 0,
                },
            }
            report_path = Path(directory) / "report.json"
            report_path.write_text(json.dumps(report), encoding="utf-8")
            charts = CAMPAIGN.render_charts(report_path, Path(directory) / "charts")
            self.assertEqual(len(charts), 3)
            self.assertTrue(all(Path(path).stat().st_size > 1000 for path in charts))


if __name__ == "__main__":
    unittest.main()
