-- Separate, explicit enrollment step. The dedicated login must already exist.
-- This does not grant source data, feedback access, owner membership or READY.
BEGIN;
GRANT USAGE ON SCHEMA semantic_refresh TO session_search_semantic_worker;
GRANT SELECT ON TABLE semantic_refresh.records_v1 TO session_search_semantic_worker;
GRANT EXECUTE ON FUNCTION semantic_refresh.claim_v1(text,text),
    semantic_refresh.append_v1(text,text,text), semantic_refresh.release_v1(text)
    TO session_search_semantic_worker;
COMMIT;
