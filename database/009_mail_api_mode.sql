-- Hosted demo: verification e-mail goes out over an HTTPS API (port 443) because free web hosts block outbound SMTP.
-- Only the allowed delivery modes change; no data is touched. The log still stores no address, subject, body or link.
BEGIN;
SET LOCAL search_path TO researchmind, public;
ALTER TABLE email_log DROP CONSTRAINT IF EXISTS email_log_mode_check;
ALTER TABLE email_log ADD CONSTRAINT email_log_mode_check CHECK (mode IN ('local_test', 'smtp', 'brevo_api'));
COMMIT;
