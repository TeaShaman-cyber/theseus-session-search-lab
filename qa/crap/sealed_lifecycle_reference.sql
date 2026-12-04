-- Generic synthetic design comparison; not a Session Search migration.
-- Evidence acceptance is an input from a trusted controller, not an
-- authorization mechanism. Neither candidate is a production role.
\set ON_ERROR_STOP on
CREATE TEMP TABLE explicit_phase (
    id integer PRIMARY KEY,
    phase text NOT NULL CHECK (phase IN ('BUILDING', 'SEALED', 'READY'))
);
CREATE TEMP TABLE completion_marker (
    id integer PRIMARY KEY,
    state text NOT NULL CHECK (state IN ('BUILDING', 'READY')),
    complete boolean NOT NULL,
    CHECK (state <> 'READY' OR complete)
);
CREATE TEMP VIEW marker_phase AS
SELECT id, CASE WHEN state = 'READY' THEN 'READY'
                WHEN complete THEN 'SEALED' ELSE 'BUILDING' END AS phase
FROM completion_marker;

-- Independent expected outcomes. Acceptance is distinct from completion;
-- evidence flags here model trusted decisions, not actual digest validation.
CREATE TEMP TABLE scenarios (
    name text PRIMARY KEY, initial text NOT NULL, operation text NOT NULL,
    evidence_matches boolean NOT NULL, target_matches boolean NOT NULL,
    expected text NOT NULL, expected_changed integer NOT NULL
);
INSERT INTO scenarios VALUES
 ('finish-loading', 'BUILDING', 'finish', false, true, 'SEALED', 1),
 ('finish-again', 'SEALED', 'finish', false, true, 'SEALED', 0),
 ('finish-ready', 'READY', 'finish', false, true, 'READY', 0),
 ('accept-unfinished', 'BUILDING', 'accept', true, true, 'BUILDING', 0),
 ('accept-mismatch', 'SEALED', 'accept', false, true, 'SEALED', 0),
 ('accept-wrong-target', 'SEALED', 'accept', true, false, 'SEALED', 0),
 ('accept-match', 'SEALED', 'accept', true, true, 'READY', 1),
 ('accept-again', 'READY', 'accept', true, true, 'READY', 0),
 ('finish-wrong-target', 'BUILDING', 'finish', false, false, 'BUILDING', 0);

DO $$
DECLARE
    s record;
    explicit_changed integer;
    marker_changed integer;
    target integer;
BEGIN
    FOR s IN SELECT * FROM scenarios ORDER BY name LOOP
        TRUNCATE explicit_phase, completion_marker;
        INSERT INTO explicit_phase VALUES (1, s.initial), (2, 'BUILDING');
        INSERT INTO completion_marker VALUES
          (1, CASE WHEN s.initial = 'READY' THEN 'READY' ELSE 'BUILDING' END,
           s.initial <> 'BUILDING'), (2, 'BUILDING', false);
        target := CASE WHEN s.target_matches THEN 1 ELSE 3 END;
        IF s.operation = 'finish' THEN
            UPDATE explicit_phase SET phase = 'SEALED'
            WHERE id = target AND phase = 'BUILDING';
            GET DIAGNOSTICS explicit_changed = ROW_COUNT;
            UPDATE completion_marker SET complete = true
            WHERE id = target AND state = 'BUILDING' AND NOT complete;
            GET DIAGNOSTICS marker_changed = ROW_COUNT;
        ELSE
            UPDATE explicit_phase SET phase = 'READY'
            WHERE id = target AND phase = 'SEALED' AND s.evidence_matches;
            GET DIAGNOSTICS explicit_changed = ROW_COUNT;
            UPDATE completion_marker SET state = 'READY'
            WHERE id = target AND state = 'BUILDING' AND complete AND s.evidence_matches;
            GET DIAGNOSTICS marker_changed = ROW_COUNT;
        END IF;
        IF explicit_changed IS DISTINCT FROM s.expected_changed
           OR marker_changed IS DISTINCT FROM s.expected_changed
           OR (SELECT phase FROM explicit_phase WHERE id = 1) IS DISTINCT FROM s.expected
           OR (SELECT phase FROM marker_phase WHERE id = 1) IS DISTINCT FROM s.expected
           OR (SELECT phase FROM explicit_phase WHERE id = 2) IS DISTINCT FROM 'BUILDING'
           OR (SELECT phase FROM marker_phase WHERE id = 2) IS DISTINCT FROM 'BUILDING' THEN
            RAISE EXCEPTION 'lifecycle reference failed: %', s.name;
        END IF;
    END LOOP;

    -- Invalid marker combinations must not enlarge the valid state space.
    BEGIN
        INSERT INTO completion_marker VALUES (9, 'READY', false);
        RAISE EXCEPTION 'invalid marker combination accepted';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
    BEGIN
        INSERT INTO completion_marker VALUES (9, 'SEALED', true);
        RAISE EXCEPTION 'unexpected public state accepted';
    EXCEPTION WHEN check_violation THEN NULL;
    END;

    -- For the valid sealed candidate, legacy status vocabulary is preserved
    -- only by the marker representation. This is not a full client test.
    TRUNCATE explicit_phase, completion_marker;
    INSERT INTO explicit_phase VALUES (1, 'SEALED');
    INSERT INTO completion_marker VALUES (1, 'BUILDING', true);
    IF (SELECT phase FROM explicit_phase WHERE id = 1) = 'BUILDING'
       OR (SELECT state FROM completion_marker WHERE id = 1) IS DISTINCT FROM 'BUILDING'
       OR (SELECT phase FROM marker_phase WHERE id = 1) IS DISTINCT FROM 'SEALED' THEN
        RAISE EXCEPTION 'legacy state reference failed';
    END IF;
