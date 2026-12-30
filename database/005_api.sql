-- 005: Stage 9 API. Idempotency records for mutating requests: the stored response is written in the SAME transaction as the
-- change itself, so a retry (same user + key + body) replays the original answer and never repeats the work.
BEGIN;
SET LOCAL search_path TO researchmind, public;

CREATE TABLE api_idempotency (
  user_id text NOT NULL CHECK (length(user_id) BETWEEN 1 AND 128),
  idem_key text NOT NULL CHECK (idem_key ~ '^[A-Za-z0-9._:-]{8,128}$'),
  request_hash text NOT NULL CHECK (request_hash ~ '^[0-9a-f]{64}$'),
  response jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, idem_key)
);

COMMIT;
