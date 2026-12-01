# Sanitized live-test record

Test date: November 23, 2026

Target market: United States

## Verified network paths

| Path | Authentication | Result | Sanitized observation |
| --- | --- | --- | --- |
| Mobile HTTPS | Username/password | Passed | US exit on a real mobile carrier network |
| Residential HTTPS | Username/password | Passed | US residential/network exit |
| Mobile SOCKS5 TCP | Username/password | Passed | US exit on a real mobile carrier network |
| Mobile SOCKS5 UDP | Username/password plus UDP ASSOCIATE | Passed | QUIC handshake completed through the negotiated UDP relay on port 443 |

The first protocol check returned the same sticky US mobile exit through the mobile HTTPS and SOCKS5 paths. The residential profile returned a separate US exit. Full IP addresses are intentionally omitted.

## HTTPS client matrix

Every client below completed a live IP-check request through both the mobile and residential HTTPS profiles:

| Client | Mobile HTTPS | Residential HTTPS |
| --- | --- | --- |
| cURL 7.88 | Passed | Passed |
| Undici 8.13.1 on Node.js 24 | Passed | Passed |
| Requests 2.34.2 | Passed | Passed |
| HTTPX 0.28.1 | Passed | Passed |
| Playwright 1.65.1 on Node.js | Passed | Passed |
| Playwright 1.65.2 on Python | Passed | Passed |
| Puppeteer 25.18.1 | Passed | Passed |
| Scrapy 2.20.0 | Passed | Passed |

Puppeteer ran with Chromium's sandbox disabled only because this validation environment runs as root inside an isolated container. The public example keeps sandboxing enabled by default. Selenium is syntax- and configuration-tested but is not included in the live username/password matrix because its standard proxy capability requires an IP-allowlisted endpoint for portable authenticated-proxy use.

## Extended crawler checks

| Client | Version | Validation |
| --- | --- | --- |
| Crawl4AI | 0.9.5 | Package import, per-run `ProxyConfig`, browser launch, and direct IP-check smoke test passed |
| scrapy-playwright | 0.0.48 | Package import, context-level proxy configuration, and Python compilation passed |

These two additions were validated without reusing the exposed test credentials, so they are not added to the earlier live username/password matrix.

## Second-batch integration checks

The eight integrations added after the original live run were validated without live proxy credentials.

| Client | Version or runtime | Local validation |
| --- | --- | --- |
| Axios | 1.21.1 on Node.js 24 | Unit tests and authenticated CONNECT smoke test passed |
| aiohttp | 3.14.5 on Python 3.11 | Compilation and authenticated CONNECT smoke test passed |
| PycURL | 7.49.0 on Python 3.11 | Compilation and authenticated CONNECT smoke test passed |
| PHP cURL | PHP 8.2 with libcurl 7.88 | Syntax and authenticated CONNECT smoke test passed |
| Go net/http | Go standard library | Compilation and authenticated CONNECT smoke test passed |
| Java HttpClient | Java 17 standard library | Compilation and authenticated CONNECT smoke test passed |
| C# HttpClient | .NET 8 standard library | Project build and authenticated CONNECT smoke test passed |
| Ruby Net::HTTP | Ruby standard library | Syntax and authenticated CONNECT smoke test passed |

Java, C#, and Ruby require an HTTP proxy endpoint for these standard-library configurations. The Go, Axios, aiohttp, PycURL, and PHP cURL examples accept the HTTP or HTTPS scheme supported by their clients.

## AgentMail price-monitor workflow

The AgentMail workflow received an additional controlled validation on November 25, 2026.

| Check | Result |
| --- | --- |
| Discover the assigned inbox from an inbox-scoped key with `auth.me()` | Passed |
| List messages within that key's inbox scope | Passed |
| Send a controlled workflow message | Passed |
| Repeat the identical send with one idempotency key | Passed; the API returned the same message and thread IDs |
| Retrieve the sent message and its thread | Passed |
| Reply and preserve the original thread | Passed |
| Run the repository's baseline-to-price-change fixture through the real gateway | Passed; the alert ledger recorded a retrievable message and thread |
| Reject unauthorized or non-exact reply commands | Passed in credential-free tests |
| Preserve a failed price-change observation for a safe retry | Passed in credential-free tests |

The API validation used one inbox-scoped key and a controlled self-addressed message. It did not test delivery to an unrelated external address. No key, email address, message ID, thread ID, or message content is stored in this repository.

## UDP acceptance criteria

The UDP test was considered successful only after all of these stages completed:

1. TCP connection to the SOCKS5 control endpoint.
2. SOCKS5 username/password authentication.
3. Successful `UDP ASSOCIATE` response with a relay address and port.
4. QUIC Initial datagrams sent through the SOCKS5 UDP relay.
5. Response datagrams returned through that relay.
6. TLS-authenticated QUIC handshake completion with the configured UDP/443 target.

The validation run received nine response datagrams and completed the QUIC handshake in approximately 495 ms. That number is a single functional check, not a latency benchmark or service-level claim.

## Higgsfield localized social-video workflow

The repository includes a controlled workflow that uses a residential route to verify an approved campaign landing page, submits an evidence-gated vertical video brief to Higgsfield after an API-returned cost estimate, and uses a mobile route to verify the landing page again before promotion.

The controlled test completed on December 1, 2026:

| Check | Sanitized result |
| --- | --- |
| Residential preflight | U.S. country match; six approved landing-page facts found in 4,307 ms |
| API estimates | $0.8675 for 5 seconds, $1.7350 for 10 seconds, and $2.6025 for 15 seconds at the selected 720p configuration |
| Accepted Higgsfield request | Completed after 20 polls and 174,184 ms |
| Accepted media | H.264, 720 × 1280, 24 fps, 5.042 seconds, 2,811,870 bytes |
| Mobile postflight | U.S. country match; the same six facts found in 2,201 ms |
| Claim gate | Six facts checked, six used in the long-form caption, zero unverified claims |
| Publication | Not automated; requires human approval and an official connector or ad manager |

The first technically successful render was rejected during visual QA because two sampled frames contained invented lettering. The brief was tightened to use pictorial-only elements, and a second bounded generation passed review across five sampled frames. Both five-second requests had the same $0.8675 API estimate, for a combined estimate of $1.7350; the provider's billing view remains authoritative for the charged amount.

The public record excludes the Higgsfield key, proxy credentials, exit IPs, remote asset URLs, request IDs, cookies, and browser state. Timings are functional observations from one run, not service benchmarks.

## Safety and interpretation

- An IP-check request validates routing, authentication, and visible egress. It does not establish success against every destination.
- One successful UDP/443 handshake validates the configured path, not all UDP applications or destinations.
- Sticky-session checks should be repeated within the intended session lifetime. Rotation checks should use intentionally different session identifiers.
- Concurrency should increase gradually and remain consistent with destination rules and responsible request pacing.
- Tests must keep TLS verification enabled and must not log proxy credentials.
