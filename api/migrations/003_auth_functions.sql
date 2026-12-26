-- Login has to find a user before it knows the company. These two functions are the only way
-- to read across companies, and each returns at most one row for a value the caller must know.
GRANT SELECT ON app_user, session TO rag_auth;
GRANT CREATE ON SCHEMA public TO rag_auth;
SET LOCAL ROLE rag_auth;

CREATE FUNCTION auth_find_user(wanted_email text)
RETURNS TABLE (user_id uuid, company_id uuid, password_hash text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
  SELECT u.id, u.company_id, u.password_hash FROM public.app_user u
  WHERE u.email = lower(wanted_email)
$$;

CREATE FUNCTION auth_find_session(wanted_hash bytea)
RETURNS TABLE (user_id uuid, company_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
  SELECT s.user_id, s.company_id FROM public.session s
  WHERE s.token_hash = wanted_hash AND s.expires_at > now()
$$;

REVOKE ALL ON FUNCTION auth_find_user(text), auth_find_session(bytea) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auth_find_user(text), auth_find_session(bytea) TO rag_app;
RESET ROLE;
REVOKE CREATE ON SCHEMA public FROM rag_auth;
