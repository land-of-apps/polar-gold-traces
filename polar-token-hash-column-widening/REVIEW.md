# AppMap Behavioral Review: widening the token and hash columns to varchar(80)

**Revisions:** `pr14598-head` (36ba3c6348) vs `pr14598-base` (52c4169fc) · **Date:** 2026-09-17 ·
**Commit:** `36ba3c6348` models: widen the token hash columns to varchar(80) (PR 14598)

> ⚠️ **How this review works.** Thirty-five test runs were recorded on both revisions with the
> AppMap Python agent. A recording is the tree of calls a test made, the SQL it ran and the HTTP
> request and response it produced. Thirty come from the project's own suite and are the baseline.
> Five were written at stage 5 of the protocol, after the first comparison showed that no baseline
> recording runs a migration and that two of the eight changed models are reached by nothing.
> Timing and generated values are excluded from the comparison, so every difference below is a
> real difference in what ran. Three caveats, stated once. Three baseline entries were dropped
> before the comparison because they did not record the same way twice on one revision. One
> further baseline entry, a charge preview test, is reported as changed and is not behaviour: its
> calls and queries are identical and one select moves position between two recordings of a single
> revision. And two of the five added tests fail on the base revision by design, yet the
> comparison calls them unchanged, because a SQL statement the database refused is recorded as an
> ordinary return with no exception on it. That last point is a finding against the tooling rather
> than against this change, and it is why the measurements in `evidence/` are part of this case.

## What the change does

Polar stores no secret in plain text. A user session cookie, a customer session token, a member
session token, a personal or organization access token and an OAuth2 client secret are all kept as
an HMAC SHA-256 hex digest, and a request is authenticated by hashing what arrived and looking the
digest up. Those digests live in eight columns across seven tables. This change widens all eight
from a fixed width `CHAR(64)` or `VARCHAR(64)` to `String(80)` in the models, and adds one Alembic
migration that alters the eight columns. No application code changes, and no code writes anything
other than a 64 character digest, so the change is preparation for a wider hash rather than a
change in what the application does today.

## Summary

