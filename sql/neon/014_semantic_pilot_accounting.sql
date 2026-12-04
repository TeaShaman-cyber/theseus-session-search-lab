-- Candidate only: apply in the explicitly selected private feedback DB.
CREATE SCHEMA IF NOT EXISTS session_feedback;
REVOKE ALL ON SCHEMA session_feedback FROM PUBLIC;
CREATE TABLE IF NOT EXISTS session_feedback.semantic_requests_v1 (
    request_ref text PRIMARY KEY CHECK (request_ref ~ '^[0-9a-f]{32}$'),
    admitted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    terminal_at timestamptz,
    status text NOT NULL CHECK (status IN ('ADMITTED', 'FOUND', 'NO_SIGNAL', 'TRUNCATED', 'FAILED')),
    CHECK ((status = 'ADMITTED') = (terminal_at IS NULL)),
    CHECK (terminal_at IS NULL OR terminal_at >= admitted_at)
);
REVOKE ALL ON TABLE session_feedback.semantic_requests_v1 FROM PUBLIC;
