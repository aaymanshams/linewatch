# AI_NOTES.md

This project was built with an AI coding tool (Claude Code). This file records places where the
tool got something wrong, how the mistake was caught, and how it was fixed. Entries are added as
they happen, not reconstructed afterwards.

## 1. Two factories got the same serial prefix

**What went wrong:** Serials started with the first letter of the factory code. Bac Ninh (BNH) and
Brno (BRN) both start with B, so the generator would have created thousands of duplicate serials
that nobody planted. That would have hidden the one duplicate fault that was planted.

**How it was caught:** Reading the serial function again before the first run.

**Fix:** An explicit letter per factory (`SERIAL_LETTER`). `test_generator.py` now checks that the
duplicates in the data are exactly the planted ones, so a mistake like this fails a test.

## 2. A list shared between datasets

**What went wrong:** The set of already activated credentials was written as a class attribute with
a mutable default. Every `Dataset` in the same process would have shared it, so the second seed in
one process could mark the wrong units as failed activations.

**How it was caught:** Reading the code after an unrelated crash in the same class.

**Fix:** Created per instance in `__init__`.

## 3. A download that failed without saying so

**What went wrong:** The four Docker images were pulled in parallel with `docker pull ... & wait`.
`wait` returns success even when one pull fails, so the step looked fine. In fact the MinIO image
name was out of date: MinIO no longer publishes on Docker Hub.

**How it was caught:** `docker compose up` failed later with "pull access denied".

**Fix:** Switched to Chainguard's build of MinIO, pinned by digest, and noted why in the compose
file.

## 4. The ticket writer crashed on very small datasets

**What went wrong:** One harmless ticket needs a unit that failed once and then passed. With only a
few units per day there may be none, and `random.choice` crashed on an empty list. The same case was
handled for scrapped units but not for this one.

**How it was caught:** The same-seed-same-data test, which uses a small dataset.

**Fix:** It took three tries. First, moving on to the next free day (crashed when none was left).
Then a minimum dataset size of 15,000 (still crashed for one seed). The real mistake was picking one
day in advance and hoping it had such a unit. Now the first matching unit from any fault-free day
is used, which is also less code.

## 5. A test that expected the wrong thing from GRANT

**What went wrong:** The safety test said every write must raise an error when sent straight to
Postgres as the agent. `GRANT ALL ON units TO PUBLIC` did not raise: Postgres only prints a warning
when the user has nothing to grant. The database was safe, but the test's idea of "safe" was wrong.

**How it was caught:** That one test case failed.

**Fix:** For GRANT the test runs the statement, and another test checks that the agent and PUBLIC
still have SELECT on the views and nothing else.

## 6. A tool that could not use its own extension

**What went wrong:** `similar_tickets` needs the `pg_trgm` extension. It was installed in the
`public` schema, and a later file removed all rights on `public` for safety, so the tool failed.

**How it was caught:** The test that calls every tool as the agent login.

**Fix:** The extension is installed in the `ro` schema, which the agent can use.

## 7. The slow-drift check raised a false alarm on the smallest line

**What went wrong:** The check looked only at the slope of the daily pass rate over 7 days. In the
small test dataset one Brno line tests about 90 units a day, so its rate jumps around, and one
random week looked like a drift.

**How it was caught:** `test_checks.py` compares each check with the answer key and also fails on
extra findings, not only on missing ones.

**Fix:** The last 3 days must also fail at twice the station's usual rate.

## 8. A check that passed every test and timed out on the real dataset

**What went wrong:** The test-limit check joined events to units on `unit_id` and `serial`. Both
columns always agree, so the second one adds nothing, but the Postgres planner multiplies their
selectivity as if they were independent. It expected 6 rows, got 1.2 million, and the query hit the
10 second timeout. On the 30,000-unit test data it was fast enough that nobody would notice.

**How it was caught:** Timing every check on the full 200,000 units, then reading `EXPLAIN ANALYZE`
(estimated 6 rows, actual 1,191,199).

**Fix:** Join on `unit_id` only.

## 9. Customers complained about units that had not been switched on yet

**What went wrong:** All tickets were dated one or two days after the fault. For shared network
credentials that made no sense: a customer reported "can't connect" the day after the unit was
built, while its first activation was days later. The investigator found no failed activation,
because there was none yet.

**How it was caught:** The first eval run on the dev tickets. One of 50 was missed, and reading that
ticket showed the data was wrong, not the investigator.

**Fix:** Customer tickets now arrive 5 to 9 days later, and tickets about a shared credential are
dated after the first failed activation. The fix was made before the held-out set was ever scored.

## 10. The mock investigator looked finished at 100% and was not

**What went wrong:** The keyword rules of the mock provider scored 50 of 50 on the dev tickets. On
the held-out tickets, which describe the same faults in other words, they scored 16 of 50. That is
no better than the baseline, a fixed checklist that never reads the ticket (17 of 50). Several
wrong answers were also confident: the rules said "not a real problem" with confidence 0.75 to 0.8.

**How it was caught:** The held-out set existed for this reason, and the rules were committed before
it was scored. A second check, new data with the dev wording, gave 50 of 50, so the wording is the
cause and not the data.

**Fix:** None on purpose. Adding the missing words now would mean tuning on the test set and would
make the published number meaningless. The README reports 32%.

## 11. Three wrong numbers in the first README

**What went wrong:** The README was written from memory in three places. It said nine confident wrong
answers (there are ten), one stream partition (there are three), and a runner of about 200 lines
(it is about 300).

**How it was caught:** A short script compared the claims with the eval report and the code before
the README was committed.

**Fix:** Corrected. The eval table in the README is copied from the report file by a script, and a
test fails if the two differ.

## 12. The scorer gave points for "I don't know"

**What went wrong:** When the mock finds nothing, it reports "not a real problem" with confidence
0.40 and asks for a person. The scorer counted that as a correct "not a real problem", so the mock
got 10 of 10. The note for the factory partner also said "nothing is wrong" in this case.

**How it was caught:** Reading the full output of ticket T051 while writing the acceptance tests.

**Fix:** An answer without a cause and below the confidence threshold no longer counts as right.
This made the published scores lower. The note now says that the cause has not been found yet.
