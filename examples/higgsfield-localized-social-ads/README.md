# Higgsfield Localized Social Ads With Proxidize

This example turns a market-specific landing-page check into a Higgsfield video brief, generates one vertical video after an account-specific cost estimate, and verifies the destination from a US mobile route before promotion.

The proxy is not inserted into Higgsfield. Proxidize verifies the localized web experience before and after generation; the Higgsfield API call remains direct. Publish through Higgsfield's official OAuth social connectors or the social platform's own ad manager.

## Workflow

1. Request the selected landing page through a US residential access point.
2. Confirm the route country without storing the exit IP.
3. Allowlist factual claims found on that page.
4. Build a text-to-video brief that avoids fabricated text and metrics.
5. Ask Higgsfield for API-returned 5-, 10-, and 15-second estimates.
6. Stop if the configured generation estimate exceeds the local cost cap.
7. Generate, poll with backoff, and download the video without forwarding API authorization to the output CDN.
8. Request the landing page through a US mobile access point and verify the country again.
9. Save a sanitized report, caption, tracking URL, and SVG charts.

The script does not publish a social post, sign into an account, rotate accounts, or automate engagement.

## Set up with uv

From the repository root:

```bash
uv venv --python 3.11.5
uv sync --locked
cp examples/higgsfield-localized-social-ads/.env.example .env.higgsfield.local
```

Add private credentials to `.env.higgsfield.local`. Keep the server, username, and password in separate variables. Never commit that file.

Validate the deterministic fixture without credentials or network access:

```bash
uv run python examples/higgsfield-localized-social-ads/campaign.py fixture
```

Inspect one approved market route without making a generation request:

```bash
uv run --env-file .env.higgsfield.local \
  python examples/higgsfield-localized-social-ads/campaign.py \
  inspect --profile residential
```

Request estimates without generating a video:

```bash
uv run --env-file .env.higgsfield.local \
  python examples/higgsfield-localized-social-ads/campaign.py estimate
```

Run the controlled workflow:

```bash
uv run --env-file .env.higgsfield.local \
  python examples/higgsfield-localized-social-ads/campaign.py run
```

Outputs go to `.local/higgsfield-localized-social-ads/`, which Git ignores. The report excludes API keys, proxy credentials, exit IPs, cookies, Higgsfield status URLs, and remote asset URLs.

## Promotion checklist

- Review the generated video and caption manually.
- Add a clear call to action in the post or ad UI; the generated video intentionally contains no readable text.
- Publish through an official connector or the platform's ad manager.
- Use the generated UTM URL as the destination.
- Start with a small US audience and compare qualified landing-page visits, not vanity engagement.
- Recheck the landing page from the intended market before each material campaign change.
- Follow advertising rules, platform terms, intellectual-property rules, and applicable privacy law.

Higgsfield credentials use the `KEY_ID:KEY_SECRET` format and must remain server-side. Rotate any key that appears in a message, screenshot, log, or repository. Generated outputs are temporary, so move approved assets into your own storage before the provider's retention window ends.

Open the [Higgsfield proxy integration](https://proxidize.com/integrations/higgsfield/) for the concise setup, or read the complete guide at [Create Localized Social Media Ads With Higgsfield AI and Proxidize](https://proxidize.com/blog/higgsfield-ai-social-media-ads/).
