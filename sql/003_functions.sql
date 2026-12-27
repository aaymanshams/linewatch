-- SQL jobs. Each is a plain function so it can be run by the scheduler, a test, or by hand.

-- ---------------------------------------------------------------- masking
-- One row holding a regular expression that matches any operator name.
CREATE TABLE core.pii_name_pattern (
    only_row boolean PRIMARY KEY DEFAULT true CHECK (only_row),
    pattern  text NOT NULL
);

CREATE FUNCTION core.refresh_pii_name_pattern() RETURNS void LANGUAGE sql AS $$
    INSERT INTO core.pii_name_pattern (pattern)
    SELECT '\m(' || string_agg(full_name, '|' ORDER BY full_name) || ')\M' FROM core.operators
    HAVING count(*) > 0
    ON CONFLICT (only_row) DO UPDATE SET pattern = excluded.pattern;
$$;

-- STRICT: returns NULL straight away for NULL input, so it is cheap on mostly empty columns.
-- SECURITY DEFINER: lets the agent's views mask names without the agent seeing the name list.
CREATE FUNCTION core.mask_pii(txt text) RETURNS text
LANGUAGE sql STABLE STRICT SECURITY DEFINER SET search_path = core, pg_temp AS $$
    SELECT regexp_replace(
             regexp_replace(
               regexp_replace(txt, '[[:alnum:]._%+-]+@[[:alnum:].-]+\.[[:alpha:]]{2,}', '[email]', 'g'),
               '\mKE-[0-9]{5}\M', '[employee]', 'g'),
             coalesce((SELECT pattern FROM core.pii_name_pattern), '$^'), '[name]', 'gi');
$$;

-- ---------------------------------------------------------------- daily yield
CREATE FUNCTION core.refresh_daily_yield() RETURNS int LANGUAGE plpgsql AS $$
DECLARE
    refreshed int;
BEGIN
    WITH todo AS (
        DELETE FROM core.yield_refresh_queue RETURNING station_id, event_date
    ), day_bounds AS (
        SELECT t.station_id, t.event_date,
               t.event_date::timestamp AT TIME ZONE f.timezone       AS day_start,
               (t.event_date + 1)::timestamp AT TIME ZONE f.timezone AS day_end
        FROM todo t
        JOIN core.stations s USING (station_id)
        JOIN core.lines l USING (line_id)
        JOIN core.factories f USING (factory_id)
    )
    INSERT INTO core.daily_yield (station_id, event_date, units_tested, first_pass, late_events)
    SELECT d.station_id, d.event_date,
           count(*) FILTER (WHERE e.attempt = 1),
           count(*) FILTER (WHERE e.attempt = 1 AND e.result = 'pass'),
           count(*) FILTER (WHERE e.is_late)
    FROM day_bounds d
    JOIN core.station_events e
      ON e.station_id = d.station_id AND e.event_time >= d.day_start AND e.event_time < d.day_end
    GROUP BY 1, 2
    ON CONFLICT (station_id, event_date) DO UPDATE
        SET units_tested = excluded.units_tested,
            first_pass   = excluded.first_pass,
            late_events  = excluded.late_events;
    GET DIAGNOSTICS refreshed = ROW_COUNT;
    RETURN refreshed;
END $$;

-- ---------------------------------------------------------------- data quality
CREATE FUNCTION core.refresh_data_quality(day_from date, day_to date) RETURNS int LANGUAGE plpgsql AS $$
DECLARE
    refreshed int;
