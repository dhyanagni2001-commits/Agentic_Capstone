CREATE TABLE IF NOT EXISTS companies (company_id text PRIMARY KEY, name text NOT NULL,
  board text NOT NULL CHECK (board IN ('greenhouse','lever')), board_slug text NOT NULL,
  enabled boolean NOT NULL DEFAULT true);
CREATE TABLE IF NOT EXISTS job_openings (
  opening_id bigserial PRIMARY KEY, company_id text NOT NULL REFERENCES companies,
  external_id text NOT NULL, title text NOT NULL, location text, url text NOT NULL,
  posted_at timestamptz, first_seen_at timestamptz NOT NULL DEFAULT now(),
  content_hash text NOT NULL, jd_text text NOT NULL,
  filter_status text NOT NULL CHECK (filter_status IN ('passed','rejected_rules','rejected_llm','suppressed')),
  filter_reason text, level text, UNIQUE (company_id, external_id));
CREATE TABLE IF NOT EXISTS fit_scores (opening_id bigint PRIMARY KEY REFERENCES job_openings,
  score int NOT NULL, flags text[] NOT NULL DEFAULT '{}', model text NOT NULL,
  prompt_version text NOT NULL, computed_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS fit_evidence (id bigserial PRIMARY KEY, opening_id bigint NOT NULL REFERENCES job_openings,
  requirement text NOT NULL, kind text NOT NULL, category text NOT NULL,
  label text NOT NULL CHECK (label IN ('met','partial','unmet')), entail_prob real NOT NULL,
  fact_ids text[] NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS opening_feedback (opening_id bigint NOT NULL REFERENCES job_openings,
  action text NOT NULL CHECK (action IN ('applied_manual','not_interested','opened','prepare_dry_run')),
  at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS digests (digest_date date PRIMARY KEY, sent_at timestamptz,
  late boolean NOT NULL DEFAULT false, scanned int, passed_filter int, listed int,
  applied_today int, applied_week int, applied_total int, message_ids bigint[]);
CREATE TABLE IF NOT EXISTS telegram_callbacks (short_id text PRIMARY KEY, kind text NOT NULL,
  ref_id text NOT NULL, action text NOT NULL, expires_at timestamptz NOT NULL, used_at timestamptz);
