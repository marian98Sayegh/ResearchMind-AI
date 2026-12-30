-- ResearchMind V2.1, proposed initial PostgreSQL migration.
-- Run in a NEW, dedicated database only after review. No shared/legacy data migration.
BEGIN;
CREATE SCHEMA researchmind;
SET LOCAL search_path TO researchmind, public;

CREATE TABLE projects (
  project_id uuid PRIMARY KEY,
  owner_id text NOT NULL CHECK (length(owner_id)>0),
  title text NOT NULL,
  status text NOT NULL DEFAULT 'DRAFT' CHECK (status IN
    ('DRAFT','AWAITING_APPROVAL','ACTIVE','AWAITING_CLOSURE','COMPLETED','PAUSED_BUDGET','PAUSED_REVIEW','PAUSED_ERROR','CANCELLED')),
  active_plan_version integer,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE plan_versions (
  project_id uuid NOT NULL REFERENCES projects(project_id),
  version integer NOT NULL CHECK(version>0),
  question text NOT NULL,
  scope text NOT NULL CHECK(length(btrim(scope))>0),
  approved_sources text[] NOT NULL CHECK(cardinality(approved_sources)>0),
  allow_preprints boolean NOT NULL,
  target_papers integer NOT NULL CHECK(target_papers>0),
  daily_cap integer NOT NULL CHECK(daily_cap>0),
  max_search_attempts integer NOT NULL CHECK(max_search_attempts>0),
  max_debate_rounds integer NOT NULL CHECK(max_debate_rounds>=0),
  budget_microusd bigint NOT NULL CHECK(budget_microusd>=0),
  timezone text NOT NULL,
  schedule_time time,
  report_language text NOT NULL,
  stopping_criteria jsonb NOT NULL CHECK(jsonb_typeof(stopping_criteria)='array'),
  approved_by text,
  approved_at timestamptz,
  PRIMARY KEY(project_id, version),
  CHECK ((approved_by IS NULL) = (approved_at IS NULL))
);
ALTER TABLE projects ADD CONSTRAINT active_plan_fk
  FOREIGN KEY(project_id,active_plan_version) REFERENCES plan_versions(project_id,version);
-- Activation additionally requires owner authorization and an approved plan in the controller transaction.

CREATE TABLE runs (
  project_id uuid NOT NULL,
  run_id uuid NOT NULL,
  plan_version integer NOT NULL,
  idem_key text NOT NULL,
  status text NOT NULL CHECK(status IN ('queued','running','partial','blocked','failed','committed')),
  triggered_at timestamptz NOT NULL DEFAULT now(),
  completed_at timestamptz,
  lease_until timestamptz,
  trigger_kind text NOT NULL CHECK(trigger_kind IN ('schedule','manual','resume','benchmark')),
  PRIMARY KEY(project_id,run_id),
  UNIQUE(project_id,idem_key),
  FOREIGN KEY(project_id,plan_version) REFERENCES plan_versions(project_id,version),
  CHECK(completed_at IS NULL OR completed_at >= triggered_at)
);
CREATE UNIQUE INDEX one_open_run_per_project ON runs(project_id)
  WHERE status IN ('queued','running');

CREATE TABLE tasks (
  project_id uuid NOT NULL,
  run_id uuid NOT NULL,
  task_id uuid NOT NULL,
  agent_id text NOT NULL CHECK(agent_id IN ('orchestrator','research','analysis','verification','redundancy','contradiction','critic','synthesis','evaluation','optimization')),
  task_type text NOT NULL,
  status text NOT NULL CHECK(status IN ('queued','running','succeeded','failed','skipped','needs_review')),
  parent_task_id uuid,
  retry_count integer NOT NULL DEFAULT 0 CHECK(retry_count>=0),
  max_retries integer NOT NULL CHECK(max_retries>=0),
  instruction_version text NOT NULL,
  input_snapshot jsonb NOT NULL,
  output jsonb,
  deadline timestamptz NOT NULL,
  PRIMARY KEY(project_id,run_id,task_id),
  FOREIGN KEY(project_id,run_id) REFERENCES runs(project_id,run_id),
  FOREIGN KEY(project_id,run_id,parent_task_id) REFERENCES tasks(project_id,run_id,task_id),
  CHECK(retry_count<=max_retries),
  CHECK(parent_task_id IS NULL OR parent_task_id<>task_id)
);
CREATE TABLE task_dependencies (
  project_id uuid NOT NULL, run_id uuid NOT NULL, task_id uuid NOT NULL, prerequisite_id uuid NOT NULL,
  PRIMARY KEY(project_id,run_id,task_id,prerequisite_id),
  FOREIGN KEY(project_id,run_id,task_id) REFERENCES tasks(project_id,run_id,task_id),
  FOREIGN KEY(project_id,run_id,prerequisite_id) REFERENCES tasks(project_id,run_id,task_id),
  CHECK(task_id<>prerequisite_id)
);
CREATE TABLE source_attempts (
  project_id uuid NOT NULL, run_id uuid NOT NULL, attempt_id uuid NOT NULL,
  source text NOT NULL, query text NOT NULL, attempted_at timestamptz NOT NULL DEFAULT now(),
  status text NOT NULL CHECK(status IN ('success','empty','rate_limited','failed')),
  result_count integer CHECK(result_count>=0), error_code text,
  PRIMARY KEY(project_id,attempt_id),
  FOREIGN KEY(project_id,run_id) REFERENCES runs(project_id,run_id)
);

-- Paper identity is deliberately project-scoped in V2.1: independent projects do not share private notes
-- or implicitly share evidence. Exact identifiers deduplicate within each project.
CREATE TABLE papers (
  project_id uuid NOT NULL REFERENCES projects(project_id),
  paper_id uuid NOT NULL,
  title text NOT NULL CHECK(length(title)>0),
  publication_year integer CHECK(publication_year BETWEEN 1000 AND 9999),
  authors text[] NOT NULL DEFAULT '{}',
  publication_type text NOT NULL CHECK(publication_type IN ('peer_reviewed','preprint','other','unknown')),
  canonical_url text NOT NULL,
  status text NOT NULL CHECK(status IN ('candidate','queued','pending_evidence','analyzed','rejected','needs_review','reviewed')),
  added_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY(project_id,paper_id)
);
CREATE TABLE paper_identifiers (
  project_id uuid NOT NULL, paper_id uuid NOT NULL,
  namespace text NOT NULL, normalized_identifier text NOT NULL,
  PRIMARY KEY(project_id,namespace,normalized_identifier),
  FOREIGN KEY(project_id,paper_id) REFERENCES papers(project_id,paper_id)
);
CREATE TABLE paper_sources (
  project_id uuid NOT NULL, paper_id uuid NOT NULL, attempt_id uuid NOT NULL, source_record_id text NOT NULL,
  PRIMARY KEY(project_id,paper_id,attempt_id,source_record_id),
  FOREIGN KEY(project_id,paper_id) REFERENCES papers(project_id,paper_id),
  FOREIGN KEY(project_id,attempt_id) REFERENCES source_attempts(project_id,attempt_id)
);
CREATE TABLE evidence (
  project_id uuid NOT NULL, paper_id uuid NOT NULL, evidence_id uuid NOT NULL,
  access_level text NOT NULL CHECK(access_level IN ('E1','E2','E3')),
  source_url text NOT NULL, locator text NOT NULL, content text NOT NULL CHECK(length(btrim(content))>0),
  retrieved_at timestamptz NOT NULL, content_hash text NOT NULL CHECK(content_hash ~ '^[0-9a-f]{64}$'),
  PRIMARY KEY(project_id,evidence_id),
  UNIQUE(project_id,paper_id,evidence_id),
  UNIQUE(project_id,paper_id,source_url,locator,content_hash),
  FOREIGN KEY(project_id,paper_id) REFERENCES papers(project_id,paper_id)
);
-- E0 means no evidence row, never empty evidence pretending to support a claim.
CREATE TABLE claims (
  project_id uuid NOT NULL, paper_id uuid NOT NULL, claim_id uuid NOT NULL,
  statement text NOT NULL CHECK(length(btrim(statement))>0),
  claim_kind text NOT NULL CHECK(claim_kind IN ('author_report','analyst_interpretation','derived')),
  context jsonb NOT NULL CHECK(jsonb_typeof(context)='object'),
  limitations text[] NOT NULL DEFAULT '{}',
  supersedes_claim_id uuid,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY(project_id,claim_id),
  UNIQUE(project_id,paper_id,claim_id),
  FOREIGN KEY(project_id,paper_id) REFERENCES papers(project_id,paper_id),
  FOREIGN KEY(project_id,paper_id,supersedes_claim_id) REFERENCES claims(project_id,paper_id,claim_id),
  CHECK(supersedes_claim_id IS NULL OR supersedes_claim_id<>claim_id)
);
CREATE TABLE claim_evidence (
  project_id uuid NOT NULL, paper_id uuid NOT NULL, claim_id uuid NOT NULL, evidence_id uuid NOT NULL,
  PRIMARY KEY(project_id,claim_id,evidence_id),
  FOREIGN KEY(project_id,paper_id,claim_id) REFERENCES claims(project_id,paper_id,claim_id),
  FOREIGN KEY(project_id,paper_id,evidence_id) REFERENCES evidence(project_id,paper_id,evidence_id)
);
CREATE TABLE verifications (
  project_id uuid NOT NULL, verification_id uuid NOT NULL, claim_id uuid NOT NULL, run_id uuid NOT NULL,
  verdict text NOT NULL CHECK(verdict IN ('PASS','FAIL','INSUFFICIENT_EVIDENCE','NEEDS_REVIEW')),
  rationale text NOT NULL, verifier_model text, instruction_version text NOT NULL,
  evidence_snapshot text NOT NULL, checked_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY(project_id,verification_id),
  UNIQUE(project_id,claim_id,verification_id),
  FOREIGN KEY(project_id,claim_id) REFERENCES claims(project_id,claim_id),
  FOREIGN KEY(project_id,run_id) REFERENCES runs(project_id,run_id)
);
CREATE TABLE verification_evidence (
  project_id uuid NOT NULL, verification_id uuid NOT NULL, claim_id uuid NOT NULL, evidence_id uuid NOT NULL,
  PRIMARY KEY(project_id,verification_id,evidence_id),
  FOREIGN KEY(project_id,claim_id,verification_id) REFERENCES verifications(project_id,claim_id,verification_id),
  FOREIGN KEY(project_id,claim_id,evidence_id) REFERENCES claim_evidence(project_id,claim_id,evidence_id)
);
CREATE TABLE claim_relations (
  project_id uuid NOT NULL, relation_id uuid NOT NULL, run_id uuid NOT NULL,
  left_claim_id uuid NOT NULL, right_claim_id uuid NOT NULL,
  relation_type text NOT NULL CHECK(relation_type IN ('AGREEMENT','DIRECT_CONTRADICTION','CONTEXTUAL_DIFFERENCE','COMPLEMENTARY','INSUFFICIENT_COMPARABILITY','PARAPHRASE','PARTIAL_OVERLAP','INDEPENDENT_REPLICATION','NOT_REDUNDANT','IDENTICAL_WORDING','AMBIGUOUS')),
  rationale text NOT NULL, context_comparison jsonb NOT NULL,
  PRIMARY KEY(project_id,relation_id),
  FOREIGN KEY(project_id,run_id) REFERENCES runs(project_id,run_id),
  FOREIGN KEY(project_id,left_claim_id) REFERENCES claims(project_id,claim_id),
  FOREIGN KEY(project_id,right_claim_id) REFERENCES claims(project_id,claim_id),
  CHECK(left_claim_id<>right_claim_id)
);
CREATE TABLE critiques (
  project_id uuid NOT NULL, critique_id uuid NOT NULL, claim_id uuid NOT NULL, run_id uuid NOT NULL,
  issue_type text NOT NULL, severity text NOT NULL CHECK(severity IN ('low','medium','high','unknown')),
  origin text NOT NULL CHECK(origin IN ('author_reported','reviewer_concern')),
  rationale text NOT NULL, uncertainty text NOT NULL,
  PRIMARY KEY(project_id,critique_id),
  FOREIGN KEY(project_id,claim_id) REFERENCES claims(project_id,claim_id),
  FOREIGN KEY(project_id,run_id) REFERENCES runs(project_id,run_id)
);
CREATE TABLE debate_rounds (
  project_id uuid NOT NULL, relation_id uuid NOT NULL, round_no integer NOT NULL CHECK(round_no>=0),
  agent_id text NOT NULL, assessment jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY(project_id,relation_id,round_no,agent_id),
  FOREIGN KEY(project_id,relation_id) REFERENCES claim_relations(project_id,relation_id)
);
CREATE TABLE decisions (
  project_id uuid NOT NULL, decision_id uuid NOT NULL, run_id uuid NOT NULL,
  relation_id uuid, outcome text NOT NULL CHECK(outcome IN ('resolved','unresolved','needs_human_review','pause','continue','awaiting_closure')),
  rationale text NOT NULL, dissent jsonb NOT NULL DEFAULT '[]', created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY(project_id,decision_id),
  FOREIGN KEY(project_id,run_id) REFERENCES runs(project_id,run_id),
  FOREIGN KEY(project_id,relation_id) REFERENCES claim_relations(project_id,relation_id)
);
-- Money stored as integer micro-US dollars, not floating point (1 USD = 1,000,000).
CREATE TABLE budget_accounts (
  project_id uuid PRIMARY KEY REFERENCES projects(project_id),
  reserved_microusd bigint NOT NULL DEFAULT 0 CHECK(reserved_microusd>=0),
  confirmed_spend_microusd bigint NOT NULL DEFAULT 0 CHECK(confirmed_spend_microusd>=0),
  reconciliation_required boolean NOT NULL DEFAULT false
);
CREATE TABLE usage_events (
  project_id uuid NOT NULL, run_id uuid NOT NULL, task_id uuid NOT NULL, usage_id uuid NOT NULL,
  provider_call_key text NOT NULL, provider text NOT NULL, model_id text,
  reservation_microusd bigint NOT NULL CHECK(reservation_microusd>=0),
  actual_microusd bigint CHECK(actual_microusd>=0),
  input_tokens bigint CHECK(input_tokens>=0), output_tokens bigint CHECK(output_tokens>=0),
  latency_ms bigint CHECK(latency_ms>=0),
  state text NOT NULL CHECK(state IN ('reserved','settled','released','uncertain')),
  PRIMARY KEY(project_id,usage_id),
  UNIQUE(project_id,provider_call_key),
  FOREIGN KEY(project_id,run_id,task_id) REFERENCES tasks(project_id,run_id,task_id),
  CHECK(state<>'settled' OR actual_microusd IS NOT NULL)
);
-- Reserve and reconcile under a locked budget_accounts row; never infer unknown cost = 0.
CREATE TABLE checkpoints (
  project_id uuid NOT NULL, version integer NOT NULL CHECK(version>0), run_id uuid NOT NULL,
  state jsonb NOT NULL, next_action jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY(project_id,version),
  FOREIGN KEY(project_id,run_id) REFERENCES runs(project_id,run_id)
);
CREATE TABLE reports (
  project_id uuid NOT NULL, report_id uuid NOT NULL, run_id uuid NOT NULL,
  status text NOT NULL CHECK(status IN ('draft','validated','partial','awaiting_approval','approved')),
  content jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY(project_id,report_id), FOREIGN KEY(project_id,run_id) REFERENCES runs(project_id,run_id)
);
CREATE TABLE report_citations (
  project_id uuid NOT NULL, report_id uuid NOT NULL, claim_id uuid NOT NULL, evidence_id uuid NOT NULL,
  verification_id uuid NOT NULL,
  PRIMARY KEY(project_id,report_id,claim_id,evidence_id),
  FOREIGN KEY(project_id,report_id) REFERENCES reports(project_id,report_id),
  FOREIGN KEY(project_id,verification_id,evidence_id) REFERENCES verification_evidence(project_id,verification_id,evidence_id),
  FOREIGN KEY(project_id,claim_id,verification_id) REFERENCES verifications(project_id,claim_id,verification_id),
  FOREIGN KEY(project_id,claim_id,evidence_id) REFERENCES claim_evidence(project_id,claim_id,evidence_id)
);
-- The controller checks current PASS, supported wording, and freshness before report validation.
CREATE TABLE evaluation_results (
  project_id uuid NOT NULL, evaluation_id uuid NOT NULL, run_id uuid NOT NULL,
  mode text NOT NULL CHECK(mode IN ('fixture','live','matched_benchmark')),
  dataset_version text, metrics jsonb NOT NULL, limitations text[] NOT NULL DEFAULT '{}',
  PRIMARY KEY(project_id,evaluation_id), FOREIGN KEY(project_id,run_id) REFERENCES runs(project_id,run_id)
);
CREATE TABLE optimization_proposals (
  project_id uuid NOT NULL, proposal_id uuid NOT NULL, evaluation_id uuid NOT NULL,
  hypothesis text NOT NULL, experiment jsonb NOT NULL, rollback_plan text NOT NULL,
  status text NOT NULL CHECK(status IN ('draft','awaiting_approval','approved','rejected','tested')),
  approved_by text, approved_at timestamptz,
  PRIMARY KEY(project_id,proposal_id),
  FOREIGN KEY(project_id,evaluation_id) REFERENCES evaluation_results(project_id,evaluation_id),
  CHECK((approved_by IS NULL)=(approved_at IS NULL)),
  CHECK(status NOT IN ('approved','tested') OR approved_at IS NOT NULL)
);
CREATE INDEX claims_by_paper ON claims(project_id,paper_id);
CREATE INDEX verification_by_claim ON verifications(project_id,claim_id,checked_at DESC);
CREATE INDEX evidence_by_paper ON evidence(project_id,paper_id);
CREATE INDEX task_queue ON tasks(project_id,run_id,status);
CREATE INDEX sources_by_run ON source_attempts(project_id,run_id,attempted_at);
CREATE INDEX reports_by_run ON reports(project_id,run_id);
COMMIT;
