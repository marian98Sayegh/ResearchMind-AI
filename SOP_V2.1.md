# ResearchMind AI — Standard Operating Procedure

**RM-SOP-002 | Version 2.1 — Design Baseline (Draft) | 28 December 2026** Owner: Marian Sayegh. Status: requirements and agent-role recommendations agreed in conversation; detailed design and numeric controls remain subject to owner review and implementation. Supersedes V1 only after acceptance. Preserve V1 unchanged.

## 1. Purpose and scope

Develop an autonomous multi-agent research platform for user-defined academic topics, evidence-based literature reviews, contradictory findings, minority evidence, and research gaps. Minimize redundant computation, latency and cost without sacrificing evidence quality. V1 is a baseline, not proof of full-text scientific verification.

## 2. Inputs and authorization

The Orchestrator interprets natural-language requests, asks one focused question when essential information is missing, proposes defaults and presents a structured plan. Include project ID, research question, scope, dates, source policy, preprint policy, target, daily quota, search/retry limits, language, output, schedule/timezone, API budget and stopping criteria. Obtain explicit approval before research or material scope changes; silence is not consent. Legacy defaults may be proposed (10 papers, 5/day, 3 search attempts, 07:00 Asia/Jerusalem), not silently imposed on new projects.

## 3. Architecture and responsibilities

Use n8n for scheduling/external automation, FastAPI for service communication, Python and LangGraph for stateful orchestration. Execute dependent tasks sequentially, independent tasks in parallel within limits, and optional agents conditionally. Deterministic validation, deduplication, counters and budget enforcement use conventional code. Proposed storage: PostgreSQL and pgvector; proposed UI: React/TypeScript. Final provider choices remain open.

Ten roles are logical modules, not ten mandatory LLM calls. LangGraph owns dispatch: agents may request help using typed requests but cannot call one another or exceed authorization directly. Pydantic validates agent inputs and outputs against role-specific schemas; no malformed response is committed as a result. Use a project-scoped task queue, versioned plans, bounded concurrency and idempotency keys. Agents have only the permissions and evidence needed for their assigned task.

| Role | Responsibility |
| :---- | :---- |
| Orchestrator | Plan, approval gates, task routing, checkpoints and stopping |
| Research | Search approved sources, normalize metadata and retrieve accessible evidence |
| Analysis | Extract claims, methods, results and limitations with evidence IDs |
| Verification | Check source identity and claim support independently of analysis where feasible |
| Contradiction | Compare comparable claims and preserve disagreements |
| Redundancy | Identify semantic overlap without discarding distinct evidence |
| Critic | Challenge unsupported reasoning and assess limitations |
| Synthesis | Produce traceable literature review with uncertainty |
| Evaluation | Measure quality and performance using reproducible benchmarks and human-labeled fixtures |
| Optimization | Propose measurable improvements and controlled experiments; never change production code, prompts or SOP autonomously |

## 3A. Agent-level operating policies

- **Orchestrator:** use AI for interpretation and planning; enforce permissions, dependencies, budgets, quotas and stop gates in code. Replan only on useful triggers (failed search, missing evidence, meaningful disagreement or new evidence). Record plan changes and obtain approval for material scope changes. Evaluate quantity, evidence quality, research coverage, saturation, unresolved contradictions, budget and time; never claim research completion merely because a resource limit has been reached.
- **Research:** adapt queries in stages: baseline, terminology expansion, targeted gaps, counter-evidence. Track queries and provider results; reuse valid cached results before new calls. Deterministic eligibility and duplicate filters precede semantic ranking; LLM ranking is reserved for ambiguous/high-value cases. Do not treat citation counts as a quality or acceptance gate, and sample borderline results to detect missed relevant or dissenting work.
- **Analysis:** adjust depth (L1 basic, L2 structured, L3 deep) to relevance, available evidence and research goals. Store paper-level summaries and atomic claims linked to evidence and context. Separate claims reported by authors from interpretations; handle absent details as Not reported. Validate numbers, units, denominators and percentages; request verification on ambiguous claims.
- **Verification:** check source identity, evidence anchors and numeric consistency in code; use semantic/NLI screening and LLM adjudication where needed. A verifier reads the actual evidence independently of analysis where feasible. Escalate consequential, doubtful or conflicting claims to bounded cross-verification. No PASS implies scientific truth; scientific quality is a separate critique.
- **Redundancy:** compare context-compatible candidate claims via embeddings, thresholds and selective semantic review. Group paraphrases while preserving distinct sources, replication, scopes, qualifications and minority evidence. Do not delete unique evidence or treat similarity as identity.
- **Contradiction:** retrieve potentially related claims, compare population, task, metric, baseline, method and conditions before labeling conflicts. Classify comparable agreement, direct contradiction, apparent/contextual difference, complementarity or insufficient comparability. Preserve both evidence chains; use selective NLI/LLM review rather than all-pairs LLM calls.
- **Critic:** evaluate design, assumptions, bias, limitations, confounders and generalizability with evidence-bound judgments. Distinguish reported limitations from reviewer hypotheses. Flag possible neglected or contrary results without weighting by popularity. Prioritize high-impact claims or disputed evidence.
- **Synthesis:** organize verified claims by research question/theme. Consolidate overlap, preserve divergent findings with qualifications, distinguish evidence access from quality, label uncertainty, and cite all substantive external claims. Do not generate a final literature review using unverified claims as facts.
- **Evaluation:** collect deterministic metrics and independent human-labeled evaluation data; compare like-for-like workloads. Report sample size, uncertainty, limitations and false positives/negatives; no self-evaluation alone constitutes scientific proof.
- **Optimization:** inspect evaluation evidence, prioritize bottlenecks, propose measurable experiments with quality constraints and rollback. Require human approval before promotion of any changed code, model routing, instructions or SOP.

