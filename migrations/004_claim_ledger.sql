CREATE TABLE IF NOT EXISTS claim_ledger(id bigserial PRIMARY KEY, application_id uuid NOT NULL, field_id text NOT NULL, claim_text text NOT NULL, cited_ids text[] NOT NULL, label text NOT NULL, entail_prob real NOT NULL DEFAULT 0, created_at timestamptz DEFAULT now());

