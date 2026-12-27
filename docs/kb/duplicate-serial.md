# Same serial number given to two units

Draft written by the investigator from its own finished investigations. A person should review it before it is used.

## In plain words

Some serial numbers were printed on two different products.

## How it gets reported

- T006: "label printer giving repeats?"
- T017: "Registration rejected"

## Where it was seen

- 2 tickets trace to "same serial number given to two units" in Brno, 50 units, 2026-11-22 to 2026-11-22.

## How to confirm it

Affected units are every serial given to more than one unit. Find the place first:

```sql
SELECT u.line_id AS line_id, u.line_id || ':board_test' AS station_id,
       min(u.build_date) AS date_from, max(u.build_date) AS date_to, count(DISTINCT serial) AS units
FROM units u WHERE serial IN (SELECT serial FROM units GROUP BY serial HAVING count(*) > 1) AND u.build_date BETWEEN '2026-11-16' AND '2026-12-16'
GROUP BY 1, 2 ORDER BY units DESC
```

What this showed in one investigation:

- B12632600185: the unit's own record shows this problem
- Same serial number given to two units: 50 units, BRN-L1:board_test, 2026-11-22 to 2026-11-22
- Log of BRN-L1:board_test at 2026-11-22T13:13:43Z: counter restored from backup, went back 50

## Fix

Reserve a new block of serials, relabel the second unit of each pair, and correct the unit records. Make the allocator refuse to go backwards.

Owner: data engineering. Needs a person, because stored data changes.
