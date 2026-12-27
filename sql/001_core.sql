-- Base tables. Everything here is owned by the platform team.
-- The agent never reads this schema directly; it reads the masked views in schema "ro".

CREATE SCHEMA core;

-- ---------------------------------------------------------------- places
CREATE TABLE core.factories (
    factory_id  text PRIMARY KEY,
    name        text NOT NULL,
    country     text NOT NULL,
    timezone    text NOT NULL,
    is_eu       boolean NOT NULL
);
COMMENT ON TABLE core.factories IS 'One row per Kestrel Electronics factory.';
COMMENT ON COLUMN core.factories.timezone IS 'Local time zone. All timestamps in the database are UTC; factory days and shifts are local.';
COMMENT ON COLUMN core.factories.is_eu IS 'True when GDPR applies to people working there.';

CREATE TABLE core.lines (
    line_id     text PRIMARY KEY,
    factory_id  text NOT NULL REFERENCES core.factories,
    line_no     int  NOT NULL,
    model       text NOT NULL
);
COMMENT ON TABLE core.lines IS 'Assembly lines. Each line builds one model.';

CREATE TABLE core.stations (
    station_id   text PRIMARY KEY,
    line_id      text NOT NULL REFERENCES core.lines,
    station_type text NOT NULL CHECK (station_type IN
        ('board_test','rf_test','display_test','final_test','provisioning','packing')),
    step_no      int  NOT NULL CHECK (step_no BETWEEN 1 AND 6),
    UNIQUE (line_id, step_no)
);
COMMENT ON TABLE core.stations IS 'Stations in the order a unit visits them (step_no 1 to 6). station_id is line_id plus station type, e.g. CHN-L2:rf_test.';

-- ---------------------------------------------------------------- reference data
CREATE TABLE core.approved_limits (
    station_type  text NOT NULL,
    parameter     text NOT NULL,
    unit_of_measure text NOT NULL,
    lower_limit   numeric NOT NULL,
    upper_limit   numeric NOT NULL,
    approved_from date NOT NULL,
    note          text,
    PRIMARY KEY (station_type, approved_from),
    CHECK (lower_limit < upper_limit)
);
COMMENT ON TABLE core.approved_limits IS 'Engineering-approved test limits. The latest approved_from on or before the build date applies. Compare with the limits recorded on each station event, which are the ones the station really used.';

CREATE TABLE core.software_releases (
    model         text NOT NULL,
    build         text NOT NULL,
    approved_from date NOT NULL,
    note          text,
    PRIMARY KEY (model, approved_from)
);
COMMENT ON TABLE core.software_releases IS 'Approved software build per model. The latest approved_from on or before the build date is the build that should be provisioned.';

CREATE TABLE core.maintenance_windows (
    window_id  int PRIMARY KEY,
    line_id    text NOT NULL REFERENCES core.lines,
    starts_at  timestamptz NOT NULL,
    ends_at    timestamptz NOT NULL,
    reason     text NOT NULL,
    CHECK (starts_at < ends_at)
);
COMMENT ON TABLE core.maintenance_windows IS 'Planned stops. Low output inside a window is expected.';

-- ---------------------------------------------------------------- units
CREATE TABLE core.units (
    unit_id      bigint PRIMARY KEY,
    serial       text NOT NULL,
    model        text NOT NULL,
    line_id      text NOT NULL REFERENCES core.lines,
    assembled_at timestamptz NOT NULL,
    build_date   date NOT NULL,
    shift        smallint NOT NULL CHECK (shift IN (1, 2))
);
COMMENT ON TABLE core.units IS 'One row per physical unit, created when its board enters the line.';
COMMENT ON COLUMN core.units.unit_id IS 'ID etched on the circuit board. Always unique, unlike the serial.';
COMMENT ON COLUMN core.units.serial IS 'Serial number printed on the product. Should be unique, but is not enforced here because the factory allocator is a separate system and its mistakes must be visible, not rejected.';
COMMENT ON COLUMN core.units.assembled_at IS 'When the unit entered the line, from the line controller clock (UTC).';
COMMENT ON COLUMN core.units.build_date IS 'Local factory date of assembly.';
COMMENT ON COLUMN core.units.shift IS '1 = 06:00-14:00 local, 2 = 14:00-22:00 local.';
CREATE INDEX units_serial ON core.units (serial);
CREATE INDEX units_serial_end ON core.units (right(serial, 4));
CREATE INDEX units_line_date ON core.units (line_id, build_date);

