-- When a document last moved forward, so that one whose job was lost can be found.
ALTER TABLE document ADD COLUMN progress_at timestamptz NOT NULL DEFAULT now();

-- Finds stopped documents in every company and marks them as asked for again. It gives out ids
-- only. A page takes a minute or two at most, so 15 minutes without one means the job is gone.
-- Waiting in line is slower, and asking twice is harmless.
GRANT SELECT (company_id, id, status, waiting_until, progress_at), UPDATE (progress_at)
  ON document TO rag_auth;
GRANT CREATE ON SCHEMA public TO rag_auth;
SET LOCAL ROLE rag_auth;

CREATE FUNCTION claim_stuck_documents() RETURNS TABLE (company_id uuid, document_id uuid)
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
  UPDATE public.document d SET progress_at = now()
  WHERE (d.status = 'processing' AND d.progress_at < now() - interval '15 minutes')
     OR (d.status = 'queued' AND d.progress_at < now() - interval '1 hour'
         AND coalesce(d.waiting_until, d.progress_at) < now() - interval '1 hour')
  RETURNING d.company_id, d.id
$$;

REVOKE ALL ON FUNCTION claim_stuck_documents() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION claim_stuck_documents() TO rag_app;
RESET ROLE;
REVOKE CREATE ON SCHEMA public FROM rag_auth;
