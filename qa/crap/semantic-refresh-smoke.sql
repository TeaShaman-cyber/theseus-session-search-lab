-- Synthetic database, separate from actual corpus and feedback.
\set ON_ERROR_STOP on

INSERT INTO semantic_refresh.records_v1(name,body,body_sha256)
SELECT 'maxsim-plan-' || repeat('a',64) || '.json', b,
       encode(sha256(convert_to(b,'UTF8')),'hex')
FROM (SELECT jsonb_build_object('generation',repeat('a',64),
    'plan_sha256',repeat('e',64),'source',jsonb_build_object('distinct',2),
    'shards',jsonb_build_array(jsonb_build_object('shard_id','future-0001',
        'provider','future','generation_id',repeat('f',64),
        'keys',jsonb_build_array(repeat('1',64),repeat('2',64)))))::text AS b) AS fixture;
INSERT INTO semantic_refresh.target_v1(singleton,generation,plan_body_sha256)
SELECT 1,repeat('a',64),body_sha256 FROM semantic_refresh.records_v1;
SET ROLE session_search_semantic_worker;
DO $$
DECLARE
    gen text := repeat('a',64);
    token text := repeat('b',32);
    other text := repeat('c',32);
    rec text := 'maxsim-stage-' || gen || '-0.json';
BEGIN
    IF semantic_refresh.claim_v1(repeat('d',64),token) THEN
        RAISE EXCEPTION 'unapproved target accepted';
    END IF;
    IF NOT semantic_refresh.claim_v1(gen,token)
       OR semantic_refresh.claim_v1(gen,other)
       OR semantic_refresh.claim_v1(gen,token) THEN
        RAISE EXCEPTION 'writer exclusivity violated';
    END IF;
    IF NOT semantic_refresh.append_v1(token,rec,'{"rows":[]}')
       OR NOT semantic_refresh.append_v1(token,rec,'{"rows":[]}')
       OR semantic_refresh.append_v1(token,rec,'{"rows":[1]}')
       OR semantic_refresh.append_v1(other,rec,'{"rows":[]}')
       OR semantic_refresh.append_v1(token,'maxsim-ready-' || gen || '.json','{}')
       OR semantic_refresh.append_v1(token,'maxsim-plan-' || gen || '.json','{}')
       OR semantic_refresh.append_v1(token,'maxsim-stage-' || repeat('d',64) || '-0.json','{}')
    THEN
        RAISE EXCEPTION 'immutable stage or authority boundary violated';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM semantic_refresh.records_v1
                   WHERE name=rec AND body='{"rows":[]}')
       OR semantic_refresh.release_v1(other)
    THEN
        RAISE EXCEPTION 'readback or ownership mismatch';
    END IF;
    IF has_table_privilege(current_user,'semantic_refresh.records_v1','INSERT')
       OR has_table_privilege(current_user,'semantic_refresh.records_v1','UPDATE')
       OR has_table_privilege(current_user,'semantic_refresh.records_v1','DELETE')
       OR has_table_privilege(current_user,'semantic_refresh.writer_v1','SELECT')
       OR has_table_privilege(current_user,'semantic_refresh.writer_v1','DELETE')
       OR has_table_privilege(current_user,'semantic_refresh.target_v1','SELECT')
       OR has_table_privilege(current_user,'semantic_refresh.target_v1','INSERT')
       OR has_table_privilege(current_user,'semantic_refresh.target_v1','UPDATE')
       OR has_table_privilege(current_user,'semantic_refresh.target_v1','DELETE')
    THEN
        RAISE EXCEPTION 'unexpected direct write privileges';
    END IF;
END
$$;
RESET ROLE;
-- Simulate independent later execution. Claim remains committed.
SET ROLE session_search_semantic_worker;
DO $$
BEGIN
    IF semantic_refresh.claim_v1(repeat('a',64),repeat('c',32)) THEN
        RAISE EXCEPTION 'claim lost between transactions';
    END IF;
    IF NOT semantic_refresh.release_v1(repeat('b',32))
       OR NOT semantic_refresh.claim_v1(repeat('a',64),repeat('c',32))
       OR NOT semantic_refresh.release_v1(repeat('c',32)) THEN
        RAISE EXCEPTION 'writer handoff failed';
    END IF;
END
$$;
RESET ROLE;
SELECT 'SEMANTIC_REFRESH_SQL_PASS';
