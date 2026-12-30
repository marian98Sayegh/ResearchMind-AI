# ResearchMind V2.1 — planned lab and evaluation
These are acceptance scenarios, not test results. No backend implementation or live calls were made while creating this design pack.

## First implementation gate
Start with deterministic fixtures; use mocked adapters and model responses. Validate shared Pydantic schemas, claims and evidence IDs, plan authorization, API budgets and status transitions. For each role, execute the four acceptance cases specified in its SKILL.md. Add malformed payloads and missing context tests. Require all permission, budget, citation, idempotency and rollback invariants to pass before real API use.

| Integration scenario | Expected behavior |
|---|---|
| Unapproved plan / ambiguous approval | No search, paid model call or schedule activation |
| Duplicate record from two academic sources | One canonical paper, provenance retained |
| Missing abstract/full text | E0 candidate only; no invented claim |
| Concurrent runs / repeated webhook | No overlapping project work or duplicate commit |
| Invalid JSON / unavailable LLM | Bounded repair/fallback or NEEDS_REVIEW |
| API rate limit or zero successful source attempts | Partial/blocked, explicit coverage and errors, no invented research progress |
| Database interruption before commit | Recover prior checkpoint, no false success |
| Conflicting comparable claims / differing contexts | Correct relation and evidence retention; bounded review without majority overriding verification |
| Exhausted debate budget / disagreement unchanged | Stop, preserve unresolved positions and indicate review |
| Budget exhausted with unmet goal | Pause incomplete, no unapproved spending |
| Cross-project reference or unauthorized tool request | Reject and record safe redacted event |
| Report contains unsupported or nonexistent citation | Block final report or revise unsupported claim |
| Two scheduled cycles with committed state | Second run reads first checkpoint, no double counting, continuation verified |

## Comparative evaluation
Use a frozen, human-labeled paper/claim dataset with known duplicates, contradictory/complementary findings, varying evidence access and minority findings. Partition calibration from held-out evaluation. Record dataset, versions, provider/model, configurations, number of trials, time and evidence levels. Compare the legacy V1 on a matched abstract-only subset; separately evaluate V2 full-text capabilities and ablations (baseline pipeline vs conditional redundancy/contradiction/critic/debate). Never combine simulated and live results.

Report latency (median/p95), call counts, tokens, costs per verified paper (separate local compute), citation validity and claim support, contradiction precision/recall, repeated proposition rate, minority evidence retention, question coverage, recovery and scheduling continuity. Define denominators and unknowns. Agree numeric thresholds before experiments; no arbitrary accuracy/cost targets are claimed. A speed/cost gain must not bypass verification or discard significant evidence. Create actual test receipts and benchmark report only after tests are run.
