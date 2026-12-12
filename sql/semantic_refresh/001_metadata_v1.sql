-- Opt-in metadata store in an explicitly selected existing private database.
-- Do not apply to data shards. Run as the schema owner; grant the worker
-- capability separately after approval. No login, password or service here.
BEGIN;
CREATE SCHEMA semantic_refresh;
REVOKE ALL ON SCHEMA semantic_refresh FROM PUBLIC;
CREATE TABLE semantic_refresh.records_v1 (
    name text PRIMARY KEY CHECK (
        name ~ '^(maxsim-(plan|encoded|ready)-[0-9a-f]{64}|maxsim-stage-[0-9a-f]{64}-[0-9]{1,6})[.]json$'
    ),
    body text NOT NULL CHECK (
        octet_length(body) BETWEEN 2 AND 33554432
        AND octet_length(body) = char_length(body)
        AND jsonb_typeof(body::jsonb) = 'object'
        AND (name NOT LIKE 'maxsim-stage-%' OR octet_length(body) <= 32768)
    ),
    body_sha256 text NOT NULL CHECK (
        body_sha256 = encode(sha256(convert_to(body,'UTF8')),'hex')
    )
);
-- Owner-only target binding; the worker cannot change the approved plan.
CREATE TABLE semantic_refresh.target_v1 (
    singleton integer PRIMARY KEY CHECK (singleton=1),
    generation text NOT NULL CHECK (generation ~ '^[0-9a-f]{64}$'),
    plan_body_sha256 text NOT NULL CHECK (plan_body_sha256 ~ '^[0-9a-f]{64}$')
);
CREATE TABLE semantic_refresh.writer_v1 (
    singleton integer PRIMARY KEY CHECK (singleton=1),
    generation text NOT NULL CHECK (generation ~ '^[0-9a-f]{64}$'),
    token text NOT NULL CHECK (token ~ '^[0-9a-f]{32}$'),
    acquired_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON TABLE semantic_refresh.records_v1, semantic_refresh.writer_v1,
    semantic_refresh.target_v1 FROM PUBLIC;

CREATE FUNCTION semantic_refresh.claim_v1(target text, run_token text)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, semantic_refresh, pg_temp
AS $$
BEGIN
    INSERT INTO semantic_refresh.writer_v1(singleton,generation,token)
    SELECT 1,t.generation,run_token
    FROM semantic_refresh.target_v1 t
    JOIN semantic_refresh.records_v1 p
      ON p.name='maxsim-plan-' || t.generation || '.json'
     AND p.body_sha256=t.plan_body_sha256
    WHERE t.singleton=1 AND t.generation=target
      AND p.body::jsonb->>'generation'=target
    ON CONFLICT (singleton) DO NOTHING;
    RETURN FOUND;
END
$$;
CREATE FUNCTION semantic_refresh.append_v1(run_token text, record_name text, record_body text)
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
    VALUES(record_name,record_body,encode(sha256(convert_to(record_body,'UTF8')),'hex'))
    ON CONFLICT(name) DO NOTHING;
    RETURN EXISTS (SELECT 1 FROM semantic_refresh.records_v1
                   WHERE name=record_name AND body=record_body);
END
$$;
CREATE FUNCTION semantic_refresh.release_v1(run_token text)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, semantic_refresh, pg_temp
AS $$
BEGIN
    DELETE FROM semantic_refresh.writer_v1 WHERE singleton=1 AND token=run_token;
    RETURN FOUND;
END
$$;
REVOKE ALL ON FUNCTION semantic_refresh.claim_v1(text,text),
    semantic_refresh.append_v1(text,text,text), semantic_refresh.release_v1(text) FROM PUBLIC;
COMMIT;
