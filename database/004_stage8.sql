-- 004: Stage 8. A relation remembers WHICH verification of each claim it was computed from, so it goes stale (and is
-- recomputed, never silently trusted) the moment either claim is re-verified, fails, or is retracted. Rows stay append-only.
BEGIN;
SET LOCAL search_path TO researchmind, public;

ALTER TABLE claim_relations
  ADD COLUMN left_verification_id uuid,
  ADD COLUMN right_verification_id uuid,
  ADD CONSTRAINT claim_relations_ver_both CHECK ((left_verification_id IS NULL) = (right_verification_id IS NULL)),
  ADD CONSTRAINT claim_relations_left_ver_fk FOREIGN KEY (project_id, left_claim_id, left_verification_id)
    REFERENCES verifications(project_id, claim_id, verification_id),
  ADD CONSTRAINT claim_relations_right_ver_fk FOREIGN KEY (project_id, right_claim_id, right_verification_id)
    REFERENCES verifications(project_id, claim_id, verification_id);
-- one row per pair/type PER pair of verifications: a recomputation after re-verification is a new row, an exact repeat is still refused
ALTER TABLE claim_relations
  DROP CONSTRAINT claim_relations_unique_per_run,
  ADD CONSTRAINT claim_relations_unique_per_run UNIQUE NULLS NOT DISTINCT
    (project_id, run_id, left_claim_id, right_claim_id, relation_type, left_verification_id, right_verification_id);
CREATE INDEX claim_relations_by_project ON claim_relations(project_id);

COMMIT;
