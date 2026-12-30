-- 007: Stage 14 model routing. Which provider and model each model-backed agent uses, per project, as owner-approved versions.
-- No row = the default: local Ollama for every agent, $0. A configuration that uses a paid provider cannot be 'approved' without the
-- plan version and budget the owner confirmed; the run then checks that both still match, so a later budget change needs a new approval.
-- Additive: no existing table or row is touched except that approval_events accepts the new 'routing_approval' kind.
BEGIN;
SET LOCAL search_path TO researchmind, public;

CREATE TABLE model_routing (
  project_id uuid NOT NULL REFERENCES projects(project_id),
  version integer NOT NULL CHECK (version >= 1),
  mode text NOT NULL CHECK (mode IN ('local', 'cloud', 'hybrid')),
  assignments jsonb NOT NULL,
  paid boolean NOT NULL,
  status text NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed', 'approved', 'rejected', 'superseded')),
  proposed_by text NOT NULL CHECK (length(btrim(proposed_by)) > 0),
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  decided_by text, decided_at timestamptz,
  approved_plan_version integer, approved_budget_microusd bigint,
  PRIMARY KEY (project_id, version),
  CHECK (NOT paid OR status NOT IN ('approved', 'superseded') OR (approved_plan_version IS NOT NULL AND approved_budget_microusd > 0 AND decided_by IS NOT NULL))
);

ALTER TABLE approval_events DROP CONSTRAINT approval_events_event_kind_check;
ALTER TABLE approval_events ADD CONSTRAINT approval_events_event_kind_check
  CHECK (event_kind IN ('plan_approval', 'closure_approval', 'scope_change', 'limit_extension', 'migration', 'routing_approval'));

COMMIT;
