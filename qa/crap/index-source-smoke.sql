-- Exact approved plan, no live data. Existing metadata smoke has released its writer.
\set ON_ERROR_STOP on
DO $$
BEGIN
 IF semantic_refresh.bind_index_source_v1() <> 2 THEN
    RAISE EXCEPTION 'wrong source roster';
 END IF;
END $$;
SET ROLE session_search_index_source_reader;
DO $$
BEGIN
 IF semantic_refresh.authorize_index_source_v1(repeat('e',64),'future-0001','future',repeat('f',64),ARRAY[repeat('1',64)]) THEN
    RAISE EXCEPTION 'idle reader authorized';
 END IF;
 IF has_table_privilege(current_user,'semantic_refresh.records_v1','SELECT')
 OR has_table_privilege(current_user,'semantic_refresh.source_roster_v1','SELECT')
 OR has_table_privilege(current_user,'semantic_refresh.target_v1','SELECT')
 OR has_function_privilege(current_user,'semantic_refresh.bind_index_source_v1()','EXECUTE')
 OR has_function_privilege(current_user,'semantic_refresh.claim_v1(text,text)','EXECUTE') THEN
    RAISE EXCEPTION 'unexpected reader rights';
 END IF;
END $$;
RESET ROLE;
SET ROLE session_search_semantic_worker;
SELECT semantic_refresh.claim_v1(repeat('a',64),repeat('b',32));
RESET ROLE;
SET ROLE session_search_index_source_reader;
DO $$
BEGIN
 IF NOT semantic_refresh.authorize_index_source_v1(repeat('e',64),'future-0001','future',repeat('f',64),ARRAY[repeat('1',64),repeat('2',64)])
 OR semantic_refresh.authorize_index_source_v1(repeat('e',64),'future-0001','future',repeat('f',64),ARRAY[repeat('1',64),repeat('1',64)])
 OR semantic_refresh.authorize_index_source_v1(repeat('d',64),'future-0001','future',repeat('f',64),ARRAY[repeat('1',64)])
 OR semantic_refresh.authorize_index_source_v1(repeat('e',64),'other-0001','other',repeat('f',64),ARRAY[repeat('1',64)])
 OR semantic_refresh.authorize_index_source_v1(repeat('e',64),'future-0001','future',repeat('d',64),ARRAY[repeat('1',64)])
 OR semantic_refresh.authorize_index_source_v1(repeat('e',64),'future-0001','future',repeat('f',64),ARRAY[repeat('3',64)])
 OR semantic_refresh.authorize_index_source_v1(repeat('e',64),'future-0001','future',repeat('f',64),ARRAY[]::text[])
 THEN RAISE EXCEPTION 'source authorization mismatch'; END IF;
END $$;
RESET ROLE;
SET ROLE session_search_semantic_worker;
SELECT semantic_refresh.release_v1(repeat('b',32));
RESET ROLE;
SELECT 'INDEX_SOURCE_SQL_PASS';
