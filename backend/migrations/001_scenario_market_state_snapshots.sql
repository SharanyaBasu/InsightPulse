-- Apply explicitly with scripts/migrate_scenario_state.py; never at app startup.
-- RLS is default deny: no browser policies or grants. The existing backend
-- BYPASSRLS role can insert/select. A non-bypass deployment role needs a
-- separately reviewed server-only policy/grant.
CREATE TABLE public.scenario_market_state_snapshots (
    snapshot_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    model_version text NOT NULL,
    snapshot_schema_version text NOT NULL,
    feature_schema_id text NOT NULL,
    sample_date date NOT NULL,
    state_cutoff_date date NOT NULL,
    information_cutoff_at timestamptz NOT NULL,
    refreshed_at timestamptz NOT NULL,
    snapshot jsonb NOT NULL,
    CONSTRAINT scenario_state_dates CHECK (sample_date = state_cutoff_date),
    CONSTRAINT scenario_state_times CHECK (information_cutoff_at <= refreshed_at),
    CONSTRAINT scenario_state_identity CHECK (length(model_version) > 0 AND length(snapshot_schema_version) > 0 AND length(feature_schema_id) > 0),
    CONSTRAINT scenario_state_json CHECK (COALESCE(
        jsonb_typeof(snapshot) = 'object'
        AND jsonb_typeof(snapshot -> 'state_features') = 'object'
        AND jsonb_typeof(snapshot -> 'sources') = 'object'
        AND jsonb_typeof(snapshot -> 'warnings') = 'array'
        AND snapshot ->> 'validation_status' = 'VALID', false
    )),
    CONSTRAINT scenario_state_metadata CHECK (COALESCE(
        snapshot ->> 'model_version' = model_version
        AND snapshot ->> 'snapshot_schema_version' = snapshot_schema_version
        AND snapshot ->> 'feature_schema_id' = feature_schema_id
        AND snapshot ->> 'sample_date' = CAST(sample_date AS text)
        AND snapshot ->> 'state_cutoff_date' = CAST(state_cutoff_date AS text)
        AND CAST(snapshot ->> 'information_cutoff_at' AS timestamptz) = information_cutoff_at
        AND CAST(snapshot ->> 'refreshed_at' AS timestamptz) = refreshed_at, false
    ))
);
CREATE INDEX scenario_state_latest ON public.scenario_market_state_snapshots
    (model_version, snapshot_schema_version, feature_schema_id,
     information_cutoff_at DESC, refreshed_at DESC, snapshot_id DESC);
ALTER TABLE public.scenario_market_state_snapshots ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.scenario_market_state_snapshots FROM PUBLIC;
-- Supabase default grants can grant browser roles privileges on new tables.
DO $roles$
DECLARE role_name text;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON public.scenario_market_state_snapshots FROM %I', role_name);
            EXECUTE format('REVOKE ALL ON SEQUENCE public.scenario_market_state_snapshots_snapshot_id_seq FROM %I', role_name);
        END IF;
    END LOOP;
END;
$roles$;
REVOKE ALL ON SEQUENCE public.scenario_market_state_snapshots_snapshot_id_seq FROM PUBLIC;
CREATE FUNCTION public.reject_scenario_state_mutation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $body$
BEGIN
    RAISE EXCEPTION 'Scenario market-state snapshots are append-only' USING ERRCODE = '55000';
END;
$body$;
REVOKE ALL ON FUNCTION public.reject_scenario_state_mutation() FROM PUBLIC;
CREATE TRIGGER scenario_state_append_only
    BEFORE UPDATE OR DELETE OR TRUNCATE ON public.scenario_market_state_snapshots
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_scenario_state_mutation();
-- BYPASSRLS does not bypass triggers. Administrative owners can deliberately
-- disable/drop protections; this is not a defense against database administrators.
