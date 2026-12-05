\set ON_ERROR_STOP on
CREATE EXTENSION plpgsql_check;
LOAD 'plpgsql_check';
SET plpgsql_check.profiler = on;

-- Positive control: a single taken branch is not complete coverage.
CREATE FUNCTION public.crap_calibrate(x boolean) RETURNS integer LANGUAGE plpgsql AS $$
BEGIN
    IF x THEN RETURN 1;
    ELSE RETURN 0;
    END IF;
END;
$$;
DO $$
BEGIN
    IF public.crap_calibrate(true) <> 1 OR
       plpgsql_coverage_branches('public.crap_calibrate(boolean)'::regprocedure) IS DISTINCT FROM 0.5::float8 THEN
        RAISE EXCEPTION 'partial branch calibration failed';
    END IF;
    IF public.crap_calibrate(false) <> 0 OR
       plpgsql_coverage_branches('public.crap_calibrate(boolean)'::regprocedure) IS DISTINCT FROM 1.0::float8 THEN
        RAISE EXCEPTION 'complete branch calibration failed';
    END IF;
END
$$;

SET ROLE session_search_reader;
DO $$
BEGIN
    IF (session_search.generation_status()->>'active')::boolean IS DISTINCT FROM false THEN
        RAISE EXCEPTION 'unexpected active generation';
    END IF;
    BEGIN
        PERFORM session_search.search('copper',ARRAY['dialogue'],2);
        RAISE EXCEPTION 'legacy active wrapper accepted missing generation';
    EXCEPTION WHEN object_not_in_prerequisite_state THEN NULL;
    END;
    BEGIN
        PERFORM session_search.search_v2('copper',ARRAY['dialogue'],2);
        RAISE EXCEPTION 'v2 active wrapper accepted missing generation';
    EXCEPTION WHEN object_not_in_prerequisite_state THEN NULL;
    END;
    BEGIN
        PERFORM session_search.search_grouped_v3('copper',ARRAY['dialogue'],2,6);
        RAISE EXCEPTION 'v3 active wrapper accepted missing generation';
    EXCEPTION WHEN object_not_in_prerequisite_state THEN NULL;
    END;
END
$$;
RESET ROLE;

INSERT INTO session_search.generations(generation_id, shard_id, provider, source_manifest_sha256)
VALUES (repeat('a',64),'synthetic-shard','synthetic',repeat('b',64));
INSERT INTO session_search.sessions(generation_id,session_id,title,coverage_state)
VALUES (repeat('a',64),'synthetic-session','Synthetic','COMPLETE_EXPOSED_CONVERSATION');
INSERT INTO session_search.messages(generation_id,session_id,ordinal,message_id,role,search_class,text)
VALUES (repeat('a',64),'synthetic-session',0,'m1','user','dialogue','copper compass'),
       (repeat('a',64),'synthetic-session',1,'m2','assistant','dialogue','copper compass');
DO $$ BEGIN
    BEGIN
        PERFORM session_search.mark_generation_ready(repeat('a',64),repeat('b',64),1,3);
        RAISE EXCEPTION 'wrong counts accepted';
    EXCEPTION WHEN object_not_in_prerequisite_state THEN NULL;
    END;
    BEGIN
        PERFORM session_search.activate_generation(repeat('a',64),NULL);
        RAISE EXCEPTION 'BUILDING activated';
    EXCEPTION WHEN object_not_in_prerequisite_state THEN NULL;
    END;
    PERFORM session_search.mark_generation_ready(repeat('a',64),repeat('b',64),1,2);
    PERFORM session_search.activate_generation(repeat('a',64),NULL);
END $$;
DO $$
BEGIN
    BEGIN
        UPDATE session_search.messages SET text='unexpected' WHERE message_id='m1';
        RAISE EXCEPTION 'READY message mutation accepted';
    EXCEPTION WHEN object_not_in_prerequisite_state THEN NULL;
    END;
    BEGIN
        PERFORM session_search.activate_generation(repeat('a',64),NULL);
        RAISE EXCEPTION 'stale activation accepted';
    EXCEPTION WHEN object_not_in_prerequisite_state THEN NULL;
    END;
    BEGIN
        INSERT INTO session_search.generations(generation_id,shard_id,provider,source_manifest_sha256,state,ready_at)
        VALUES (repeat('c',64),'synthetic-shard','synthetic',repeat('b',64),'READY',now());
        RAISE EXCEPTION 'direct READY insertion accepted';
    EXCEPTION WHEN object_not_in_prerequisite_state THEN NULL;
    END;
