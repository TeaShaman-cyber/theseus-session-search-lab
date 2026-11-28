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

INSERT INTO session_search.generations(generation_id, shard_id, provider, source_manifest_sha256)
VALUES (repeat('a',64),'synthetic-shard','synthetic',repeat('b',64));
INSERT INTO session_search.sessions(generation_id,session_id,title,coverage_state)
VALUES (repeat('a',64),'synthetic-session','Synthetic','COMPLETE_EXPOSED_CONVERSATION');
INSERT INTO session_search.messages(generation_id,session_id,ordinal,message_id,role,search_class,text)
VALUES (repeat('a',64),'synthetic-session',0,'m1','user','dialogue','copper compass'),
       (repeat('a',64),'synthetic-session',1,'m2','assistant','dialogue','copper compass');
DO $$ BEGIN
    PERFORM session_search.mark_generation_ready(repeat('a',64),repeat('b',64),1,2);
    PERFORM session_search.activate_generation(repeat('a',64),NULL);
END $$;
SET ROLE session_search_reader;
DO $$
DECLARE result jsonb;
BEGIN
    result := session_search.search_generation_grouped_v3(repeat('a',64),'copper compass',ARRAY['dialogue'],10,30);
    IF jsonb_array_length(result->'groups') IS DISTINCT FROM 1
       OR (result->'groups'->0->>'occurrence_count')::integer IS DISTINCT FROM 2 THEN
        RAISE EXCEPTION 'grouping contract failed';
    END IF;
    result := session_search.read_generation_session_v1(repeat('a',64),'synthetic-session',0,NULL,0,1,6);
    IF result->'messages'->0->>'text' IS DISTINCT FROM 'copper'
       OR (result->>'has_more')::boolean IS DISTINCT FROM true THEN
        RAISE EXCEPTION 'pagination contract failed';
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
