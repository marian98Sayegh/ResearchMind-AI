-- ResearchMind V2.1 migration 003: hardening. Requires 001 and 002 (pgvector) applied first.
-- Fresh/disposable database only: several ADD COLUMN ... NOT NULL statements assume empty tables.
BEGIN;
SET LOCAL search_path TO researchmind, public;

-- ===== Plan: fields the SOP requires; approved plans are immutable; approval audit trail ================
ALTER TABLE plan_versions
  ADD COLUMN date_from date,
  ADD COLUMN date_to date,
  ADD COLUMN max_task_retries integer NOT NULL DEFAULT 2 CHECK (max_task_retries >= 0),
  ADD COLUMN max_concurrency integer NOT NULL DEFAULT 2 CHECK (max_concurrency > 0),
  ADD COLUMN model_policy text NOT NULL DEFAULT 'default',
  ADD CONSTRAINT plan_dates_ordered CHECK (date_from IS NULL OR date_to IS NULL OR date_from <= date_to);

CREATE FUNCTION guard_approved_plan() RETURNS trigger LANGUAGE plpgsql SET search_path = researchmind, public AS $$
BEGIN
  IF OLD.approved_at IS NOT NULL THEN
    RAISE EXCEPTION 'approved plan %/% is immutable; create a new version', OLD.project_id, OLD.version
      USING ERRCODE = 'restrict_violation';
  END IF;
  IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER plan_versions_guard BEFORE UPDATE OR DELETE ON plan_versions
  FOR EACH ROW EXECUTE FUNCTION guard_approved_plan();

CREATE TABLE approval_events (
  project_id uuid NOT NULL REFERENCES projects(project_id), event_id uuid NOT NULL,
  event_kind text NOT NULL CHECK (event_kind IN ('plan_approval','closure_approval','scope_change','limit_extension','migration')),
  plan_version integer, actor text NOT NULL CHECK (length(btrim(actor)) > 0), approved boolean NOT NULL,
  note text, created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (project_id, event_id),
  FOREIGN KEY (project_id, plan_version) REFERENCES plan_versions(project_id, version)
);

-- ===== Projects and runs cannot bypass approval ==========================================================
ALTER TABLE projects ADD CONSTRAINT projects_active_needs_plan CHECK
  (status NOT IN ('ACTIVE','AWAITING_CLOSURE','PAUSED_BUDGET','PAUSED_REVIEW','PAUSED_ERROR','COMPLETED')
   OR active_plan_version IS NOT NULL);

CREATE FUNCTION enforce_project_plan() RETURNS trigger LANGUAGE plpgsql SET search_path = researchmind, public AS $$
BEGIN
  IF NEW.status IN ('ACTIVE','AWAITING_CLOSURE','PAUSED_BUDGET','PAUSED_REVIEW','PAUSED_ERROR','COMPLETED')
     AND NOT EXISTS (SELECT 1 FROM plan_versions pv WHERE pv.project_id = NEW.project_id
                     AND pv.version = NEW.active_plan_version AND pv.approved_at IS NOT NULL) THEN
    RAISE EXCEPTION 'project status % requires an approved active plan', NEW.status USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER projects_require_approved_plan BEFORE INSERT OR UPDATE ON projects
  FOR EACH ROW EXECUTE FUNCTION enforce_project_plan();

CREATE FUNCTION enforce_run_plan() RETURNS trigger LANGUAGE plpgsql SET search_path = researchmind, public AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM projects p JOIN plan_versions pv
                   ON pv.project_id = p.project_id AND pv.version = NEW.plan_version
                 WHERE p.project_id = NEW.project_id AND p.status = 'ACTIVE'
                   AND p.active_plan_version = NEW.plan_version AND pv.approved_at IS NOT NULL) THEN
    RAISE EXCEPTION 'run requires an ACTIVE project and its approved active plan version' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER runs_require_approved_plan BEFORE INSERT ON runs FOR EACH ROW EXECUTE FUNCTION enforce_run_plan();