END
$$;

-- Actual transaction rollback of the generic load and completion together.
CREATE TEMP TABLE explicit_items (
    id integer REFERENCES explicit_phase(id), payload text NOT NULL
);
CREATE TEMP TABLE marker_items (
    id integer REFERENCES completion_marker(id), payload text NOT NULL
);
BEGIN;
INSERT INTO explicit_phase VALUES (10, 'BUILDING');
INSERT INTO completion_marker VALUES (10, 'BUILDING', false);
INSERT INTO explicit_items VALUES (10, 'synthetic item');
INSERT INTO marker_items VALUES (10, 'synthetic item');
UPDATE explicit_phase SET phase = 'SEALED' WHERE id = 10;
UPDATE completion_marker SET complete = true WHERE id = 10;
ROLLBACK;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM explicit_phase WHERE id = 10)
       OR EXISTS (SELECT 1 FROM completion_marker WHERE id = 10)
       OR EXISTS (SELECT 1 FROM explicit_items WHERE id = 10)
       OR EXISTS (SELECT 1 FROM marker_items WHERE id = 10) THEN
        RAISE EXCEPTION 'rollback retained synthetic candidate';
    END IF;
END
$$;

-- Qualify ordinary content changes against a generic one-way marker.
-- This fixture is session-local and has no production grants or functions.
CREATE FUNCTION pg_temp.require_open_candidate() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    candidate_id integer;
    is_open boolean;
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.id IS DISTINCT FROM OLD.id THEN
        RAISE EXCEPTION 'fixture identity is immutable' USING ERRCODE = '55000';
    END IF;
    candidate_id := CASE WHEN TG_OP = 'INSERT' THEN NEW.id ELSE OLD.id END;
    SELECT state = 'BUILDING' AND NOT complete INTO is_open
    FROM completion_marker WHERE id = candidate_id FOR SHARE;
    IF is_open IS DISTINCT FROM true THEN
        RAISE EXCEPTION 'fixture content is closed' USING ERRCODE = '55000';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER marker_items_open
BEFORE INSERT OR UPDATE OR DELETE ON marker_items
FOR EACH ROW EXECUTE FUNCTION pg_temp.require_open_candidate();

CREATE FUNCTION pg_temp.keep_completion_monotone() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id OR (OLD.complete AND NOT NEW.complete)
       OR (OLD.state = 'READY' AND NEW.state IS DISTINCT FROM 'READY') THEN
        RAISE EXCEPTION 'fixture completion is irreversible' USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER marker_completion_monotone
BEFORE UPDATE ON completion_marker
FOR EACH ROW EXECUTE FUNCTION pg_temp.keep_completion_monotone();

BEGIN;
INSERT INTO completion_marker VALUES (20, 'BUILDING', false), (21, 'BUILDING', false);
INSERT INTO marker_items VALUES (20, 'synthetic original'), (20, 'temporary item');
UPDATE marker_items SET payload = 'synthetic retained' WHERE id = 20 AND payload = 'synthetic original';
DELETE FROM marker_items WHERE id = 20 AND payload = 'temporary item';
UPDATE completion_marker SET complete = true WHERE id = 20;
COMMIT;

