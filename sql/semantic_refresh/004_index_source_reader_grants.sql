-- Explicit separate enrollment of a preexisting dedicated login; no table reads.
BEGIN;
GRANT USAGE ON SCHEMA semantic_refresh TO session_search_index_source_reader;
GRANT EXECUTE ON FUNCTION semantic_refresh.authorize_index_source_v1(text,text,text,text,text[])
    TO session_search_index_source_reader;
COMMIT;