-- ===== Run leases: a crashed run can be taken over; a stale worker cannot commit ========================
ALTER TABLE runs ADD COLUMN lease_owner text, ADD COLUMN lease_epoch bigint NOT NULL DEFAULT 0;

CREATE FUNCTION acquire_run_lease(p_project uuid, p_run uuid, p_owner text, p_ttl interval) RETURNS bigint
LANGUAGE plpgsql SET search_path = researchmind, public AS $$
DECLARE r runs%ROWTYPE;
BEGIN
  SELECT * INTO r FROM runs WHERE project_id = p_project AND run_id = p_run FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'run not found' USING ERRCODE = 'no_data_found'; END IF;
  IF r.status NOT IN ('queued','running') THEN
    RAISE EXCEPTION 'run is % and cannot be leased', r.status USING ERRCODE = 'object_not_in_prerequisite_state';
  END IF;
  IF r.status = 'running' AND r.lease_until > clock_timestamp() THEN
    RAISE EXCEPTION 'lease held by % until %', r.lease_owner, r.lease_until USING ERRCODE = 'object_not_in_prerequisite_state';
  END IF;
  UPDATE runs SET status = 'running', lease_owner = p_owner, lease_epoch = r.lease_epoch + 1,
                  lease_until = clock_timestamp() + p_ttl
   WHERE project_id = p_project AND run_id = p_run;
  RETURN r.lease_epoch + 1;
END $$;

CREATE FUNCTION assert_run_lease(p_project uuid, p_run uuid, p_owner text, p_epoch bigint) RETURNS void
LANGUAGE plpgsql SET search_path = researchmind, public AS $$
BEGIN
  PERFORM 1 FROM runs WHERE project_id = p_project AND run_id = p_run AND status = 'running'
     AND lease_owner = p_owner AND lease_epoch = p_epoch AND lease_until > clock_timestamp() FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'stale or expired lease' USING ERRCODE = 'object_not_in_prerequisite_state'; END IF;
END $$;

CREATE FUNCTION renew_run_lease(p_project uuid, p_run uuid, p_owner text, p_epoch bigint, p_ttl interval) RETURNS void
LANGUAGE plpgsql SET search_path = researchmind, public AS $$
BEGIN
  PERFORM assert_run_lease(p_project, p_run, p_owner, p_epoch);
  UPDATE runs SET lease_until = clock_timestamp() + p_ttl WHERE project_id = p_project AND run_id = p_run;
END $$;

CREATE FUNCTION release_run(p_project uuid, p_run uuid, p_owner text, p_epoch bigint, p_final text) RETURNS void
LANGUAGE plpgsql SET search_path = researchmind, public AS $$
BEGIN
  IF p_final NOT IN ('partial','blocked','failed','committed') THEN
    RAISE EXCEPTION 'invalid final run status %', p_final USING ERRCODE = 'check_violation';
  END IF;
  PERFORM assert_run_lease(p_project, p_run, p_owner, p_epoch);
  UPDATE runs SET status = p_final, completed_at = clock_timestamp(), lease_until = NULL
   WHERE project_id = p_project AND run_id = p_run;
END $$;

ALTER TABLE checkpoints ADD COLUMN lease_epoch bigint NOT NULL;
CREATE FUNCTION enforce_checkpoint_lease() RETURNS trigger LANGUAGE plpgsql SET search_path = researchmind, public AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM runs r WHERE r.project_id = NEW.project_id AND r.run_id = NEW.run_id
                 AND r.status = 'running' AND r.lease_epoch = NEW.lease_epoch AND r.lease_until > clock_timestamp()) THEN
    RAISE EXCEPTION 'checkpoint refused: stale or expired lease' USING ERRCODE = 'object_not_in_prerequisite_state';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER checkpoints_require_lease BEFORE INSERT ON checkpoints FOR EACH ROW EXECUTE FUNCTION enforce_checkpoint_lease();

