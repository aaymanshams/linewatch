# Measured values stored in the wrong unit

Draft written by the investigator from its own finished investigations. A person should review it before it is used.

## In plain words

A station reported millivolts where volts were expected. The units themselves are fine.

## How it gets reported

- T022: "Cpk alert on supply voltage"
- T025: "chart axis goes to 5000"
- T045: "two questions"

## Where it was seen

- 3 tickets trace to "measured values stored in the wrong unit" in Chennai, 1,536 units, 2026-11-28 to 2026-11-29.

## How to confirm it

Affected units are units whose measured value was stored in the wrong unit. Find the place first:

```sql
SELECT u.line_id AS line_id, e.station_id AS station_id,
       min(u.build_date) AS date_from, max(u.build_date) AS date_to, count(DISTINCT serial) AS units
FROM station_events e
JOIN (SELECT unit_id, model, line_id, assembled_at, build_date FROM units) u USING (unit_id) WHERE e.measured_value > 10 * e.upper_limit AND u.build_date BETWEEN '2026-11-16' AND '2026-12-16'
GROUP BY 1, 2 ORDER BY units DESC
```

What this showed in one investigation:

- Measured values stored in the wrong unit: 1536 units, CHN-L1:board_test, 2026-11-28 to 2026-11-29
- Log of CHN-L1:board_test at 2026-11-28T00:22:00Z: driver 3.2 loaded, output scale=milli

## Fix

Fix the scale setting in the meter driver, then divide the stored values by 1000.

Owner: data engineering. Needs a person, because stored data changes.
