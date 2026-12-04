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

SELECT json_build_object(
    'scope', 'generic_lifecycle_representation_reference',
    'transition_cases', (SELECT count(*) FROM scenarios),
    'representations', 2,
    'invalid_marker_controls', 2,
    'rollback_preserves_absence', true,
    'marker_preserves_legacy_building_label', true,
    'explicit_sealed_preserves_legacy_building_label', false,
    'authorization_qualified', false,
    'concurrency_qualified', false
);