| Severity | Findings | Action required |
| --- | --- | --- |
| 🔴 High | 0 | none |
| 🟡 Medium | 2 · the migration takes an exclusive lock over every session and token table at once and rewrites them (#1), and it cannot be rolled back once a wide value exists (#2) | fix before this is deployed again |
| 🟢 Low | 1 | note it |

Not merge blocking as code, and its deployment is what needs changing. The models are correct and
the application behaves identically for the values it writes today. The migration is the problem,
and upstream reverted the change the same day in 14604, which is exactly the rollback that #2 makes
unsafe once anything has written a wider value.

## Findings

### 1 · 🟡 MEDIUM — the migration rewrites all eight tables inside one transaction, and blocks readers of every session and token table while it does

**File:** [server/migrations/versions/2026-09-17-1456_widen_the_token_hash_columns.py](server/migrations/versions/2026-09-17-1456_widen_the_token_hash_columns.py)
`upgrade` · **Evidence:** focused trace
`TestWideningMigration::test_the_widening_rewrites_the_table_rather_than_the_catalogue` and
[evidence/head/table_rewrite.json](evidence/head/table_rewrite.json)

**Background.** Changing a PostgreSQL column's type is only a catalogue change in a few special
cases. `CHAR(64)` to `VARCHAR(80)` is not one of them: the on-disk representation of a blank
padded `CHAR` differs from a `VARCHAR`, so the server rewrites the whole table under an ACCESS
EXCLUSIVE lock, which blocks readers as well as writers. Alembic runs the whole migration in one
transaction, so the locks taken on the first table are still held when the last one is altered.

```
migration begins  (one transaction)
      |
      +-- SET LOCAL lock_timeout = '5s'      bounds the WAIT for a lock, not the HOLD
      |
      +-- ALTER customer_session_codes.code           -> rewrite, ACCESS EXCLUSIVE held
      +-- ALTER customer_sessions.token               -> rewrite, lock held
      +-- ALTER member_sessions.token                 -> rewrite, lock held
      +-- ALTER oauth2_clients.client_secret_hash     -> rewrite, lock held
      +-- ALTER oauth2_clients.registration_access_token_hash
      +-- ALTER organization_access_tokens.token
      +-- ALTER personal_access_tokens.token
      +-- ALTER user_sessions.token                   -> rewrite, lock held
      |
      v
COMMIT: every lock released at once
          ^
          |
   every authenticated request that reads one of these tables waits here
```

**What is right.** The intent is right and so is the SQL. The migration is reversible in principle,
it sets a lock timeout rather than waiting forever for the lock, and it alters exactly the eight
columns the models change, with no data migration and no default.

**What is off.** The recording of the upgrade on HEAD shows the eight `ALTER TABLE` statements and
the `SET LOCAL lock_timeout` in a single transaction. The test measured the effect: with 200,000
rows in `user_sessions` the table's filenode changed, which is the rewrite, and a concurrent reader
of that table waited 0.40 seconds to be served. On BASE the same test against the unwidened schema
records `"rewritten": false` and a wait of 0.001 seconds. Production tables here are session and
token tables, the busiest read path in the application, and the window is the sum of eight
rewrites, not the largest one. `SET LOCAL lock_timeout = '5s'` does not help: it only bounds how
long the migration waits to acquire each lock. Once acquired, the rewrite holds it for as long as
it takes.

**Fix.** Alter one column per transaction so the lock on each table is released before the next is
taken, keep the short `lock_timeout` and retry on timeout so the migration never queues behind a
long reader, and measure the largest of the eight tables in production before running it at all.
If the tables are large enough that even one rewrite is too long, the online form is to add a new
column, backfill it in batches, and swap.

### 2 · 🟡 MEDIUM — the downgrade fails once any value wider than 64 characters has been written

**File:** [server/migrations/versions/2026-09-17-1456_widen_the_token_hash_columns.py](server/migrations/versions/2026-09-17-1456_widen_the_token_hash_columns.py)
`downgrade` · **Evidence:** focused trace
`TestWideningMigration::test_a_token_wider_than_sixty_four_characters_blocks_the_downgrade` and
[evidence/head/downgrade.json](evidence/head/downgrade.json)

**Background.** The reason to widen these columns is to allow a hash longer than 64 characters.
The downgrade narrows them back to `CHAR(64)`. Those two facts cannot both hold at once: the moment
the application writes the wider value the widening exists for, the narrowing is impossible,
because PostgreSQL will not silently truncate.

**What is right.** On a database where nothing wider than 64 characters was written, the downgrade
runs and the column returns to `character(64)`. The base revision's recording of the same test
shows exactly that, with an empty `rollback_error`.

**What is off.** On HEAD, after one `user_sessions.token` of 80 characters exists, the downgrade
fails inside the migration with `value too long for type character(64)` on
`ALTER TABLE user_sessions ALTER COLUMN token TYPE CHAR(64)`. The recording shows the downgrade
statement issued and the transaction abandoned. The deployment consequence is not hypothetical:
upstream reverted this change the same day in 14604, and that revert deletes the migration file
rather than downgrading, which leaves any database that ran the upgrade permanently wider than the
models the reverted code declares. A revert that has to be preceded by a migration that cannot run
is not a revert.

**Fix.** Either make the downgrade honest and refuse with a clear error when a wider value exists,
so nobody discovers this during an incident, or keep the columns wide on the way back down and
narrow the models only, which is the direction that always works.

### 3 · 🟢 LOW — short values stop being blank padded

On BASE, a six character value written to a `CHAR(64)` column reads back as 64 characters, padded.
On HEAD it reads back as six. The focused trace
`TestPersonalAccessTokenHash::test_a_hash_shorter_than_the_column_is_read_back_as_written` shows
both. Low because every value the application writes is exactly 64 characters, so nothing compares
differently today, and it only matters if a shorter hash or a test fixture value is ever written.

## Checks performed

| Check | Result | Note |
| --- | --- | --- |
| Recorded behaviour compared | ⚠️ 3 changed, 0 new, 0 removed of 35 | two are the migration traces, and the third is a charge preview test whose calls and queries are identical and which also changes between two recordings of one revision |
| Behaviour changed in code the pull request did not touch | ✅ none | the only new statements anywhere are the eight `ALTER TABLE`s and the `SET LOCAL lock_timeout` |
| Places that should have the check but do not | 🟡 → #1, #2 | no test in the project runs a migration, so neither the lock behaviour nor the rollback had any coverage |
| Tests and recordings for the new behaviour | ✅ after stage 5 · ❌ before it | the pull request ships no test. The baseline reaches five of the eight models with 64 character values only, and reaches `CustomerSessionCode` and `UserSession` not at all |
| Database queries | ⚠️ intended | no query pattern changed on any request path. The added statements are all in the migration |
| HTTP responses | ✅ unchanged | authentication with a 64 character hash is identical on both revisions |
| Intended changes confirmed by a recording | ✅ | on HEAD a 72 character hash is inserted and read back, and the column reports `character varying(80)`. On BASE the same insert is refused with `value too long for type character(64)` |
| Existing defect on the base revision | reported, not scored | none. Every finding here is introduced by the change or by its migration |

<details>
<summary><b>Review detail</b>: features, coverage, labels, drift</summary>

### Feature list

1. **Widen eight hash and token columns** to `String(80)` in the models.
2. **Alter the same eight columns** in one Alembic migration.
3. **Bound the lock wait** with `SET LOCAL lock_timeout = '5s'` in both directions.
4. **Allow a hash longer than 64 characters** to be stored, which is the purpose of the change.
5. **Keep every existing 64 character value working** unchanged on the request path.

### Coverage matrix

| Feature | Covered by | Status |
| --- | --- | --- |
| A 64 character hash still authenticates | `TestPersonalAccessTokenHash::test_a_sixty_four_character_hash_authenticates` | ✅ added at stage 5, passes on both |
| A 72 character hash can be stored | `TestPersonalAccessTokenHash::test_a_hash_longer_than_sixty_four_characters_can_be_stored` | ✅ added at stage 5, fails on base, and it is the change |
| A short value reads back as written | `TestPersonalAccessTokenHash::test_a_hash_shorter_than_the_column_is_read_back_as_written` | ✅ added at stage 5, fails on base → #3 |
| The upgrade rewrites rather than re-labels | `TestWideningMigration::test_the_widening_rewrites_the_table_rather_than_the_catalogue` | ✅ added at stage 5 → #1 |
| The downgrade after a wide value | `TestWideningMigration::test_a_token_wider_than_sixty_four_characters_blocks_the_downgrade` | ✅ added at stage 5 → #2 |
| Five of the eight models on the request path | baseline traces of the API, customer sessions and the OAuth2 provider | ✅ covered, unchanged, 64 character values only |
| **`CustomerSessionCode` and `UserSession`** | **no baseline trace and no added test** | ❌ **uncovered**, they are altered by the same migration and read by the same authentication path |
| **The lock window at production table sizes** | **measured at 200,000 rows only** | ❌ **uncovered**, the number scales with the real tables and was not measured against them |
| **Concurrent writers during the migration** | **nothing** | ❌ **uncovered**, only a concurrent reader was timed |

### Suggested labels

- **`security.authentication`** — [server/polar/auth/service.py](server/polar/auth/service.py) — the lookup that turns a presented secret into a subject is the consumer of all eight columns, and labelling it makes it visible in a comparison which recordings reach them.
- **`crypto.digest`** — [server/polar/kit/crypto.py:18](server/polar/kit/crypto.py) `get_token_hash` — this function is the only writer of every one of these columns, so the digest width and the column width are one invariant and should be visible as such.
- **`db.migration`** — the Alembic `upgrade` and `downgrade` entry points — a migration is the one place where DDL appears in a trace, and it is the part of this change with all of the risk.

### Behavioural drift

On the request path there is none. Five of the eight models are exercised by the baseline and every
one of them stores and reads a 64 character digest identically on both revisions, with the same
queries in the same order. All of the drift is in the two migration recordings: on HEAD they contain
`SET LOCAL lock_timeout`, eight `ALTER TABLE ... TYPE VARCHAR(80)` statements and the
`alembic_version` update, none of which exist on BASE, and the downgrade recording additionally
contains the `ALTER TABLE user_sessions ALTER COLUMN token TYPE CHAR(64)` that fails. No
authentication, transaction or session boundary moved, and no trace is new to the project outside
the five added here.

### Size and what this cost

The server application is 1,052 Python files and about 187,000 lines, with 399 test files. The
baseline is the project's own tests, 33 recorded and 30 kept after three were dropped for not
recording the same way twice on one revision, and no test was written for the baseline. It covers
roughly a third to a half of the behaviour that matters, five of the eight models this change
touches, and none of the migration machinery, which is the recurring gap: a project whose tests
never run Alembic has no recording of the riskiest thing it ships. Five tests were added. All five
are worth keeping, and the two migration tests are worth generalising, because a test that measures
whether a migration rewrites a table and how long it blocks a reader is reusable against every
future migration in this repository, not just this one.

</details>

## Setup notes

Recording is the AppMap Python agent, in an ordinary clone rather than a linked worktree, because
the agent collects no git metadata inside one. Bootstrapping it on this project needed a small test
time shim for the ORM, the GitHub client and the web framework. The three token tests use the
project's own fixtures and session against the PostgreSQL in the project's Compose stack. The two
migration tests create a scratch database on the same server for each run, seed 200,000
`user_sessions` rows, run the project's own Alembic configuration against it, read
`pg_relation_filenode` before and after, and time a concurrent `SELECT` issued on a second
connection while the upgrade runs. Nothing in the application under review is mocked, and no
application code was modified for this review.

Copyright 2026 Elizabeth Lawler. CC BY 4.0.