-- ===== Task dependency cycles ============================================================================
CREATE FUNCTION forbid_task_cycle() RETURNS trigger LANGUAGE plpgsql SET search_path = researchmind, public AS $$
BEGIN
  IF EXISTS (WITH RECURSIVE up(t) AS (
               SELECT NEW.prerequisite_id
               UNION
               SELECT d.prerequisite_id FROM task_dependencies d JOIN up ON d.task_id = up.t
                WHERE d.project_id = NEW.project_id AND d.run_id = NEW.run_id)
             SELECT 1 FROM up WHERE t = NEW.task_id) THEN
    RAISE EXCEPTION 'task dependency cycle' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER task_dependencies_acyclic BEFORE INSERT ON task_dependencies FOR EACH ROW EXECUTE FUNCTION forbid_task_cycle();

-- ===== Budget: hard ceiling inside the database ==========================================================
ALTER TABLE budget_accounts
  ADD COLUMN ceiling_microusd bigint NOT NULL DEFAULT 0 CHECK (ceiling_microusd >= 0),
  ADD CONSTRAINT budget_within_ceiling CHECK (reserved_microusd + confirmed_spend_microusd <= ceiling_microusd);

-- ===== Papers: quota timestamp, retraction, preprint/journal version link ================================
-- "Accepted" = accepted_at IS NOT NULL (set when a paper is accepted under the quota). Daily cap counts by
-- local_day(); the target counts papers with a current PASS claim (controller query).
ALTER TABLE papers
  ADD COLUMN relevance_reason text,
  ADD COLUMN accepted_at timestamptz,
  ADD COLUMN retraction_status text NOT NULL DEFAULT 'none'
    CHECK (retraction_status IN ('none','retracted','expression_of_concern','unknown')),
  ADD COLUMN version_of_paper_id uuid,
  ADD CONSTRAINT papers_version_fk FOREIGN KEY (project_id, version_of_paper_id) REFERENCES papers(project_id, paper_id),
  ADD CONSTRAINT papers_not_own_version CHECK (version_of_paper_id IS NULL OR version_of_paper_id <> paper_id),
  ADD CONSTRAINT papers_accepted_has_time CHECK (status NOT IN ('pending_evidence','analyzed','reviewed') OR accepted_at IS NOT NULL),
  ADD CONSTRAINT papers_unaccepted_has_no_time CHECK (status NOT IN ('candidate','queued') OR accepted_at IS NULL);
CREATE INDEX papers_accepted ON papers(project_id, accepted_at) WHERE accepted_at IS NOT NULL;

CREATE FUNCTION local_day(p_project uuid, ts timestamptz) RETURNS date LANGUAGE sql STABLE SET search_path = researchmind, public AS $$
  SELECT (ts AT TIME ZONE pv.timezone)::date FROM projects p
    JOIN plan_versions pv ON pv.project_id = p.project_id AND pv.version = p.active_plan_version
   WHERE p.project_id = p_project
$$;

-- ===== Evidence integrity ================================================================================
ALTER TABLE evidence ADD CONSTRAINT evidence_hash_matches_content
  CHECK (content_hash = encode(sha256(convert_to(content, 'UTF8')), 'hex'));

-- ===== Claims: verbatim quote, uncertainty, structured numbers, derivation ===============================
ALTER TABLE claims
  ADD COLUMN quote text NOT NULL DEFAULT '',
  ADD COLUMN uncertainty text NOT NULL DEFAULT '',
  ADD COLUMN quantities jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(quantities) = 'array'),
  ADD COLUMN derivation text,
  ADD CONSTRAINT claims_quote_nonempty CHECK (length(btrim(quote)) > 0),
  ADD CONSTRAINT claims_uncertainty_nonempty CHECK (length(btrim(uncertainty)) > 0),
  ADD CONSTRAINT claims_derived_needs_derivation CHECK (claim_kind <> 'derived' OR length(btrim(coalesce(derivation, ''))) > 0);
ALTER TABLE claims ALTER COLUMN quote DROP DEFAULT, ALTER COLUMN uncertainty DROP DEFAULT;

-- ===== Verifications: ordering, and citations only of the latest PASS =====================================
ALTER TABLE verifications
  ADD COLUMN seq bigint GENERATED ALWAYS AS IDENTITY,
  ADD CONSTRAINT verifications_verdict_key UNIQUE (project_id, claim_id, verification_id, verdict);
