-- Explicit server-only migration. Do not run broad initialization on Supabase.
CREATE TABLE public.source_observations (
    metric varchar PRIMARY KEY,
    observed_on date NOT NULL
);
ALTER TABLE public.source_observations ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.source_observations FROM PUBLIC;
DO $roles$
DECLARE role_name text;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON public.source_observations FROM %I', role_name);
        END IF;
    END LOOP;
END;
$roles$;
-- No browser policies or global role changes. The verified backend owner /
-- BYPASSRLS role retains access. Other server roles need separately reviewed grants.
