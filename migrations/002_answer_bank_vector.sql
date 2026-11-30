CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS answer_bank(id bigserial PRIMARY KEY, question_text text NOT NULL, embedding vector(384), answer_text text NOT NULL, cited_ids text[] NOT NULL, approved_at timestamptz DEFAULT now());
