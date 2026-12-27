# Activated units with no factory record

Draft written by the investigator from its own finished investigations. A person should review it before it is used.

## In plain words

Some devices were switched on by customers but the factory has no record of making them.

## How it gets reported

- T036: "orphans in the activation feed"
- T040: "two questions"
- T056: "Cannot open repair case"
- T059: "No build date for this device"

## Where it was seen

- 4 tickets trace to "activated units with no factory record" with no factory on record, 40 units, 2026-11-29 to 2026-12-03.

## How to confirm it

Affected units are activated serials with no factory record. Find the place first:

```sql
SELECT NULL::text AS line_id, NULL::text AS station_id,
       min(a.activated_at::date) AS date_from, max(a.activated_at::date) AS date_to, count(DISTINCT serial) AS units
FROM activations a WHERE NOT EXISTS (SELECT 1 FROM units u WHERE u.serial = a.serial) AND a.activated_at::date BETWEEN '2026-11-16' AND '2026-12-16'
GROUP BY 1, 2 ORDER BY units DESC
```

What this showed in one investigation:

- Activated units with no factory record: 40 units, no factory line on record, 2026-11-29 to 2026-12-03

## Fix

Check the serials with the factory, then either add the missing records or block the serials.

Owner: data engineering. Needs a person, because stored data changes.