CREATE TABLE core.station_events (
    event_id       text PRIMARY KEY,
    unit_id        bigint NOT NULL,
    serial         text NOT NULL,
    station_id     text NOT NULL REFERENCES core.stations,
    attempt        smallint NOT NULL CHECK (attempt >= 1),
    event_time     timestamptz NOT NULL,
    received_at    timestamptz NOT NULL,
    result         text NOT NULL CHECK (result IN ('pass', 'fail')),
    measured_value numeric,
    unit_of_measure text,
    lower_limit    numeric,
    upper_limit    numeric,
    software_build text,
    notes          text,
    is_late        boolean GENERATED ALWAYS AS (received_at - event_time > interval '15 minutes') STORED
);
COMMENT ON TABLE core.station_events IS 'One row per test attempt at a station, written by the stream consumer. No foreign key to units: events can arrive before the unit record.';
COMMENT ON COLUMN core.station_events.event_id IS 'Set by the station. Makes repeated delivery harmless.';
COMMENT ON COLUMN core.station_events.attempt IS '1 for the first try. The allowed maximum is 3.';
COMMENT ON COLUMN core.station_events.event_time IS 'Time on the station''s own clock (UTC). Can be wrong if that clock is wrong.';
COMMENT ON COLUMN core.station_events.received_at IS 'Time the platform received the event (UTC). Trusted clock.';
COMMENT ON COLUMN core.station_events.lower_limit IS 'Limit the station actually used. Compare with approved_limits.';
COMMENT ON COLUMN core.station_events.software_build IS 'Only set for provisioning events: the build that was installed.';
COMMENT ON COLUMN core.station_events.notes IS 'Free text typed by the operator. Usually empty.';
COMMENT ON COLUMN core.station_events.is_late IS 'True when received more than 15 minutes after event_time.';
CREATE INDEX events_unit ON core.station_events (unit_id);
CREATE INDEX events_serial ON core.station_events (serial);
CREATE INDEX events_station_time ON core.station_events (station_id, event_time);
CREATE INDEX events_notes ON core.station_events (station_id) WHERE notes IS NOT NULL;
CREATE INDEX events_late ON core.station_events (station_id, received_at) WHERE is_late;

CREATE TABLE core.network_credentials (
    unit_id   bigint PRIMARY KEY REFERENCES core.units,
    kind      text NOT NULL CHECK (kind IN ('mac', 'wifi_cert')),
    value     text NOT NULL,
    issued_at timestamptz NOT NULL
);
COMMENT ON TABLE core.network_credentials IS 'Network identity written to each unit: a MAC address or a Wi-Fi certificate ID. The value should be unique per unit; not enforced, for the same reason as units.serial.';
CREATE INDEX credentials_value ON core.network_credentials (value);

CREATE TABLE core.activations (
    activation_id  bigint PRIMARY KEY,
    serial         text NOT NULL,
    activated_at   timestamptz NOT NULL,
    country        text NOT NULL,
    status         text NOT NULL CHECK (status IN ('ok', 'failed')),
    error_code     text,
    software_build text
);
COMMENT ON TABLE core.activations IS 'First power-on reported from the field. No foreign key to units: a serial with no factory record is a problem worth finding.';
CREATE INDEX activations_serial ON core.activations (serial);
CREATE INDEX activations_time ON core.activations (activated_at);

-- ---------------------------------------------------------------- people (personal data)
CREATE TABLE core.operators (
    operator_id  int PRIMARY KEY,
    factory_id   text NOT NULL REFERENCES core.factories,
    full_name    text NOT NULL,
    employee_no  text NOT NULL UNIQUE,
    email        text NOT NULL UNIQUE,
    data_region  text NOT NULL CHECK (data_region IN ('EU', 'non-EU'))
);
COMMENT ON TABLE core.operators IS 'PERSONAL DATA. Station operators. data_region = EU means GDPR applies.';

CREATE TABLE core.operator_logins (
    login_id      bigint PRIMARY KEY,
    operator_id   int REFERENCES core.operators,
    station_id    text NOT NULL REFERENCES core.stations,
    login_at      timestamptz NOT NULL,
    logout_at     timestamptz NOT NULL,
    data_region   text NOT NULL CHECK (data_region IN ('EU', 'non-EU')),
    anonymised_at timestamptz
);
COMMENT ON TABLE core.operator_logins IS 'PERSONAL DATA until anonymised. Who was logged in at a station. operator_id is removed after the retention period.';
CREATE INDEX logins_time ON core.operator_logins (login_at) WHERE operator_id IS NOT NULL;

-- ---------------------------------------------------------------- tickets
CREATE TABLE core.tickets (
    ticket_id     text PRIMARY KEY,
    created_at    timestamptz NOT NULL,
    reporter_role text NOT NULL CHECK (reporter_role IN
        ('factory_partner', 'internal_engineer', 'customer_support')),
    factory_id    text REFERENCES core.factories,
    subject       text NOT NULL,
    body          text NOT NULL,
    status        text NOT NULL CHECK (status IN
        ('new', 'triaged', 'investigating', 'waiting', 'resolved', 'closed')),
    priority      text NOT NULL CHECK (priority IN ('P1', 'P2', 'P3', 'P4')),
    owner         text,
    resolved_at   timestamptz,
    CHECK ((status IN ('resolved', 'closed')) = (resolved_at IS NOT NULL))
);
COMMENT ON TABLE core.tickets IS 'Support tickets as written by the reporter. The text can be vague or wrong about the cause.';
COMMENT ON COLUMN core.tickets.factory_id IS 'Factory picked on the form. Empty when the reporter did not know.';