BEGIN
    INSERT INTO core.data_quality_daily
        (line_id, build_date, units, completeness, uniqueness, timeliness, validity)
    WITH u AS (
        SELECT * FROM core.units WHERE build_date BETWEEN day_from AND day_to
    ), dup_serial AS (
        SELECT serial FROM core.units GROUP BY serial HAVING count(*) > 1
    ), dup_credential AS (
        SELECT value FROM core.network_credentials GROUP BY value HAVING count(*) > 1
    ), per_unit AS (
        -- One row per unit: which steps it has, and whether any event looks wrong.
        SELECT u.unit_id,
               count(DISTINCT s.step_no) FILTER (WHERE s.step_no < 6) AS steps_before_packing,
               bool_or(s.step_no = 6)                                 AS packed,
               count(*)                                               AS events,
               count(*) FILTER (WHERE e.is_late)                      AS late,
               bool_or(e.event_time < u.assembled_at)                 AS time_impossible,
               bool_or(e.measured_value > 10 * e.upper_limit)         AS value_impossible
        FROM u
        JOIN core.station_events e USING (unit_id)
        JOIN core.stations s USING (station_id)
        GROUP BY u.unit_id
    )
    SELECT u.line_id, u.build_date, count(*),
           100.0 * avg((NOT (p.packed AND p.steps_before_packing < 5))::int),
           100.0 * avg((ds.serial IS NULL AND dc.value IS NULL)::int),
           100.0 * (1 - sum(p.late)::numeric / sum(p.events)),
           100.0 * avg((NOT p.time_impossible AND NOT coalesce(p.value_impossible, false))::int)
    FROM u
    JOIN per_unit p USING (unit_id)
    JOIN core.network_credentials c USING (unit_id)
    LEFT JOIN dup_serial ds ON ds.serial = u.serial
    LEFT JOIN dup_credential dc ON dc.value = c.value
    GROUP BY 1, 2
    ON CONFLICT (line_id, build_date) DO UPDATE
        SET units = excluded.units, completeness = excluded.completeness,
            uniqueness = excluded.uniqueness, timeliness = excluded.timeliness,
            validity = excluded.validity;
    GET DIAGNOSTICS refreshed = ROW_COUNT;
    RETURN refreshed;
END $$;

-- ---------------------------------------------------------------- GDPR
CREATE FUNCTION core.anonymise_old_logins(keep_days int, as_of timestamptz) RETURNS int LANGUAGE plpgsql AS $$
DECLARE
    changed int;
BEGIN
    IF keep_days < 1 THEN
        RAISE EXCEPTION 'keep_days must be at least 1, got %', keep_days;
    END IF;
    -- The row stays, so station usage can still be counted. The link to a person goes.
    UPDATE core.operator_logins
       SET operator_id = NULL, anonymised_at = as_of
     WHERE operator_id IS NOT NULL
       AND login_at < as_of - make_interval(days => keep_days);
    GET DIAGNOSTICS changed = ROW_COUNT;
    RETURN changed;
END $$;

-- Finds personal data in station notes. With apply_mask it also replaces it in place.
CREATE FUNCTION core.scan_notes_for_pii(apply_mask boolean, as_of timestamptz) RETURNS int LANGUAGE plpgsql AS $$
DECLARE
    found int;
BEGIN
    INSERT INTO core.privacy_findings (event_id, column_name, finding, data_region, found_at, masked)
    SELECT e.event_id, 'station_events.notes', k.finding,
           CASE WHEN f.is_eu THEN 'EU' ELSE 'non-EU' END, as_of, apply_mask
    FROM core.station_events e
    JOIN core.stations s USING (station_id)
    JOIN core.lines l USING (line_id)
    JOIN core.factories f USING (factory_id)
    CROSS JOIN LATERAL (SELECT core.mask_pii(e.notes) AS masked_notes) m
    CROSS JOIN LATERAL (VALUES ('email', '[email]'), ('name', '[name]'), ('employee_no', '[employee]')) k(finding, token)
    WHERE e.notes IS NOT NULL
      AND m.masked_notes IS DISTINCT FROM e.notes
      AND position(k.token IN m.masked_notes) > 0
    ON CONFLICT (event_id, column_name, finding) DO UPDATE SET masked = excluded.masked OR privacy_findings.masked;
    GET DIAGNOSTICS found = ROW_COUNT;

    IF apply_mask THEN
        UPDATE core.station_events SET notes = core.mask_pii(notes)
         WHERE notes IS NOT NULL AND core.mask_pii(notes) IS DISTINCT FROM notes;
    END IF;
    RETURN found;
END $$;
