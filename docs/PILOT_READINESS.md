# Pilot readiness (offline verification only)

**Status: ready to run, NOT run.** No live or paid call has been made. Everything below was verified with the real Anthropic SDK
(2.25.0) against an in-process mock HTTP transport, plus mock sources and providers. A live pilot needs the owner's explicit approval.

## Maximum cost
The hard ceiling is the plan budget: reservations are taken atomically before each call and the database refuses to exceed it.
The table is the code's own worst case for ONE cycle (`estimate_pilot_cost`): every paper analysed and verified, one synthesis,
every task retried to its limit (2 retries) = `(2N+1) x 3` calls, each charged at the reservation (8,000 input tokens + the full output cap).
"Typical" assumes 3,000 input / 1,500 output tokens per call and no retries.

| Model (list price $/M in/out) | Papers | Output cap | Reserve per call | **Worst case** | Typical |
|---|---|---|---|---|---|
| Haiku 5.5 ($0.10 / $0.50) | 10 | 4,000 | $0.0028 | **$0.18** | $0.02 |
| Sonnet 5.6 ($2 / $10) | 10 | 4,000 | $0.056 | **$3.53** | $0.44 |
| Sonnet 5.6 ($2 / $10) | 10 | 8,000 | $0.096 | **$6.05** | $0.44 |
| Opus 5.6 ($4 / $20) | 10 | 4,000 | $0.112 | **$7.06** | $0.88 |
| Opus 5.6 ($4 / $20) | 10 | 8,000 | $0.192 | **$12.10** | $0.88 |

Prices are the list prices I hold (cached 2026-12-10, standard rate, prompts under 100K tokens); **the owner must confirm current prices**,
because the code uses only the prices you configure. OpenAlex and arXiv are free. Not included: taxes, or a provider charging more than
its token metadata reports. A single call can exceed its reservation only if the provider counts more than 8,000 input tokens or more
than the output cap; the input limit is enforced locally (chars/3 over-counts tokens), the output limit by `max_tokens`.

## What was verified (tests/integration/test_stage6.py)
- **SDK compatibility:** request is exactly `{model, max_tokens, system, messages}` (no sampling parameters, no thinking override);
  the SDK sends `Authorization: Bearer` and API version `2026-10-21`; usage is read from `usage.input_tokens/output_tokens`;
  SDK retries are off (one HTTP request per attempt, confirmed).
- **Failure classification:** 400/401/403/404/413/422/429 = refused before processing, known not billed (reservation released).
  408/409/5xx/529, timeouts, connection errors = outcome unknown (charge kept as `uncertain`, paid dispatch stops until you reconcile).
  Truncated (`max_tokens`) or refused outputs = billed, rejected, retried within the limit. Source outages cost nothing.
- **Token limits and reservations:** oversized input is refused locally without a call; one reservation = max input x max output,
  so it is a true ceiling; the pilot requires `max_concurrency = 1`, so a failure stops all further paid calls.
- **Model configuration:** exact model id format, positive prices, output cap 256..128,000, and a spending cap that must cover at least one call.

## Before the first live run (owner actions)
1. Choose the model and confirm its price. Set `RM_MODEL_ID`, `RM_PRICE_IN_MICROUSD_PER_MTOK`, `RM_PRICE_OUT_MICROUSD_PER_MTOK`
   (micro-USD per million tokens), `RM_MAX_OUTPUT_TOKENS` (4,000 default; use 8,000 for always-thinking models, whose thinking counts
   toward the cap), `RM_PILOT_CAP_MICROUSD`, `RM_DB_NAME` (a migrated database), optional `RM_MAILTO`.
2. Provide credentials the SDK reads itself (`ant auth login`, or `ANTHROPIC_API_KEY`). Nothing is stored in the repo.
3. Create the project with sources `openalex`/`arxiv`, `target_papers <= 10`, `max_concurrency 1`, budget <= the cap, then approve it.
4. Run `python scripts/run_pilot.py --project ... --owner ... --key ... --confirm-live` (it refuses without the flag).

## Known gaps
- Not verified against the live API: model availability, real token counts, rate limits, and real abstract quality. Expect to learn these in the first run.
- No server-side refusal fallback is configured; a refusal is billed, rejected and retried (bounded), not rerouted.
- The Stage 6 item in the original plan (human-labeled claim set and numeric acceptance thresholds) is not done; it needs your labeling time and targets.
