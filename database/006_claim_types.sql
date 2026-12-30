-- 006: separate what a claim IS from where it came from. claim_kind (author_report / analyst_interpretation / derived) says who stated it;
-- claim_type says whether it is a result of THIS study, background the authors cite, or a description of their method.
-- Additive and non-destructive: rows analysed before this migration keep their data and read 'unclassified' (the type was never recorded, and
-- guessing it afterwards would be inventing a label). Only a new analysis can set another value.
BEGIN;
SET LOCAL search_path TO researchmind, public;

ALTER TABLE claims ADD COLUMN claim_type text NOT NULL DEFAULT 'unclassified'
  CHECK (claim_type IN ('empirical_finding', 'background', 'method_contribution', 'unclassified'));

COMMIT;
