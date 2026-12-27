# Network credential shared by several units

Draft written by the investigator from its own finished investigations. A person should review it before it is used.

## In plain words

Some units were given the same network identity, so only one of each pair can connect.

## How it gets reported

- T046: "Second device will not join"
- T053: "Speaker offline all the time"

## Where it was seen

- 2 tickets trace to "network credential shared by several units" in Bac Ninh, 100 units, 2026-11-26 to 2026-11-27.

## How to confirm it

Affected units are units that share a network credential with another unit. Find the place first:

```sql
SELECT u.line_id AS line_id, u.line_id || ':provisioning' AS station_id,
       min(u.build_date) AS date_from, max(u.build_date) AS date_to, count(DISTINCT serial) AS units
FROM units u JOIN network_credentials c USING (unit_id) WHERE c.value IN (SELECT value FROM network_credentials GROUP BY value HAVING count(*) > 1) AND u.build_date BETWEEN '2026-11-16' AND '2026-12-16'
GROUP BY 1, 2 ORDER BY units DESC
```

What this showed in one investigation:

- N22633000489: the unit's own record shows this problem
- Network credential shared by several units: 100 units, BNH-L2:provisioning, 2026-11-26 to 2026-11-27
- Log of BNH-L2:provisioning at 2026-11-26T08:01:34Z: address pool empty, recycling last 25

## Fix

Issue new credentials to the second unit of each pair, update the records, and stop the pool from recycling addresses.

Owner: data engineering. Needs a person, because stored data changes.