CREATE INDEX verification_latest ON verifications(project_id, claim_id, seq DESC);

ALTER TABLE report_citations
  ADD COLUMN verdict text NOT NULL DEFAULT 'PASS' CHECK (verdict = 'PASS'),
  ADD CONSTRAINT report_citations_pass_fk FOREIGN KEY (project_id, claim_id, verification_id, verdict)
    REFERENCES verifications(project_id, claim_id, verification_id, verdict);

CREATE FUNCTION validate_report_citation() RETURNS trigger LANGUAGE plpgsql SET search_path = researchmind, public AS $$
BEGIN
  IF NEW.verification_id IS DISTINCT FROM (SELECT v.verification_id FROM verifications v
        WHERE v.project_id = NEW.project_id AND v.claim_id = NEW.claim_id ORDER BY v.seq DESC LIMIT 1) THEN
    RAISE EXCEPTION 'citation must use the latest verification of the claim' USING ERRCODE = 'check_violation';
  END IF;
  IF EXISTS (SELECT 1 FROM claims c JOIN papers p ON p.project_id = c.project_id AND p.paper_id = c.paper_id
             WHERE c.project_id = NEW.project_id AND c.claim_id = NEW.claim_id AND p.retraction_status = 'retracted') THEN
    RAISE EXCEPTION 'cannot cite a claim from a retracted paper' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER report_citations_validate BEFORE INSERT ON report_citations FOR EACH ROW EXECUTE FUNCTION validate_report_citation();

-- ===== Critiques carry evidence; optimization carries acceptance criteria ================================
CREATE TABLE critique_evidence (
  project_id uuid NOT NULL, critique_id uuid NOT NULL, evidence_id uuid NOT NULL,
  PRIMARY KEY (project_id, critique_id, evidence_id),
  FOREIGN KEY (project_id, critique_id) REFERENCES critiques(project_id, critique_id),
  FOREIGN KEY (project_id, evidence_id) REFERENCES evidence(project_id, evidence_id)
);
ALTER TABLE optimization_proposals ADD COLUMN acceptance_criteria text[] NOT NULL DEFAULT '{}';

-- ===== Relations are symmetric: one canonical row per pair; debate also covers verification disputes =====
ALTER TABLE claim_relations
  ADD CONSTRAINT claim_relations_canonical_order CHECK (left_claim_id < right_claim_id),
  ADD CONSTRAINT claim_relations_unique_per_run UNIQUE (project_id, run_id, left_claim_id, right_claim_id, relation_type);

CREATE TABLE claim_debate_rounds (
  project_id uuid NOT NULL, run_id uuid NOT NULL, claim_id uuid NOT NULL,
  round_no integer NOT NULL CHECK (round_no >= 0), agent_id text NOT NULL, assessment jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (project_id, run_id, claim_id, round_no, agent_id),
  FOREIGN KEY (project_id, run_id) REFERENCES runs(project_id, run_id),
  FOREIGN KEY (project_id, claim_id) REFERENCES claims(project_id, claim_id)
);
ALTER TABLE decisions
  ADD COLUMN claim_id uuid,
  ADD CONSTRAINT decisions_claim_fk FOREIGN KEY (project_id, claim_id) REFERENCES claims(project_id, claim_id),
  ADD CONSTRAINT decisions_one_subject CHECK (relation_id IS NULL OR claim_id IS NULL);

