BEGIN;

-- UTF-8 is the exact-text identity used by the existing Python index operator.
-- Use the standard immutable pgcrypto text digest; do not copy source rows.
CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA public;
DO $$
BEGIN
    IF current_setting('server_encoding') <> 'UTF8'
       OR NOT EXISTS (
           SELECT 1 FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace
           WHERE e.extname='pgcrypto' AND n.nspname='public'
       ) THEN
        RAISE EXCEPTION 'text hash prerequisites not met';
    END IF;
END $$;

CREATE INDEX messages_generation_text_sha
    ON session_search.messages (generation_id, public.digest(text,'sha256'))
    WHERE search_class IN ('dialogue','evidence');

CREATE FUNCTION session_search.lookup_generation_texts_v1(
    target_generation_id text,
    text_hashes text[],
    occurrence_limit integer
)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, session_search, pg_temp
AS $$
DECLARE
    gen session_search.generations%ROWTYPE;
    matches jsonb;
    totals jsonb;
    truncated boolean;
BEGIN
    IF text_hashes IS NULL OR cardinality(text_hashes) NOT BETWEEN 1 AND 50
       OR array_ndims(text_hashes) <> 1
       OR occurrence_limit IS NULL OR occurrence_limit NOT BETWEEN 1 AND 256
       OR EXISTS (SELECT 1 FROM unnest(text_hashes) AS h(k) WHERE k IS NULL OR k !~ '^[0-9a-f]{64}$')
       OR (SELECT count(DISTINCT k) FROM unnest(text_hashes) AS h(k)) <> cardinality(text_hashes)
    THEN
        RAISE EXCEPTION 'text lookup bounds invalid' USING ERRCODE='22023';
    END IF;
    SELECT * INTO gen FROM session_search.generations
    WHERE generation_id=target_generation_id AND state='READY';
    IF NOT FOUND OR gen.projection_schema_version <> 'session-search-federated-v1' THEN
        RAISE EXCEPTION 'lookup generation not READY' USING ERRCODE='55000';
    END IF;

    WITH wanted AS (
        SELECT k, rank, decode(k,'hex') AS digest
        FROM unnest(text_hashes) WITH ORDINALITY AS h(k,rank)
    ), hits AS MATERIALIZED (
        SELECT w.k,w.rank,m.session_id,m.ordinal,m.message_id
        FROM wanted w JOIN session_search.messages m
          ON m.generation_id=target_generation_id
         AND public.digest(m.text,'sha256')=w.digest
        WHERE m.search_class IN ('dialogue','evidence')
    ), counts AS (
        SELECT w.k,count(h.message_id) AS n FROM wanted w
        LEFT JOIN hits h ON h.k=w.k GROUP BY w.k
    ), bounded AS (
        SELECT * FROM hits ORDER BY rank,session_id COLLATE "C",ordinal,message_id COLLATE "C"
        LIMIT occurrence_limit
    )
    SELECT
        (SELECT coalesce(jsonb_agg(jsonb_build_object(
            'text_sha',k,'shard_id',gen.shard_id,'generation_id',gen.generation_id,
            'session_id',session_id,'message_id',message_id,'ordinal',ordinal
        ) ORDER BY rank,session_id COLLATE "C",ordinal,message_id COLLATE "C"),'[]'::jsonb) FROM bounded),
        (SELECT jsonb_object_agg(k,n) FROM counts),
        (SELECT count(*) > occurrence_limit FROM hits)
    INTO matches,totals,truncated;

    RETURN jsonb_build_object(
        'status','OK','generation_id',gen.generation_id,'shard_id',gen.shard_id,
        'provider',gen.provider,'counts',totals,'locators',matches,'truncated',truncated
    );
END
$$;
ALTER FUNCTION session_search.lookup_generation_texts_v1(text,text[],integer) OWNER TO session_search_owner;
REVOKE ALL ON FUNCTION session_search.lookup_generation_texts_v1(text,text[],integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION session_search.lookup_generation_texts_v1(text,text[],integer) TO session_search_reader;
COMMIT;