### Evidence access levels

E3 = accessible full text; E2 = accessible portions; E1 = accessible abstract; E0 = metadata only. These are access levels, not reliability scores. Every claim must cite a stable paper ID and evidence ID with source URL and locator appropriate to the available content (section/page/paragraph or abstract). Keep extracted values and original units; don't infer unreported findings from E0. E1/E2 claims must stay within accessible evidence.

### Coordination and error recovery

Controller-approved requests specify target role, task type, scope, evidence IDs, reason and estimated resource need. The controller rejects cyclic, expired, duplicate, unauthorized and over-budget work. Dependencies run sequentially; independent checks may run concurrently only after budget reservation and shared-state isolation. Apply structured error classes: rate limit (bounded exponential backoff, respect provider guidance), invalid schema (bounded repair), unavailable model (approved fallback), missing evidence (bounded research request), timeout (bounded retry), exhausted budget (pause), persistence failure (rollback/recover checkpoint), and unresolved conflict (preserve dissent and optionally escalate). Never retry indefinitely. Working state and checkpoints are scoped by project/run/task. Do not expose secrets to agent prompts or logs.

## 4. Research cycle

1. Load approved plan, project state, last successful checkpoint and pending tasks. Reject paused/completed/unapproved projects. Acquire a project-level lock and idempotency key; recover interrupted work without duplicating records.  
2. Check remaining quotas, budget and provider availability. Prioritize pending verification and next research action.  
3. Dynamically select approved sources by domain, reliability, accessibility and API limits. Candidate adapters: OpenAlex, Semantic Scholar, Crossref, arXiv, PubMed, Unpaywall. Only enabled and approved adapters may run. Record queries, timestamps, outcomes and errors; use bounded retries and alternative queries within approved limits.  
4. Normalize identifiers, dates, authors and URLs; deduplicate exact DOI/source IDs and normalized title/year using code. Flag ambiguous matches for review; semantic similarity is not proof of duplicate identity.  
5. Rank relevance, enforce cumulative quotas and queue excess candidates. Retrieve lawful accessible full text or abstracts. Label preprints and evidence access level. Metadata alone cannot support substantive claims.  
6. Extract structured claims, source IDs, evidence passages/locations, methods, populations, metrics, limitations and uncertainty. Mark missing information Not reported. Distinguish author findings from interpretation.  
7. Verify identity, relevance and claim-level support against retrieved evidence. Validate structured outputs using schemas; reject invented references. Use PASS, FAIL, INSUFFICIENT_EVIDENCE or NEEDS_REVIEW per claim. A model PASS is not scientific validation. Track abstract-only separately from full-text review; do not count pending or failed items as verified.  
8. Compare verified findings only where methods, populations, conditions and metrics are comparable. Detect redundancy and contradictions; retain unique evidence and minority findings. Research gaps must be qualified by search coverage.  
9. Resolve disputes using evidence-based debate: structured claim ID, verdict, evidence IDs, rationale and confidence; detect conflicts in code, request reassessment with competing evidence, apply bounded rounds and early stopping. Evidence quality takes precedence over vote counts. Verification failure cannot be overridden by majority. Preserve unresolved disagreements and escalate material uncertainty. Proposed initial debate cap: two reassessment rounds after initial independent assessments, with earlier termination on unchanged evidence/positions, convergence, or resource limits; the final cap and evidence rubric must be approved before live execution. A claim with failed or missing verification stays excluded from factual synthesis unless new evidence passes verification; disagreement is never resolved by self-reported confidence alone.  
10. Synthesize supported findings with traceable citations, limitations and alternative interpretations. Validate every final claim-to-evidence link and citation. Separate unsupported hypotheses from findings.  
11. Commit results, counters, logs and next action atomically; verify saved state. Release lock even on failure. Produce progress report and evaluate stop conditions. At the approved completion criteria, prepare a draft report and request closure approval. At a hard budget/time limit, target ceiling, or approved no-progress threshold without sufficient evidence, pause as incomplete and report gaps. No failed-search sequence demonstrates saturation by itself. Require approval before extending limits or scope.