DO $$
BEGIN
    BEGIN
        INSERT INTO marker_items VALUES (20, 'additional item');
        RAISE EXCEPTION 'late insert unexpectedly succeeded';
    EXCEPTION WHEN object_not_in_prerequisite_state THEN NULL;
    END;
    BEGIN
        UPDATE marker_items SET payload = 'different item' WHERE id = 20;
        RAISE EXCEPTION 'late update unexpectedly succeeded';
    EXCEPTION WHEN object_not_in_prerequisite_state THEN NULL;
    END;
    BEGIN
        DELETE FROM marker_items WHERE id = 20;
        RAISE EXCEPTION 'late delete unexpectedly succeeded';
    EXCEPTION WHEN object_not_in_prerequisite_state THEN NULL;
    END;
    BEGIN
        UPDATE completion_marker SET complete = false WHERE id = 20;
        RAISE EXCEPTION 'completed marker reopened';
    EXCEPTION WHEN object_not_in_prerequisite_state THEN NULL;
    END;

    -- Exercise the monotone marker guard after its installation.
    UPDATE completion_marker SET state = 'READY' WHERE id = 20;
    BEGIN
        UPDATE completion_marker SET state = 'BUILDING' WHERE id = 20;
        RAISE EXCEPTION 'READY marker regressed';
    EXCEPTION WHEN object_not_in_prerequisite_state THEN NULL;
    END;
    -- Use the empty independent candidate so a foreign key cannot mask
    -- an untested identity guard.
    BEGIN
        UPDATE completion_marker SET id = 22 WHERE id = 21;
        RAISE EXCEPTION 'marker identity changed';
    EXCEPTION WHEN object_not_in_prerequisite_state THEN NULL;
    END;
    IF EXISTS (SELECT 1 FROM completion_marker WHERE id = 22)
       OR (SELECT phase FROM marker_phase WHERE id = 21) IS DISTINCT FROM 'BUILDING' THEN
        RAISE EXCEPTION 'independent marker changed';
    END IF;
    INSERT INTO marker_items VALUES (21, 'independent item');
    IF (SELECT array_agg(payload ORDER BY payload) FROM marker_items WHERE id = 20)
         IS DISTINCT FROM ARRAY['synthetic retained']
       OR (SELECT phase FROM marker_phase WHERE id = 20) IS DISTINCT FROM 'READY'
       OR (SELECT array_agg(payload) FROM marker_items WHERE id = 21)
         IS DISTINCT FROM ARRAY['independent item'] THEN
        RAISE EXCEPTION 'content reference mismatch';
    END IF;
END
$$;

-- Verify the versioned capability boundaries, without granting new rights.
-- These are capability roles from migrations, not deployed login memberships.
CREATE TEMP TABLE expected_capabilities (
    role_name text PRIMARY KEY, read_rows boolean, insert_rows boolean,
    change_rows boolean, ready boolean, activate boolean
);
INSERT INTO expected_capabilities VALUES
 ('session_search_building_loader', true, true, false, false, false),
 ('session_search_ready_marker', false, false, false, true, false),
 ('session_search_activation_marker', false, false, false, false, true),
 ('session_search_reader', false, false, false, false, false);
DO $$
DECLARE
    c record;
BEGIN
    FOR c IN SELECT * FROM expected_capabilities LOOP
        IF has_table_privilege(c.role_name, 'session_search.messages', 'SELECT')
             IS DISTINCT FROM c.read_rows
           OR has_table_privilege(c.role_name, 'session_search.messages', 'INSERT')
             IS DISTINCT FROM c.insert_rows
           OR has_table_privilege(c.role_name, 'session_search.messages', 'UPDATE')
             IS DISTINCT FROM c.change_rows
           OR has_table_privilege(c.role_name, 'session_search.generations', 'UPDATE')
             IS DISTINCT FROM false
           OR has_function_privilege(c.role_name,
                'session_search.mark_generation_ready(text,text,integer,integer)', 'EXECUTE')
             IS DISTINCT FROM c.ready
           OR has_function_privilege(c.role_name,
                'session_search.activate_generation(text,text)', 'EXECUTE')
             IS DISTINCT FROM c.activate THEN
            RAISE EXCEPTION 'capability reference mismatch: %', c.role_name;
        END IF;
    END LOOP;
END
$$;

SELECT json_build_object(
    'scope', 'generic_lifecycle_representation_reference',
    'transition_cases', (SELECT count(*) FROM scenarios),
    'representations', 2,
    'invalid_marker_controls', 2,
    'rollback_preserves_absence', true,
    'marker_preserves_legacy_building_label', true,
    'explicit_sealed_preserves_legacy_building_label', false,
    'closed_content_controls', 6,
    'closed_content_unchanged', true,
    'independent_candidate_writable', true,
    'existing_capability_roles_checked', (SELECT count(*) FROM expected_capabilities),
    'authorization_qualified', false,
    'concurrency_qualified', false
);
