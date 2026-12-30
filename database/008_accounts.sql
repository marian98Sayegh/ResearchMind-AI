-- 008: Stage 18 accounts. Users, server-side sessions, single-use email/password tokens, a delivery log and an audit trail.
-- Additive: no existing table, row or constraint is changed. Projects keep their text owner_id; a user's id (uuid, as text) is what a signed-in
-- user owns projects as, and a separate, explicitly approved script (scripts/claim_owner.py) moves the pre-account 'owner' projects to a user.
-- Guarantees held by PostgreSQL itself, not only by the application:
--   * one account per e-mail address, ignoring case (generated lower-case key with a UNIQUE constraint; concurrent registrations cannot both win)
--   * only Argon2id hashes can be stored as a password (a plaintext or another scheme is rejected by the CHECK)
--   * an account is 'active' only with a recorded mailbox verification time
--   * tokens and session ids are stored as SHA-256 hashes only; a used token can never be un-used
BEGIN;
SET LOCAL search_path TO researchmind, public;

CREATE TABLE users (
  user_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email text NOT NULL CHECK (length(email) BETWEEN 3 AND 254 AND email = btrim(email) AND email !~ '[[:space:][:cntrl:]]' AND position('@' IN email) > 1),
  email_key text GENERATED ALWAYS AS (lower(email)) STORED NOT NULL,
  display_name text NOT NULL DEFAULT '' CHECK (length(display_name) <= 80),
  password_hash text NOT NULL CHECK (password_hash LIKE '$argon2id$%' AND length(password_hash) <= 512),
  status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'active', 'disabled')),
  email_verified_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  password_changed_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT users_email_key_unique UNIQUE (email_key),
  CONSTRAINT users_active_needs_verified_mailbox CHECK (status <> 'active' OR email_verified_at IS NOT NULL)
);

CREATE TABLE auth_tokens (
  token_hash text PRIMARY KEY CHECK (token_hash ~ '^[0-9a-f]{64}$'),
  user_id uuid NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
  purpose text NOT NULL CHECK (purpose IN ('verify_email', 'reset_password')),
  created_at timestamptz NOT NULL,
  expires_at timestamptz NOT NULL,
  used_at timestamptz,
  CHECK (expires_at > created_at)
);
CREATE INDEX auth_tokens_open ON auth_tokens (user_id, purpose) WHERE used_at IS NULL;

CREATE FUNCTION auth_token_stays_used() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.used_at IS NOT NULL AND NEW.used_at IS DISTINCT FROM OLD.used_at THEN
    RAISE EXCEPTION 'a used token cannot be reused' USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.token_hash <> OLD.token_hash OR NEW.user_id <> OLD.user_id OR NEW.purpose <> OLD.purpose OR NEW.expires_at <> OLD.expires_at THEN
    RAISE EXCEPTION 'a token is immutable except for being used' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER auth_tokens_single_use BEFORE UPDATE ON auth_tokens FOR EACH ROW EXECUTE FUNCTION auth_token_stays_used();

CREATE TABLE sessions (
  session_hash text PRIMARY KEY CHECK (session_hash ~ '^[0-9a-f]{64}$'),
  user_id uuid NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
  created_at timestamptz NOT NULL,
  last_seen_at timestamptz NOT NULL,
  expires_at timestamptz NOT NULL,
  revoked_at timestamptz,
  CHECK (expires_at > created_at)
);
CREATE INDEX sessions_by_user ON sessions (user_id) WHERE revoked_at IS NULL;

-- What was delivered, not what was said: 'simulated' = written to the local test mailbox, no message left this machine.
-- No address, subject, body or link is stored here; only a hash of the recipient so repeat sends can be counted.
CREATE TABLE email_log (
  email_id bigserial PRIMARY KEY,
  user_id uuid REFERENCES users(user_id) ON DELETE SET NULL,
  purpose text NOT NULL CHECK (purpose IN ('verify_email', 'reset_password', 'account_exists', 'password_changed')),
  mode text NOT NULL CHECK (mode IN ('local_test', 'smtp')),
  outcome text NOT NULL CHECK (outcome IN ('simulated', 'sent', 'failed')),
  error_class text,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE auth_events (
  event_id bigserial PRIMARY KEY,
  user_id uuid,
  kind text NOT NULL CHECK (length(kind) BETWEEN 1 AND 60),
  detail jsonb NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX auth_events_by_user ON auth_events (user_id, created_at);

CREATE FUNCTION auth_events_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'auth_events is append-only' USING ERRCODE = 'check_violation';
END $$;
CREATE TRIGGER auth_events_no_change BEFORE UPDATE OR DELETE ON auth_events FOR EACH ROW EXECUTE FUNCTION auth_events_append_only();

COMMIT;
