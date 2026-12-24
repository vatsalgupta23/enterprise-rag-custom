-- Documents, their searchable passages, conversations and traces.

CREATE TABLE document (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id uuid NOT NULL,
  folder_id uuid NOT NULL,
  uploaded_by uuid,
  title text NOT NULL,
  kind text NOT NULL CHECK (kind IN ('pdf', 'docx', 'xlsx', 'txt', 'jpg', 'png')),
  storage_key text NOT NULL,
  sha256 text NOT NULL,
  size_bytes bigint NOT NULL,
  status text NOT NULL DEFAULT 'queued'
    CHECK (status IN ('queued', 'processing', 'ready', 'failed')),
  status_reason text,
  waiting_until timestamptz,
  attempts int NOT NULL DEFAULT 0,
  doc_type text,
  -- {"party": {"value": "...", "confidence": "high"}, ...}
  fields jsonb NOT NULL DEFAULT '{}',
  -- Batch and document numbers in one spelling, for exact matches.
  codes text[] NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT now(),
  ready_at timestamptz,
  UNIQUE (company_id, id),
  UNIQUE (company_id, folder_id, id),
  UNIQUE (company_id, folder_id, sha256),
  FOREIGN KEY (company_id, folder_id) REFERENCES folder (company_id, id) ON DELETE CASCADE,
  FOREIGN KEY (company_id, uploaded_by) REFERENCES app_user (company_id, id)
    ON DELETE SET NULL (uploaded_by)
);

CREATE TABLE page (
  company_id uuid NOT NULL,
  document_id uuid NOT NULL,
  number int NOT NULL CHECK (number >= 1),
  text text NOT NULL,
  method text NOT NULL CHECK (method IN ('direct', 'ai')),
  image_key text,
  PRIMARY KEY (document_id, number),
  FOREIGN KEY (company_id, document_id) REFERENCES document (company_id, id) ON DELETE CASCADE
);
CREATE INDEX ON page (company_id);

CREATE TABLE chunk (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id uuid NOT NULL,
  folder_id uuid NOT NULL,
  document_id uuid NOT NULL,
  position int NOT NULL,
  page_from int NOT NULL,
  page_to int NOT NULL CHECK (page_to >= page_from),
  text text NOT NULL,
  UNIQUE (company_id, id),
  UNIQUE (document_id, position),
  FOREIGN KEY (company_id, folder_id, document_id)
    REFERENCES document (company_id, folder_id, id) ON DELETE CASCADE ON UPDATE CASCADE
);
CREATE INDEX ON chunk (company_id, folder_id);
CREATE INDEX chunk_text_bm25 ON chunk USING bm25 (text) WITH (text_config = 'english');

-- No fixed size on the vector, so two models can sit side by side during a switch.
CREATE TABLE chunk_embedding (
  company_id uuid NOT NULL,
  chunk_id uuid NOT NULL,
  model text NOT NULL,
  embedding vector NOT NULL,
  PRIMARY KEY (chunk_id, model),
  FOREIGN KEY (company_id, chunk_id) REFERENCES chunk (company_id, id) ON DELETE CASCADE
);
CREATE INDEX ON chunk_embedding (company_id, model);

CREATE TABLE conversation (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id uuid NOT NULL,
  user_id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (company_id, id),
  FOREIGN KEY (company_id, user_id) REFERENCES app_user (company_id, id) ON DELETE CASCADE
);
CREATE INDEX ON conversation (company_id, user_id, created_at DESC);

CREATE TABLE message (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id uuid NOT NULL,
  conversation_id uuid NOT NULL,
  question text NOT NULL,
  answer text NOT NULL,
  found boolean NOT NULL,
  notices jsonb NOT NULL DEFAULT '[]',
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (company_id, id),
  FOREIGN KEY (company_id, conversation_id) REFERENCES conversation (company_id, id)
    ON DELETE CASCADE
);
CREATE INDEX ON message (company_id, conversation_id, created_at);

-- A deleted document leaves its title here, so an old answer can say what it cited.
CREATE TABLE message_citation (
  company_id uuid NOT NULL,
  message_id uuid NOT NULL,
  number int NOT NULL,
  document_id uuid,
  document_title text NOT NULL,
  page_from int NOT NULL,
  page_to int NOT NULL,
  PRIMARY KEY (message_id, number),
  FOREIGN KEY (company_id, message_id) REFERENCES message (company_id, id) ON DELETE CASCADE,
  FOREIGN KEY (company_id, document_id) REFERENCES document (company_id, id)
    ON DELETE SET NULL (document_id)
);
CREATE INDEX ON message_citation (company_id, document_id);

CREATE TABLE trace (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id uuid NOT NULL,
  message_id uuid NOT NULL,
  user_id uuid,
  steps jsonb NOT NULL,
  model text,
  input_tokens int NOT NULL DEFAULT 0,
  output_tokens int NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (company_id, id),
  FOREIGN KEY (company_id, message_id) REFERENCES message (company_id, id) ON DELETE CASCADE,
  FOREIGN KEY (company_id, user_id) REFERENCES app_user (company_id, id)
    ON DELETE SET NULL (user_id)
);
CREATE INDEX ON trace (company_id, created_at DESC);
CREATE INDEX ON trace (company_id, message_id);

CREATE TABLE trace_passage (
  company_id uuid NOT NULL,
  trace_id uuid NOT NULL,
  number int NOT NULL,
  document_id uuid NOT NULL,
  page_from int NOT NULL,
  page_to int NOT NULL,
  score double precision NOT NULL,
  text text NOT NULL,
  PRIMARY KEY (trace_id, number),
  FOREIGN KEY (company_id, trace_id) REFERENCES trace (company_id, id) ON DELETE CASCADE,
  FOREIGN KEY (company_id, document_id) REFERENCES document (company_id, id) ON DELETE CASCADE
);
CREATE INDEX ON trace_passage (company_id, document_id);

-- Company separation, on every table above and in 001.
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['app_user', 'session', 'folder', 'folder_access', 'document', 'page',
    'chunk', 'chunk_embedding', 'conversation', 'message', 'message_citation', 'trace',
    'trace_passage', 'audit_event']
  LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY, FORCE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY own_company ON %I USING (company_id = current_company())
                    WITH CHECK (company_id = current_company())', t);
    EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO rag_app', t);
  END LOOP;
END $$;
ALTER TABLE company ENABLE ROW LEVEL SECURITY, FORCE ROW LEVEL SECURITY;
CREATE POLICY own_company ON company USING (id = current_company())
  WITH CHECK (id = current_company());
GRANT SELECT ON company TO rag_app;

-- The service can add to the audit trail and read it, never rewrite it.
REVOKE UPDATE, DELETE ON audit_event FROM rag_app;
