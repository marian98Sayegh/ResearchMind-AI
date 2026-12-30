# ResearchMind AI V2.1 — Agent controller specification
Status: design contract, not a working agent runtime. Binding policy: SOP_V2.1.md (RM-SOP-002).

## Controller and lifecycle
n8n triggers the FastAPI run endpoint; FastAPI authorizes access and delegates a project run to the Python/LangGraph controller. The controller loads the approved plan and checkpoint before any network/LLM call. Use a database transaction and project lease/idempotency key to prevent overlapping schedules and duplicate persistence. On restart reconcile in-flight tasks and provider charges; never mark success without durable verified results.

Project states: DRAFT → AWAITING_APPROVAL → ACTIVE → AWAITING_CLOSURE → COMPLETED; ACTIVE may enter PAUSED_BUDGET, PAUSED_REVIEW or PAUSED_ERROR and resume only when its blocker has been cleared. Cancellation and access revocation stop further dispatch. Run states: queued, running, partial, blocked, failed, committed. Task states: queued, running, succeeded, failed, skipped, needs_review. Failed runs do not erase previous successful commits.

```mermaid
flowchart TD
    U[User request] --> O[Orchestrator: approved plan and state]
    N[n8n schedule] --> O
    O --> G{Authorized and budget available?}
    G -- No --> P[Pause / approval]
    G -- Yes --> R[Research / pending evidence]
    R --> D[Code: exact dedup and filter]
    D --> A[Analysis]
    A --> V[Verification]
    V -->|Insufficient evidence, authorized| R
    V -->|Verified claims| C[Select eligible quality checks]
    C --> X[Redundancy]
    C --> Y[Contradiction]
    C --> Z[Critic]
    X --> J{Material dispute?}
    Y --> J
    Z --> J
    J -- Yes --> B[Bounded evidence debate]
    J -- No --> S[Synthesis]
    B --> S
    S --> K[Validate citations, commit checkpoint]
    K --> E[Evaluation]
    E --> F[Optimization proposal if warranted]
    K --> O2[Next action / stop review]
```

The graph shows logical dependencies, not mandatory calls. Redundancy and contradiction can run in parallel over a common verified snapshot; Critic can run on relevant evidence independently. A failed or unverified claim may be reported as a review item but not presented as established fact. The controller is the only dispatcher; agent requests are proposals, not executable tool calls.

## Shared typed contract
All roles receive a validated task envelope:
- project_id, run_id, task_id, agent_id, plan_version, sop_version, instruction_version
- task_type, objective, scope, approved_sources, allowed_tools, input_refs (paper/claim/evidence IDs)
- checkpoint_version, deadline, estimated and reserved budget, retry_count, max_retries
- output_schema_version, model_id (if applicable), evidence snapshot/version

All roles return an envelope with the same correlation IDs, status (SUCCESS, NEEDS_REVIEW, INSUFFICIENT_EVIDENCE, RETRYABLE_ERROR, FATAL_ERROR, SKIPPED), typed payload, evidence_refs, uncertainty, warnings, proposed_next_actions, usage (model, tokens, measured latency, actual cost or unknown), and error (code and redacted summary if applicable). These are conceptual contracts; Pydantic classes must be implemented later. Validate reference existence, project ownership, current versions and allowed enum values in code prior to committing. JSON is transport, not an authorization mechanism. Model-generated cost/confidence may not substitute for measured usage or evidence.

Help requests carry target_agent, task_type, input_refs, reason, priority, estimated_cost, parent_task_id, remaining_rounds. Reject unauthorized, duplicate, cycling, out-of-scope, expired or over-budget requests; enqueue only when dependencies allow. Reserve budget atomically even when independent jobs run concurrently. No agent directly updates the source of truth except through validated controller operations.

## Core records (proposed)
Projects, PlanVersions, Runs, Tasks, SourceAttempts, Papers, PaperIdentifiers, ProjectPapers, Evidence, Claims, Verifications, ClaimRelations, DebateRounds, Decisions, Usage, Checkpoints, Reports, EvaluationResults, OptimizationProposals. Enforce project isolation; shared paper identity cannot silently leak private project notes. Paper identity and claim identity are separate. Persist all dissent and evidence links; distinguish source access E0-E3 from quality. Cache by source/evidence version, task purpose, model and instruction version; invalidate on relevant changes.

## Debate control
Start with independently generated assessments where feasible. Trigger only if a comparable material conflict or verification dispute exists, not when agents address unrelated aspects of a paper. Compare evidence support, context, methodological quality, and missing information using an explicit rubric; votes are diagnostic, not authority. Proposed maximum: two reassessment rounds, stop sooner for convergence or no new evidence, or when budget/time is exhausted. Keep initial assessments, subsequent changes, rationales and unresolved positions. If support fails, keep claim out of factual report until evidence is verified; ask for human review where needed. Do not silently promote minority evidence to truth or erase it.

## Operations
Default V1 schedule and limits (07:00 Asia/Jerusalem, max five new papers/day, three search attempts, goal ten) are proposal defaults for V2, not globally imposed. Each active V2 project must have an approved plan and enabled schedule. After target attainment seek closure approval; incompleteness due to cost/time/failed discovery is not success. Do not alter the running V1 automation. See individual role files for steps and acceptance cases.
