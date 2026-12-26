-- Lets maintenance commands, run with the owner's login, visit each company in turn.
-- The running service cannot call it.
GRANT SELECT ON company TO rag_auth;
GRANT CREATE ON SCHEMA public TO rag_auth;
SET LOCAL ROLE rag_auth;

CREATE FUNCTION all_companies() RETURNS TABLE (id uuid, data_class text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$ SELECT c.id, c.data_class FROM public.company c ORDER BY c.id $$;

REVOKE ALL ON FUNCTION all_companies() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION all_companies() TO rag_owner;
RESET ROLE;
REVOKE CREATE ON SCHEMA public FROM rag_auth;
