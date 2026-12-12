-- Qualify built-in digest functions; preserve existing privileges and records.
BEGIN;
CREATE OR REPLACE FUNCTION semantic_refresh.append_v1(run_token text, record_name text, record_body text)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, semantic_refresh, pg_temp
AS $$
DECLARE target text;
BEGIN
    SELECT w.generation INTO target
    FROM semantic_refresh.writer_v1 w JOIN semantic_refresh.target_v1 t
      ON t.singleton=w.singleton AND t.generation=w.generation
    JOIN semantic_refresh.records_v1 p
      ON p.name='maxsim-plan-' || t.generation || '.json'
     AND p.body_sha256=t.plan_body_sha256
    WHERE w.singleton=1 AND w.token=run_token FOR UPDATE OF w;
    IF NOT FOUND THEN RETURN false; END IF;
    IF record_name <> 'maxsim-encoded-' || target || '.json'
       AND record_name !~ ('^maxsim-stage-' || target || '-[0-9]{1,6}[.]json$')
    THEN RETURN false; END IF;
    INSERT INTO semantic_refresh.records_v1(name,body,body_sha256)
    VALUES(record_name,record_body,pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(record_body,'UTF8')),'hex'))
    ON CONFLICT(name) DO NOTHING;
    RETURN EXISTS (SELECT 1 FROM semantic_refresh.records_v1
                   WHERE name=record_name AND body=record_body);
END
$$;
COMMIT;