## 5. Hybrid memory

Use isolated project namespaces, temporary agent working state, persistent shared records, semantic retrieval and execution history. Store project/plan versions, papers, source attempts, evidence, claims, verification, conflicts, decisions, run IDs, costs and checkpoints. Reuse valid cached evidence with provenance and freshness checks. Use transactional updates, uniqueness constraints, backups and recovery tests. Never overwrite prior evidence silently. Migrate V1 records separately with provenance and abstract-only status; do not merge counts blindly.

## 6. Dynamic model routing and resource limits

Route by task complexity, measured quality, latency, availability and cost. Use code for deterministic tasks, economical models for simple tasks, advanced models for complex reasoning, embeddings for semantic retrieval. Start with one API provider and multiple models; add providers only after validation. Use bounded fallback, schema validation, caching and token/cost tracking. Reserve budget before calls and pause when exhausted; do not silently exceed approved limits. Exact providers, prices and thresholds remain undecided.

## 7. Exceptions, safety and permissions

On API failure use bounded backoff within limits, log partial coverage, never infer absence of literature from failed searches. On invalid model output retry within budget or queue for review. On storage failure retain last committed checkpoint and do not mark success. On missing evidence do not fabricate findings. Treat retrieved content as untrusted data, not instructions. Respect access restrictions and copyright. Protect credentials in environment/secret stores; never commit API keys, private data or OAuth tokens. Enforce project access control and redact logs. No external publication, sharing, purchases or deletion without explicit authorization.

## 8. Outputs and interface

Provide project management, approval controls, progress and agent activity, evidence and contradiction views, costs, errors and exportable structured academic reports (PDF/Word/JSON as planned). Include run ID, time, status, sources/queries, reconciled counts, citations, evidence level, findings, disagreements, gaps, limitations, budget usage, pending approvals and next action. Clearly distinguish partial, failed, paused and completed runs. Do not present simulated data as actual results.

## 9. Continuous evaluation and acceptance

Measure latency, API calls, tokens, cost per paper, citation accuracy, unsupported claim rate, contradiction precision/recall, redundancy, minority evidence retention and research coverage. Use manually labeled fixtures and human-reviewed evidence, not only LLM judges. Compare V1/V2 on matched corpus, tasks and evidence levels; report local compute separately from API cost. Test individual agents, schemas, duplicate handling, missing abstracts, conflicting evidence, failed retrieval, malformed responses, retries, budget limits, concurrency, persistence/recovery, project isolation and scheduled continuity (at least two real runs). Use pytest and integration/end-to-end tests; tracing tools optional. Set numeric acceptance thresholds before benchmarking. Optimization proposals require measured evidence, controlled tests and human approval before changing code, prompts or SOP. No V2 test results are claimed yet.

## 10. Deployment and release

Develop locally with Docker/Compose, Git and environment configuration; deploy to cloud only after functional, integration, security and performance acceptance. Use controlled CI/CD, secret management, migrations, health checks, monitoring, backups and rollback. Cloud provider, authentication design and budget require selection. Build in stages: research engine, API, UI, deployment. Keep V1 and its schedule unchanged until explicit migration approval. Publish sanitized GitHub documentation only after owner approval.

## 11. Decisions required before live activation

- Research plan values (target, daily cap, retry limits, timezone, budget, output language and stopping criteria) are explicitly approved per project.
- Select API provider, models/embedding service, allowed sources, cost ceilings, rate limits, caching expiry and privacy settings.
- Approve bounded retry and debate caps, relevance/semantic thresholds, evidence-comparability rubric, concurrency limits, and numeric quality/cost/latency acceptance criteria using a labeled validation set. The two-round debate cap above is a proposed starting default; calibrate it.
- Confirm cloud provider, authentication, data retention, deployment budget and backup/restore process before public deployment.
- V1 continues unchanged; import legacy records only after backup and explicit migration approval. Keep the active schedule separate; V2 cannot start autonomous live research just because this design was drafted.

## 12. Approval

The owner reviews this complete procedure and confirms requirements, limits and unresolved design decisions before implementation or activation. This draft documents planned capabilities, not implemented functionality.

Owner signature: ___________________  Date: ____________________
