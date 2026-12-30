-- Optional pgvector migration. Apply only after extension is installed and provider selected.
BEGIN;
CREATE EXTENSION IF NOT EXISTS vector;
SET LOCAL search_path TO researchmind, public;
CREATE TABLE evidence_embeddings (
  project_id uuid NOT NULL, evidence_id uuid NOT NULL, embedding_model text NOT NULL,
  embedding_version text NOT NULL, dimension integer NOT NULL CHECK(dimension>0),
  embedding vector NOT NULL,
  PRIMARY KEY(project_id,evidence_id,embedding_model,embedding_version),
  FOREIGN KEY(project_id,evidence_id) REFERENCES evidence(project_id,evidence_id),
  CHECK(vector_dims(embedding)=dimension)
);
-- Use exact search initially; choose a model-specific dimension and an index after benchmarking.
COMMIT;
