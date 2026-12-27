# Notes on personal data

This is a student project with invented people. It is not legal advice, and following these notes
would not make a real system compliant. A real company would involve its data protection officer.
The aim is to show that the questions were asked and what the code does about them.

GDPR is the EU law about personal data. It applies here because the Brno factory is in the Czech
Republic. The other two factories have their own laws. The code masks people in all three the same
way, because one rule is easier to get right than three.

## What we store about people

| What | Where | Why | How long |
|---|---|---|---|
| Name, employee number, email | `core.operators` | To know who is allowed to work at a station | While the person works there (not built, see gaps) |
| Who logged in, at which station, from when to when | `core.operator_logins` | To ask the right person after a quality problem | Linked to the person for 14 days |
| Employee number in login lines | Station logs (MinIO and OpenSearch) | Written by the station software | No limit yet, see gaps |
| Names and emails typed by accident | `core.station_events.notes`, ticket text | No reason. It should not be there | Until the scan masks it |

Every operator and every login has a `data_region` column, `EU` or `non-EU`. Findings from the scan
have it too, so EU cases can be handled first.

Serial numbers and network addresses belong to products in this data, not to people. After a sale,
a real company would have to ask that question again.

## What the code does

**Use less.** The investigator never needs to know who a person is. Its login has no access to the
operators table, and the login view leaves the person out. This is a database permission, not a
request in a prompt.

**Mask free text.** `core.mask_pii` replaces emails, employee numbers and operator names. It is
used in three places: in the views the agent reads, on every tool result, and on every report
before it is saved. The second one is Python code that knows emails and employee numbers but not
names. The eval searches everything the agent wrote for all 90 invented names, emails and numbers.

**Delete the link after 14 days.** `core.anonymise_old_logins` removes the person from old login
rows. The row stays, so station use can still be counted. The job runs daily and has tests. 14 days
is a choice for this project: tickets arrive within days. A real period needs a written reason.

**Find what slipped through.** `core.scan_notes_for_pii` looks for personal data in station notes
and writes down where it is, without copying it. By default it only reports. With `--mask-notes` it
also masks the notes. Masking is a separate step because it changes stored data.

**Involve a person.** A ticket about personal data always goes to a human.

## Who can see what

| Who | Sees |
|---|---|
| The investigator (`lw_agent`) | Masked views only |
| Dashboard users | Masked text. The dashboard has no login of its own, so it must stay on a private network |
| The model provider, if Claude is used | The same masked text as the investigator. Nothing is sent with the mock |
| Database owner (`linewatch`) | Everything. In a real system this would be a few named people, with their access logged |

## Known gaps

- **Raw logs.** The retention job only covers the database. Employee numbers stay in the log files
  and the search index. The investigator sees them masked, but the raw files keep them. The fix
  would be to stop writing them, or to delete logs after 14 days.
- **The stream.** Redpanda keeps the original events, including notes, until its own retention
  removes them.
- **"Anonymised" is a strong word.** Someone with the shift plan could still work out who was at a
  station. Without the link it is harder, not impossible.
- **Names.** Masking uses the list of known operators. A visitor's name, a nickname or a spelling
  mistake is not found.
- **Requests from people.** There is no function to show or delete everything about one person, and
  nothing removes people who leave.
- **Backups** are not part of this project. In real life they need the same time limits.
- **Transfers.** Data from Brno would sit in the same database as the other factories, and a model
  provider may be outside the EU. Both need a legal basis that a developer cannot decide.