END
$$;
SET ROLE session_search_reader;
DO $$
DECLARE result jsonb;
BEGIN
    result := session_search.search_generation_grouped_v3(repeat('a',64),'copper compass',ARRAY['dialogue'],10,30);
    IF jsonb_array_length(result->'groups') IS DISTINCT FROM 1
       OR (result->'groups'->0->>'occurrence_count')::integer IS DISTINCT FROM 2 THEN
        RAISE EXCEPTION 'grouping contract failed';
    END IF;
    IF jsonb_array_length(session_search.search('copper',ARRAY['dialogue'],10)->'hits') IS DISTINCT FROM 2
       OR jsonb_array_length(session_search.search_v2('copper',ARRAY['dialogue'],10)->'hits') IS DISTINCT FROM 2
       OR jsonb_array_length(session_search.search_generation_grouped_v1(repeat('a',64),'copper',ARRAY['dialogue'],10)->'groups') IS DISTINCT FROM 1
       OR jsonb_array_length(session_search.search_generation_grouped_v2(repeat('a',64),'copper',ARRAY['dialogue'],10,30)->'groups') IS DISTINCT FROM 1
       OR jsonb_array_length(session_search.search_grouped_v3('copper',ARRAY['dialogue'],10,30)->'groups') IS DISTINCT FROM 1 THEN
        RAISE EXCEPTION 'versioned retrieval compatibility failed';
    END IF;
    IF session_search.search_generation_grouped_v3(repeat('a',64),'copper impossible',ARRAY['dialogue'],10,30)->>'status' IS DISTINCT FROM 'NO_SIGNAL'
       OR session_search.search_generation_grouped_v3(repeat('a',64),'copper impossible',ARRAY['dialogue'],10,30,search_mode=>'recall')->>'status' IS DISTINCT FROM 'FOUND' THEN
        RAISE EXCEPTION 'strict/recall contract failed';
    END IF;
    BEGIN
        PERFORM session_search.search_generation_grouped_v3(repeat('a',64),'copper',ARRAY['dialogue'],10,9);
        RAISE EXCEPTION 'invalid candidate budget accepted';
    EXCEPTION WHEN invalid_parameter_value THEN NULL;
    END;
    result := session_search.read_generation_session_v1(repeat('a',64),'synthetic-session',0,NULL,0,1,6);
    IF result->'messages'->0->>'text' IS DISTINCT FROM 'copper'
       OR (result->>'has_more')::boolean IS DISTINCT FROM true THEN
        RAISE EXCEPTION 'pagination contract failed';
    END IF;
    result := session_search.read_generation_session_v1(repeat('a',64),'synthetic-session',0,'m1',6,2,100);
    IF result->'messages'->0->>'text' IS DISTINCT FROM ' compass'
       OR result->'messages'->1->>'text' IS DISTINCT FROM 'copper compass'
       OR (result->>'has_more')::boolean IS DISTINCT FROM false THEN
        RAISE EXCEPTION 'pagination continuation failed';
    END IF;
    BEGIN
        PERFORM session_search.read_generation_session_v1(repeat('a',64),'synthetic-session',0,NULL,0,0,6);
        RAISE EXCEPTION 'invalid limit accepted';
    EXCEPTION WHEN invalid_parameter_value THEN NULL;
    END;
    BEGIN
        PERFORM count(*) FROM session_search.messages;
        RAISE EXCEPTION 'reader unexpectedly has table access';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END
$$;
DO $$
DECLARE result jsonb;
        key text := encode(sha256(convert_to('copper compass','UTF8')),'hex');
