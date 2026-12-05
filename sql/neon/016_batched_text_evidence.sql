BEGIN;

-- Same internal reader and authorization. Return complete groups, not a
-- locator list that requires another network round trip for every occurrence.
CREATE OR REPLACE FUNCTION session_search.lookup_generation_texts_v1(
    target_generation_id text,
    text_hashes text[],
    occurrence_limit integer
)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, session_search, pg_temp
AS $$
DECLARE
    gen session_search.generations%ROWTYPE;
    totals jsonb;
    groups jsonb := '[]'::jsonb;
    key text;
    n bigint;
    remaining integer := occurrence_limit;
    original text;
    occurrences jsonb;
    candidate jsonb;
    truncated boolean := false;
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

    SELECT jsonb_object_agg(k,nrows) INTO totals
    FROM (
        SELECT h.k,count(m.message_id) AS nrows
        FROM unnest(text_hashes) AS h(k)
        LEFT JOIN session_search.messages m
          ON m.generation_id=target_generation_id
         AND public.digest(m.text,'sha256')=decode(h.k,'hex')
         AND m.search_class IN ('dialogue','evidence')
        GROUP BY h.k
    ) AS counts;

    FOREACH key IN ARRAY text_hashes LOOP
        n := (totals->>key)::bigint;
        IF n=0 THEN CONTINUE; END IF;
        IF n>remaining THEN truncated := true; EXIT; END IF;

        -- Read one complete original from the same immutable snapshot.
        SELECT m.text INTO original FROM session_search.messages m
        WHERE m.generation_id=target_generation_id
          AND public.digest(m.text,'sha256')=decode(key,'hex')
          AND m.search_class IN ('dialogue','evidence')
        LIMIT 1;
        IF octet_length(original)>262144 THEN truncated := true; EXIT; END IF;

        SELECT jsonb_agg(jsonb_build_object(
            'shard_id',gen.shard_id,'generation_id',gen.generation_id,
            'session_id',m.session_id,'message_id',m.message_id,'ordinal',m.ordinal,
            'provider',gen.provider,'session_title',s.title,'session_coverage',s.coverage_state,
            'role',m.role,'search_class',m.search_class,'create_time',m.create_time
        ) ORDER BY m.session_id COLLATE "C",m.ordinal,m.message_id COLLATE "C") INTO occurrences
        FROM session_search.messages m
        JOIN session_search.sessions s USING(generation_id,session_id)
        WHERE m.generation_id=target_generation_id
          AND public.digest(m.text,'sha256')=decode(key,'hex')
          AND m.search_class IN ('dialogue','evidence');

        IF jsonb_array_length(occurrences) IS DISTINCT FROM n THEN
            RAISE EXCEPTION 'lookup occurrence mismatch' USING ERRCODE='55000';
        END IF;
        candidate := groups || jsonb_build_array(jsonb_build_object(
            'text_sha',key,'text',original,'occurrences',occurrences));
        -- Conservative SQL-side serialized group budget; router separately
        -- enforces its final JSON response budget across all shards.
        IF octet_length(candidate::text)>262144 THEN truncated := true; EXIT; END IF;
        groups := candidate;
        remaining := remaining-n;
    END LOOP;

    RETURN jsonb_build_object(
        'status','OK','generation_id',gen.generation_id,'shard_id',gen.shard_id,
        'provider',gen.provider,'counts',totals,'groups',groups,'truncated',truncated
    );
END
$$;
COMMIT;
