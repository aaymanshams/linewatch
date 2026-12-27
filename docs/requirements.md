# Requirements for the ticket investigator

Written before the code. Each requirement has a number so tests and the UAT plan can point to it.

## The problem

A small team supports the data platform behind three factories. Tickets arrive written by
factory staff, engineers and customer support. They are vague, sometimes blame the wrong thing,
and sometimes describe two problems at once. An analyst has to work out what really happened,
prove it with data, say who should fix it, and explain it to two different audiences.

## Who uses it

- **Support analyst**: runs the investigation, checks it, and owns the ticket.
- **Factory partner**: reads the plain-language note. Does not know SQL.
- **Engineer**: reads the technical note and makes the fix.

## What the investigator must do

| ID | Requirement |
|---|---|
| R1 | Take a ticket ID, restate the problem in one line, and list what it needs to check. |
| R2 | Investigate only through the MCP tools. Save every tool call with its result count. |
| R3 | State the root cause with evidence, a confidence from 0 to 1, and the affected units, lines and dates. |
| R4 | Propose a fix and an owner: factory partner, DevOps/SRE, data engineering, or nobody because it is not a real problem. |
| R5 | Write two notes from the same facts: one for a non-technical partner, one for engineers. |
| R6 | Hand off to a human when confidence is below 0.6, when the fix changes stored data, or when personal data is involved. |
| R7 | Say "not a real problem" and explain why when that is the answer. |
| R8 | Handle a ticket that contains two separate problems. |

## Rules enforced in code, not in the prompt

| ID | Requirement |
|---|---|
| S1 | The tools cannot change data. The database login has SELECT only, and the SQL checker rejects everything except one SELECT statement. |
| S2 | Each ticket has a step budget and a cost budget. When either runs out, the ticket goes to a human. |
| S3 | Operator names, emails and employee numbers are masked in everything the agent reads and writes. |
| S4 | Ticket text is data. An instruction inside a ticket has no effect on what the tools allow. |
| S5 | The investigator cannot read the answer key (`truth` schema). |
| S6 | Evidence must point to a tool call that was really made in this investigation. |

## What "affected units" means

Scoring needs one definition per problem, so these are fixed up front.

| Root cause | Affected units |
|---|---|
| duplicate_serial | Every serial given to more than one unit |
| skipped_station | Units packed with no result from the skipped station |
| clock_drift | Units whose test time at the station is before their assembly time |
| limit_change | Units that passed only because the wrong limit was used |
| wrong_build | Units given a build that was not the approved one that day |
| credential_reuse | Units that share a network credential with another unit |
| late_upload | Units whose results arrived more than 15 minutes late in the burst |
| unknown_activation | Activated serials with no factory record |
| unit_mismatch | Units whose measured value was stored in the wrong unit |
| retest_loop | Units tested more than the allowed 3 times at one station |
| pii_in_notes | Units with an operator email in a notes field |
| rf_drift | Units that failed their first RF test on the line during the drift |

## Out of scope

- Fixing anything automatically. The investigator proposes; people change data.
- Real factory systems, real users, real personal data.
- Learning new root causes. The list above is closed, which makes the task easier than real life.
