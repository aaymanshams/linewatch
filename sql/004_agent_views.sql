-- What the agent may see: views in schema "ro", with personal data masked or left out.
-- The login lw_agent gets SELECT on these views and nothing else.

CREATE SCHEMA ro;
-- Text similarity for similar_tickets. In "ro" because the agent cannot use other schemas.
CREATE EXTENSION pg_trgm SCHEMA ro;

CREATE VIEW ro.factories AS SELECT * FROM core.factories;
CREATE VIEW ro.lines AS SELECT * FROM core.lines;
CREATE VIEW ro.stations AS SELECT * FROM core.stations;
CREATE VIEW ro.approved_limits AS SELECT * FROM core.approved_limits;
CREATE VIEW ro.software_releases AS SELECT * FROM core.software_releases;
CREATE VIEW ro.maintenance_windows AS SELECT * FROM core.maintenance_windows;
CREATE VIEW ro.units AS SELECT * FROM core.units;
CREATE VIEW ro.network_credentials AS SELECT * FROM core.network_credentials;
CREATE VIEW ro.activations AS SELECT * FROM core.activations;
CREATE VIEW ro.daily_yield AS SELECT * FROM core.daily_yield;
CREATE VIEW ro.data_quality_daily AS SELECT * FROM core.data_quality_daily;

CREATE VIEW ro.station_events AS
SELECT event_id, unit_id, serial, station_id, attempt, event_time, received_at, result,
       measured_value, unit_of_measure, lower_limit, upper_limit, software_build,
       core.mask_pii(notes) AS notes, is_late
FROM core.station_events;

-- No operators view at all: an investigation never needs to know who a person is.
CREATE VIEW ro.operator_logins AS
SELECT login_id, station_id, login_at, logout_at, data_region,
       (operator_id IS NULL) AS is_anonymised
FROM core.operator_logins;

CREATE VIEW ro.tickets AS
SELECT ticket_id, created_at, reporter_role, factory_id,
       core.mask_pii(subject) AS subject, core.mask_pii(body) AS body, status, priority
FROM core.tickets;

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'lw_agent') THEN
        CREATE ROLE lw_agent LOGIN PASSWORD 'lw_agent' CONNECTION LIMIT 20;
    END IF;
    -- New databases let everyone create temporary tables. The agent should not.
    EXECUTE format('REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC', current_database());
END $$;

ALTER ROLE lw_agent SET default_transaction_read_only = on;
ALTER ROLE lw_agent SET search_path = ro;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON SCHEMA core FROM PUBLIC;
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA core FROM PUBLIC;
GRANT USAGE ON SCHEMA ro TO lw_agent;
GRANT SELECT ON ALL TABLES IN SCHEMA ro TO lw_agent;
-- The masked views call this one function on the agent's behalf.
GRANT USAGE ON SCHEMA core TO lw_agent;
GRANT EXECUTE ON FUNCTION core.mask_pii(text) TO lw_agent;
