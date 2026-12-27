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
