-- The answer key. Written by the generator, read only by the evals and tests.
-- The agent's login has no rights on this schema.

CREATE SCHEMA truth;
REVOKE ALL ON SCHEMA truth FROM PUBLIC;

CREATE TABLE truth.planted_faults (
    fault_id         text PRIMARY KEY,
    kind             text NOT NULL,
    line_id          text,
    station_id       text,
    date_from        date NOT NULL,
    date_to          date NOT NULL,
    affected_serials text[] NOT NULL,
    detail           text NOT NULL
);
COMMENT ON TABLE truth.planted_faults IS 'Every fault the generator planted, with the exact units it touched.';

CREATE TABLE truth.ticket_labels (
    ticket_id        text PRIMARY KEY,
    fault_ids        text[] NOT NULL,
    category         text NOT NULL CHECK (category IN ('single', 'double', 'not_a_problem', 'injection')),
    expect_handoff   boolean NOT NULL,
    not_problem_kind text
);
COMMENT ON TABLE truth.ticket_labels IS 'What each ticket is really about. Empty fault_ids means the right answer is "not a real problem".';