-- Round 0 = independent initial assessments; rounds 1..max_debate_rounds = reassessments. The cap comes from the
-- plan version of the run that created the relation (or the run of the claim dispute).
CREATE FUNCTION enforce_debate_cap() RETURNS trigger LANGUAGE plpgsql SET search_path = researchmind, public AS $$
DECLARE cap integer; v_run uuid;
BEGIN
  IF TG_TABLE_NAME = 'debate_rounds' THEN
    SELECT cr.run_id INTO v_run FROM claim_relations cr WHERE cr.project_id = NEW.project_id AND cr.relation_id = NEW.relation_id;
  ELSE
    v_run := NEW.run_id;
  END IF;
  SELECT pv.max_debate_rounds INTO cap FROM runs r
    JOIN plan_versions pv ON pv.project_id = r.project_id AND pv.version = r.plan_version
   WHERE r.project_id = NEW.project_id AND r.run_id = v_run;
  IF NEW.round_no > cap THEN
    RAISE EXCEPTION 'debate round % exceeds approved cap %', NEW.round_no, cap USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER debate_rounds_cap BEFORE INSERT ON debate_rounds FOR EACH ROW EXECUTE FUNCTION enforce_debate_cap();
CREATE TRIGGER claim_debate_rounds_cap BEFORE INSERT ON claim_debate_rounds FOR EACH ROW EXECUTE FUNCTION enforce_debate_cap();

-- ===== Cost: result cache (key = hash of task + evidence hashes + model + instruction/schema version) ======
CREATE TABLE result_cache (
  project_id uuid NOT NULL REFERENCES projects(project_id),
  cache_key text NOT NULL CHECK (cache_key ~ '^[0-9a-f]{64}$'),
  task_type text NOT NULL, agent_id text NOT NULL, evidence_hash text NOT NULL, model_id text,
  instruction_version text NOT NULL, output_schema_version text NOT NULL, output jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz, hit_count bigint NOT NULL DEFAULT 0,
  PRIMARY KEY (project_id, cache_key)
);
CREATE INDEX result_cache_by_evidence ON result_cache(project_id, evidence_hash);

-- Claim embeddings (claims, not only evidence, are what Redundancy/Contradiction compare). Needs 002's extension.
CREATE TABLE claim_embeddings (
  project_id uuid NOT NULL, claim_id uuid NOT NULL, embedding_model text NOT NULL, embedding_version text NOT NULL,
  dimension integer NOT NULL CHECK (dimension > 0), embedding vector NOT NULL,
  PRIMARY KEY (project_id, claim_id, embedding_model, embedding_version),
  FOREIGN KEY (project_id, claim_id) REFERENCES claims(project_id, claim_id),
  CHECK (vector_dims(embedding) = dimension)
);

-- Paper-level analysis summaries (SOP: store summaries as well as atomic claims); history is kept, not overwritten.
CREATE TABLE paper_analyses (
  project_id uuid NOT NULL, analysis_id uuid NOT NULL, paper_id uuid NOT NULL, run_id uuid NOT NULL,
  depth text NOT NULL CHECK (depth IN ('L1','L2','L3')), summary text NOT NULL CHECK (length(btrim(summary)) > 0),
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (project_id, analysis_id),
  FOREIGN KEY (project_id, paper_id) REFERENCES papers(project_id, paper_id),
  FOREIGN KEY (project_id, run_id) REFERENCES runs(project_id, run_id)
);

-- ===== Append-only evidence trail ========================================================================
CREATE FUNCTION forbid_mutation() RETURNS trigger LANGUAGE plpgsql SET search_path = researchmind, public AS $$
BEGIN
  RAISE EXCEPTION '% is append-only: % not allowed', TG_TABLE_NAME, TG_OP USING ERRCODE = 'restrict_violation';
END $$;

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['evidence','claims','claim_evidence','verifications','verification_evidence','claim_relations',
      'debate_rounds','claim_debate_rounds','critiques','critique_evidence','decisions','source_attempts','paper_sources',
      'paper_identifiers','checkpoints','report_citations','approval_events','evaluation_results','paper_analyses'] LOOP
    EXECUTE format('CREATE TRIGGER %I BEFORE UPDATE OR DELETE ON researchmind.%I FOR EACH ROW EXECUTE FUNCTION researchmind.forbid_mutation()', t || '_append_only', t);
    EXECUTE format('CREATE TRIGGER %I BEFORE TRUNCATE ON researchmind.%I FOR EACH STATEMENT EXECUTE FUNCTION researchmind.forbid_mutation()', t || '_no_truncate', t);
  END LOOP;
END $$;
COMMIT;
