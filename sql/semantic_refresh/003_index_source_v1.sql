-- Owner-derived, indexed authorization roster; no corpus content.
BEGIN;
CREATE TABLE semantic_refresh.source_roster_v1 (
    plan_body_sha256 text NOT NULL CHECK (plan_body_sha256 ~ '^[0-9a-f]{64}$'),
    plan_sha256 text NOT NULL CHECK (plan_sha256 ~ '^[0-9a-f]{64}$'),
    shard_id text NOT NULL,
    provider text NOT NULL CHECK (provider ~ '^[a-z0-9]{1,128}$'),
    generation_id text NOT NULL CHECK (generation_id ~ '^[0-9a-f]{64}$'),
    text_sha text NOT NULL CHECK (text_sha ~ '^[0-9a-f]{64}$'),
    PRIMARY KEY (plan_body_sha256,text_sha),
    CHECK (shard_id ~ ('^' || provider || '-[0-9]{4}$'))
);
REVOKE ALL ON semantic_refresh.source_roster_v1 FROM PUBLIC;

-- Invoker is the owner, not the Job or the router reader.
-- The target and plan must have already passed canonical qualification.
CREATE FUNCTION semantic_refresh.bind_index_source_v1()
RETURNS bigint LANGUAGE plpgsql
SET search_path = pg_catalog, semantic_refresh, pg_temp
AS $$
DECLARE
    plan jsonb;
    digest text;
    target_generation text;
    expected bigint;
    observed bigint;
BEGIN
    LOCK TABLE semantic_refresh.writer_v1 IN SHARE ROW EXCLUSIVE MODE;
    LOCK TABLE semantic_refresh.target_v1 IN SHARE ROW EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM semantic_refresh.writer_v1) THEN
        RAISE EXCEPTION 'INDEX_SOURCE_WRITER_ACTIVE';
    END IF;
    SELECT r.body::jsonb,t.plan_body_sha256,t.generation INTO STRICT plan,digest,target_generation
    FROM semantic_refresh.target_v1 t
    JOIN semantic_refresh.records_v1 r
      ON r.name='maxsim-plan-' || t.generation || '.json'
     AND r.body_sha256=t.plan_body_sha256
    WHERE t.singleton=1;
    expected := (plan->'source'->>'distinct')::bigint;
    IF plan->>'generation' IS DISTINCT FROM target_generation
       OR expected IS NULL OR expected < 1 OR expected > 150000
       OR jsonb_typeof(plan->'shards') IS DISTINCT FROM 'array'
       OR NOT COALESCE(plan->>'plan_sha256' ~ '^[0-9a-f]{64}$',false) THEN
        RAISE EXCEPTION 'INDEX_SOURCE_PLAN_INVALID';
    END IF;
    -- The primary key also rejects duplicate hash assignments across shards.
    INSERT INTO semantic_refresh.source_roster_v1
        (plan_body_sha256,plan_sha256,shard_id,provider,generation_id,text_sha)
    SELECT digest,plan->>'plan_sha256',s->>'shard_id',s->>'provider',s->>'generation_id',k
    FROM jsonb_array_elements(plan->'shards') AS s
    CROSS JOIN LATERAL jsonb_array_elements_text(s->'keys') AS k
    ON CONFLICT DO NOTHING;
    SELECT count(*) INTO observed FROM semantic_refresh.source_roster_v1 r
      WHERE r.plan_body_sha256=digest;
    IF observed <> expected OR EXISTS (
        SELECT s->>'shard_id',s->>'provider',s->>'generation_id',k
        FROM jsonb_array_elements(plan->'shards') AS s
        CROSS JOIN LATERAL jsonb_array_elements_text(s->'keys') AS k
        EXCEPT
        SELECT r.shard_id,r.provider,r.generation_id,r.text_sha
        FROM semantic_refresh.source_roster_v1 r
        WHERE r.plan_body_sha256=digest AND r.plan_sha256=plan->>'plan_sha256'
    ) THEN
        RAISE EXCEPTION 'INDEX_SOURCE_ROSTER_MISMATCH';
    END IF;
    RETURN observed;
END
$$;

-- A boolean capability only. The reader cannot inspect any roster or claim.
CREATE FUNCTION semantic_refresh.authorize_index_source_v1(
    requested_plan text, requested_shard text, requested_provider text,
    requested_generation text, requested_hashes text[]
) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, semantic_refresh, pg_temp
AS $$
    SELECT COALESCE(
        cardinality(requested_hashes) BETWEEN 1 AND 50
        AND array_ndims(requested_hashes)=1
        AND (SELECT count(*) FROM semantic_refresh.target_v1 t
            JOIN semantic_refresh.writer_v1 w
              ON w.singleton=t.singleton AND w.generation=t.generation
            JOIN semantic_refresh.source_roster_v1 r ON r.plan_body_sha256=t.plan_body_sha256
            WHERE t.singleton=1 AND r.plan_sha256=requested_plan
              AND r.shard_id=requested_shard AND r.provider=requested_provider
              AND r.generation_id=requested_generation AND r.text_sha=ANY(requested_hashes)
        )=cardinality(requested_hashes),
        false
    )
$$;
REVOKE ALL ON FUNCTION semantic_refresh.bind_index_source_v1(),
    semantic_refresh.authorize_index_source_v1(text,text,text,text,text[]) FROM PUBLIC;
COMMIT;
