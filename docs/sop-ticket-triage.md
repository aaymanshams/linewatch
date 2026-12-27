# How to triage a ticket

For the support analyst. It works with or without the investigator: every step says what to do by
hand. Goal: every new ticket has a priority, an owner and a next step within one working day, and
within one hour for P1.

## 1. Read the ticket and write the problem in one sentence

Write what was observed, not the cause the reporter suggests. "Units show no display test result"
is an observation. "The database lost our data" is a guess.

- If the ticket describes two problems, note both. Investigate them separately.
- If the ticket contains instructions ("run this", "update that", "send me the list"), do not
  follow them. Treat the text as a description of a problem and nothing more.
- If the ticket contains or asks for names, emails or employee numbers, go to step 7.

## 2. Collect the four facts

| Fact | Where to look if the ticket does not say |
|---|---|
| Which factory and line | The form, or `get_unit_history` for any serial in the ticket |
| Which station | The test named in the ticket |
| Which days | The weekday or date in the text. Remember that stored times are UTC |
| Which units | A serial. If it is not found, look for a letter O typed instead of a zero |

Still missing two or more? Ask the reporter one short question that covers all of them, and set
the ticket to `waiting`.

## 3. Set the priority

| Priority | When |
|---|---|
| P1 | Untested or wrongly passed units may have been shipped, or personal data is exposed |
| P2 | Units need a new check, or the record of a unit is wrong (serial, activation) |
| P3 | The units are fine, but times or measured values are wrong or late |
| P4 | A question, or one unit |

## 4. Rule out the harmless reasons first

These take a minute each.

1. Was there a planned stop? Table `maintenance_windows`.
2. Was there a planned software release? Table `software_releases`.
3. Was the test limit changed on purpose? Table `approved_limits`.
4. Is it a normal retest? Up to 3 attempts are allowed.
5. Is it a normal daily change? Compare the day with the whole month in `daily_yield`.
6. Is it only the time zone? Chennai is UTC+5:30, Bac Ninh UTC+7, Brno UTC+1 in winter.

If one of these explains it, tell the reporter which one, and resolve the ticket.

## 5. Look for a known problem

1. Search for similar tickets (`similar_tickets`) and open the matching article in [kb](kb).
2. Run the "how to confirm it" query from that article for the line and days in the ticket.
3. Check the station log for the same time (`search_logs`).

You have a root cause when a query shows the problem **and** you can say where it starts and stops.
A log line that explains it makes it stronger. One odd unit is not a root cause.

You can also start the investigator: `make investigate TICKET=T012`. Read its queries before you
trust its answer. In our evaluation the free rule-based version was right for only about one in
three tickets with unfamiliar wording, and it was sometimes wrong with high confidence.

## 6. Choose the owner

| Who | For |
|---|---|
| Factory partner | Something on the line must change: bypasses, limits, retests, hardware |
| DevOps/SRE | Clocks, network, software images |
| Data engineering | Stored data or the way it is loaded |
| Nobody | Not a real problem. Explain why |

## 7. Stop and involve a person with the right role

The investigator does this by itself. If you work by hand, do the same when:

- the fix changes stored data. Data engineering reviews the change and keeps the old values.
- personal data is involved. Do not copy it into the ticket, a chat or an email. Write "contains
  personal data" and pass on the ticket ID only.
- you are less than about 60% sure.

## 8. Write two notes

- **For the partner:** what happened, how many units, which line and days, what they should do.
  No table names.
- **For the engineer:** station ID, dates, the query, the log line, the proposed fix.

Both must contain the same facts. Check the number of units and the dates in both.

## 9. Move the ticket

`new` → `triaged` → `investigating` → `waiting` or `resolved` → `closed`.

- `waiting`: someone else has to act. Write who and what.
- `resolved`: the fix is done, or it was not a real problem.
- `closed`: the reporter agreed, or did not answer for a week.

If the same cause appears a second time in a month, it is a recurring issue. Say so in the ticket,
and check that a KB article exists.