BEGIN
    result := session_search.lookup_generation_texts_v1(repeat('a',64),ARRAY[key,repeat('f',64)],1);
    IF result->>'generation_id' IS DISTINCT FROM repeat('a',64)
       OR (result->'counts'->>key)::integer IS DISTINCT FROM 2
       OR (result->'counts'->>repeat('f',64))::integer IS DISTINCT FROM 0
       OR jsonb_array_length(result->'groups') IS DISTINCT FROM 0
       OR (result->>'truncated')::boolean IS DISTINCT FROM true THEN
        RAISE EXCEPTION 'bounded hash lookup contract failed';
    END IF;
    result := session_search.lookup_generation_texts_v1(repeat('a',64),ARRAY[key],2);
    IF jsonb_array_length(result->'groups') IS DISTINCT FROM 1
       OR result->'groups'->0->>'text' IS DISTINCT FROM 'copper compass'
       OR result->'groups'->0->>'text_sha' IS DISTINCT FROM key
       OR jsonb_array_length(result->'groups'->0->'occurrences') IS DISTINCT FROM 2
       OR result->'groups'->0->'occurrences'->0->>'message_id' IS DISTINCT FROM 'm1'
       OR result->'groups'->0->'occurrences'->1->>'message_id' IS DISTINCT FROM 'm2'
       OR (result->>'truncated')::boolean IS DISTINCT FROM false THEN
        RAISE EXCEPTION 'complete hash lookup contract failed';
    END IF;
    BEGIN
        PERFORM session_search.lookup_generation_texts_v1(repeat('f',64),ARRAY[key],2);
        RAISE EXCEPTION 'missing generation accepted';
    EXCEPTION WHEN object_not_in_prerequisite_state THEN NULL;
    END;
    BEGIN
        PERFORM session_search.lookup_generation_texts_v1(repeat('a',64),ARRAY[key,key],2);
        RAISE EXCEPTION 'duplicate hash accepted';
    EXCEPTION WHEN invalid_parameter_value THEN NULL;
    END;
END $$;
RESET ROLE;

-- Whole-group byte bounds use UTF-8 bytes, not character counts.
INSERT INTO session_search.generations(generation_id,shard_id,provider,source_manifest_sha256)
VALUES(repeat('e',64),'byte-probe','synthetic',repeat('b',64));
INSERT INTO session_search.sessions(generation_id,session_id,title,coverage_state)
VALUES(repeat('e',64),'byte-session',NULL,'COMPLETE_EXPOSED_CONVERSATION');
INSERT INTO session_search.messages(generation_id,session_id,ordinal,message_id,role,search_class,text)
VALUES(repeat('e',64),'byte-session',0,'large','user','dialogue',repeat('😀',66000)),
      (repeat('e',64),'byte-session',1,'small','user','dialogue','small');
DO $$ BEGIN
    PERFORM session_search.mark_generation_ready(repeat('e',64),repeat('b',64),1,2);
END $$;
SET ROLE session_search_reader;
DO $$
DECLARE result jsonb;
        large_key text := encode(sha256(convert_to(repeat('😀',66000),'UTF8')),'hex');
        small_key text := encode(sha256(convert_to('small','UTF8')),'hex');
BEGIN
    result:=session_search.lookup_generation_texts_v1(repeat('e',64),ARRAY[large_key,small_key],256);
    IF result->'groups' IS DISTINCT FROM '[]'::jsonb
       OR result->>'truncated' IS DISTINCT FROM 'true'
       OR result->'counts'->>small_key IS DISTINCT FROM '1'
    THEN RAISE EXCEPTION 'byte prefix violated'; END IF;
    result:=session_search.lookup_generation_texts_v1(repeat('e',64),ARRAY[small_key,large_key],256);
    IF jsonb_array_length(result->'groups') IS DISTINCT FROM 1
       OR result->'groups'->0->>'text' IS DISTINCT FROM 'small'
       OR result->>'truncated' IS DISTINCT FROM 'true'
    THEN RAISE EXCEPTION 'byte prefix violated'; END IF;
END $$;
RESET ROLE;
-- Keep unprofiled routines separate: their measured coverage is unknown.
COPY (
    SELECT p.oid::regprocedure::text AS function,
           CASE WHEN l.lanname='plpgsql' AND EXISTS (
               SELECT 1 FROM plpgsql_profiler_function_statements_tb(p.oid::regprocedure) s WHERE s.exec_stmts > 0
           ) THEN plpgsql_coverage_statements(p.oid::regprocedure) END AS statement_coverage,
           CASE WHEN l.lanname='plpgsql' AND EXISTS (
               SELECT 1 FROM plpgsql_profiler_function_statements_tb(p.oid::regprocedure) s WHERE s.exec_stmts > 0
           ) THEN plpgsql_coverage_branches(p.oid::regprocedure) END AS branch_coverage,
           l.lanname AS language
    FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
    JOIN pg_language l ON l.oid=p.prolang
    WHERE n.nspname='session_search'
    ORDER BY 1
) TO STDOUT WITH CSV HEADER;
