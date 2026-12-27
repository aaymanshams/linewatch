# Station clock is wrong

Draft written by the investigator from its own finished investigations. A person should review it before it is used.

## In plain words

The clock on one test station was wrong, so its test times are wrong. The tests are fine.

## How it gets reported

- T012: "impossible timestamps"

## Where it was seen

- 1 ticket traces to "station clock is wrong" in Chennai at 2 stations, 4,946 units, 2026-11-23 to 2026-11-29.

## How to confirm it

Affected units are units whose test time at the station is before their assembly time. Find the place first:

```sql
SELECT u.line_id AS line_id, e.station_id AS station_id,
       min(u.build_date) AS date_from, max(u.build_date) AS date_to, count(DISTINCT serial) AS units
FROM station_events e
JOIN (SELECT unit_id, model, line_id, assembled_at, build_date FROM units) u USING (unit_id) WHERE e.event_time < u.assembled_at AND u.build_date BETWEEN '2026-11-16' AND '2026-12-16'
GROUP BY 1, 2 ORDER BY units DESC
```

What this showed in one investigation:

- C12632900879: the unit's own record shows this problem
- Station clock is wrong: 2872 units, CHN-L1:display_test, 2026-11-23 to 2026-11-25
- Log of CHN-L1:display_test at 2026-11-23T00:36:00Z: sync failed, last known offset -3600s

## Fix

Restore time sync on the station, then correct the stored test times using received_at.

Owner: devops sre. Needs a person, because stored data changes.