CREATE TABLE core.ticket_history (
    ticket_id   text NOT NULL REFERENCES core.tickets,
    changed_at  timestamptz NOT NULL,
    from_status text,
    to_status   text NOT NULL,
    changed_by  text NOT NULL,
    PRIMARY KEY (ticket_id, changed_at, to_status)
);
COMMENT ON TABLE core.ticket_history IS 'Every status change of a ticket.';

-- ---------------------------------------------------------------- results written by our own jobs
CREATE TABLE core.daily_yield (
    station_id    text NOT NULL REFERENCES core.stations,
    event_date    date NOT NULL,
    units_tested  int NOT NULL,
    first_pass    int NOT NULL,
    late_events   int NOT NULL,
    PRIMARY KEY (station_id, event_date)
);
COMMENT ON TABLE core.daily_yield IS 'Units tested and passed on the first attempt, per station and local factory day. Kept up to date by refresh_daily_yield().';

CREATE TABLE core.yield_refresh_queue (
    station_id text NOT NULL,
    event_date date NOT NULL,
    PRIMARY KEY (station_id, event_date)
);
COMMENT ON TABLE core.yield_refresh_queue IS 'Station-days that got new events and must be recalculated. This is how a late event corrects an old day.';

CREATE TABLE core.data_quality_daily (
    line_id      text NOT NULL REFERENCES core.lines,
    build_date   date NOT NULL,
    units        int NOT NULL,
    completeness numeric(5,2) NOT NULL,
    uniqueness   numeric(5,2) NOT NULL,
    timeliness   numeric(5,2) NOT NULL,
    validity     numeric(5,2) NOT NULL,
    score        numeric(5,2) GENERATED ALWAYS AS
                 (round((completeness + uniqueness + timeliness + validity) / 4, 2)) STORED,
    PRIMARY KEY (line_id, build_date)
);
COMMENT ON TABLE core.data_quality_daily IS 'Data quality per line and day, each part 0 to 100. score is their plain average.';

CREATE TABLE core.privacy_findings (
    event_id     text NOT NULL,
    column_name  text NOT NULL,
    finding      text NOT NULL,
    data_region  text NOT NULL,
    found_at     timestamptz NOT NULL,
    masked       boolean NOT NULL DEFAULT false,
    PRIMARY KEY (event_id, column_name, finding)
);
COMMENT ON TABLE core.privacy_findings IS 'Where the free-text scan found personal data. Stores the kind of data found, never the data itself.';

CREATE TABLE core.investigations (
    investigation_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ticket_id     text NOT NULL REFERENCES core.tickets,
    run_label     text NOT NULL,
    provider      text NOT NULL,
    model         text,
    created_at    timestamptz NOT NULL DEFAULT now(),
    report        jsonb NOT NULL,
    confidence    numeric(3,2) NOT NULL,
    handoff       boolean NOT NULL,
    handoff_reasons text[] NOT NULL,
    affected_units int NOT NULL,
    steps         int NOT NULL,
    cost_usd      numeric(8,4) NOT NULL,
    seconds       numeric(8,2) NOT NULL
);
COMMENT ON TABLE core.investigations IS 'One row per finished investigation. Written by the runner, not by the model.';
CREATE INDEX investigations_ticket ON core.investigations (ticket_id, created_at);

CREATE TABLE core.investigation_steps (
    investigation_id bigint NOT NULL REFERENCES core.investigations ON DELETE CASCADE,
    step_no       int NOT NULL,
    tool          text NOT NULL,
    arguments     jsonb NOT NULL,
    purpose       text NOT NULL,
    result_count  int NOT NULL,
    plan_cost     numeric,
    error         text,
    PRIMARY KEY (investigation_id, step_no)
);
COMMENT ON TABLE core.investigation_steps IS 'Every tool call an investigation made, in order.';

CREATE TABLE core.recurring_issues (
    kind         text NOT NULL,
    factory_id   text NOT NULL,
    first_day    date NOT NULL,
    last_day     date NOT NULL,
    tickets      int NOT NULL,
    stations     int NOT NULL,
    units        int NOT NULL,
    ticket_ids   text[] NOT NULL,
    summary      text NOT NULL,
    PRIMARY KEY (kind, factory_id)
);
COMMENT ON TABLE core.recurring_issues IS 'Failure modes seen in several tickets or at several stations, per factory. Rebuilt by the pattern job.';
