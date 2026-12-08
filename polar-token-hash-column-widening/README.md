# polar: widening the token and hash columns to varchar(80)

<!-- cover:start -->
## At a glance

PR 14598 widened eight token and hash columns from character(64) to varchar(80) in one migration. It works in the app, but the migration rewrites all eight tables (sessions, API tokens, OAuth clients) in one transaction, blocking every sign-in while it runs, and its rollback fails once a wide value has been written. Upstream reverted it the same day. **SQL, resiliency, credentials.** Novel, medium.

![What goes wrong](diagrams/issue-flow.svg)

## What the recordings show

Every call, query and exception below is from the AppMap recordings committed in this folder. The boxes quote the source line behind each step. Drawn with the `appmap-diagram` skill from getappmap/skills; the notes behind them are in [`diagrams/`](diagrams/), so they can be drawn again.

**Before the change** (BASE `52c4169fc`): upgrading the database runs no `ALTER COLUMN`; the token columns stay `character(64)`.

![sequence-base](diagrams/sequence-base.png)

**After the change** (HEAD `36ba3c6348`, PR 14598): eight `ALTER COLUMN ... TYPE VARCHAR` statements in one transaction, each rewriting a table every sign-in reads.

![sequence-head](diagrams/sequence-head.png)

## Reproduce it

```sh
./reproduce.sh            # rebuild both commits and compare the committed recordings
RECORD=1 ./reproduce.sh   # also re-run the tests and re-record
```

Full requirements and steps: [Reproduce the review](#reproduce-the-review).

---
<!-- cover:end -->

track          novel, HEAD introduced it (migration locking and rollback); blind review of a feature PR
    upstream       polarsource/polar
    what it is     payment and merchant of record platform: a FastAPI server over PostgreSQL,
                   with subscriptions, orders, a customer portal, a background worker and the
                   session and API token tables every authenticated request reads
    stack          Python 3.14, FastAPI, SQLAlchemy 2 over PostgreSQL, Alembic, Redis, MinIO, uv
    BASE           52c4169fc    the revision the pull request branched from
    HEAD           36ba3c6348   models: widen the token hash columns to varchar(80) (PR 14598)
    pull request   14598, eight columns and one migration
    known bug      none reported, and the change was reverted upstream the same day by 14604

Provenance: this case was produced in the goldtrace-foresight trials (16 to 20 Sep 2026) and copied
here unchanged. Unlike the fineract and Stirling 7806 cases, it has not been rerun on a clean machine
and has no control run without the AppMap agent attached. The reproduce script is the one that was
used at the time; treat its expected output as recorded, not re-verified.

This is a foresight trial. The protocol in [../PROTOCOL.md](../PROTOCOL.md) was run as the
reviewer of the pull request. The review is in [REVIEW.md](REVIEW.md).

## What the application does

Every authenticated request to Polar arrives with a secret: a user session cookie, a customer
session token, a member session token, a personal or organization access token, or an OAuth2
client secret. None of the secrets are stored. What is stored is a hash of each one, and the
request is authenticated by hashing what arrived and looking the hash up. Those hashes live in
eight columns across seven tables, and every one of those tables is read on a request path.

## What the change does

The eight columns change from a fixed width `CHAR(64)` or `VARCHAR(64)` to `String(80)` in the
models, and one Alembic migration alters the eight columns in the database. Nothing else changes.
No code writes a value wider than 64 characters, because every value is an HMAC SHA-256 hex digest
from `polar.kit.crypto.get_token_hash`, which is exactly 64 characters. The change is preparation
for a wider hash, not a change of behaviour in the application.

## Stage 1: what was known

The pull request number, the branch point, the head commit and the file list. The description and
the diff were read at stage 4, not before.

## Stage 2: the baseline, on BASE

The recording setup built for the two earlier Polar cases was reused: `appmap.yml` records the
`polar` package, a bootstrap module imported from `tests/conftest.py` when `APPMAP` is set
attaches the SQLAlchemy listener and repairs two agent hooks that fail on Python 3.14, and long
parametrised recording file names are shortened to a hash.

The baseline is 30 of the project's own tests, chosen for breadth rather than for this change:
authentication, sessions, the OAuth2 provider, organizations, users, checkout, orders,
subscriptions, payments, refunds, customers, benefits, license keys, webhooks and the worker. No
test was written for the baseline. Everything runs against the real engine, PostgreSQL in the
project's Docker Compose stack with Redis and MinIO beside it.

Three subscription entries were recorded twice on one revision and did not produce the same
recording both times, so they were dropped before the comparison rather than reported as drift.
The remaining 30 passed the two recording stability check.

## Stage 3: the change applied

The same entries re-recorded on HEAD. One broad entry, `TestGetChargePreview::test_paused_with_resume`,
reports as changed and is not behaviour. Its two recordings contain the same 91 calls and the same
queries, with one product media select moved two positions, which is SQLAlchemy loader ordering
and also varies between two recordings of a single revision.

## Stage 4: the drift and the coverage, before adding anything

No broad baseline entry changed. That silence needed splitting into two parts, and both parts are
true here.

Five of the eight changed models are reached by the baseline. `OrganizationAccessToken`,
`CustomerSession`, `MemberSession` and `OAuth2Client` are loaded by tests of the API, of customer
sessions and of the OAuth2 provider, and `PersonalAccessToken` is reached on the authentication
path. Those tests all store and read hashes that are exactly 64 characters, which both revisions
handle identically, so their silence is correct: for the values the application actually writes
today, nothing changed.

`CustomerSessionCode` and `UserSession` are reached by no baseline entry at all, so for those two
the silence means nothing was looked at.

More importantly, nothing in the baseline runs a migration. Alembic is not exercised by the
project's tests, so the part of this change that carries the risk, what happens to a live database
while the eight columns are altered and whether the change can be undone, was invisible.

The behaviours that needed to be pinned:

1. Whether a normal 64 character hash still authenticates on both revisions.
2. Whether a value wider than 64 characters can be stored, which is the point of the change.
3. What a value shorter than the column reads back as, since `CHAR` pads and `VARCHAR` does not.
4. Whether the migration changes the catalogue or rewrites the tables.
5. Whether a reader of one of those tables is blocked while the migration runs.
6. Whether the migration can be rolled back once a wide value exists.

## Stage 5: going deep on those behaviours, on both revisions

Five tests in one file, `tests/auth/test_token_column_width_focused.py`, recorded on both
revisions. Three of them use the project's own fixtures and session to write and read a personal
access token hash. Two run the project's own Alembic migration, upgrade and downgrade, against a
scratch database created for the test on the same PostgreSQL container, seeded with 200,000
`user_sessions` rows, and they measure the table's filenode before and after and time a concurrent
reader of the same table. The measurements are written as JSON beside the recordings, in
[evidence/](evidence).

Two of the five fail on BASE, by design, and their recordings are the old behaviour.

## Stage 6: what was found, and by which stage

- **The stage 2 baseline was silent for two different reasons at once.** Five of the eight models
  are covered and genuinely unchanged for 64 character values. Two are reached by nothing, and the
  migration is reached by nothing, which is where everything below came from.
- **The change does what it says.** On HEAD a 72 character hash is stored and read back. On BASE
  the same write is refused by PostgreSQL with `value too long for type character(64)`.
- **Finding, medium: the migration rewrites all eight tables in one transaction and blocks their
  readers while it runs.** With 200,000 rows in one table a concurrent reader waited 0.40 seconds.
  The lock is held over all eight tables at once, and they include `user_sessions` and
  `oauth2_clients`, so the whole of authentication waits for the sum of the eight rewrites, not for
  the largest one.
- **Finding, medium: `SET LOCAL lock_timeout = '5s'` does not make this safe.** It bounds how long
  the migration waits to acquire the lock. It does nothing about how long the rewrite holds it.
- **Finding, medium: the rollback stops working as soon as anything writes a wide value.** The
  downgrade in this same migration fails with `value too long for type character(64)`, which is the
  situation the same day revert, 14604, created.
- **Finding, low: short values change shape.** On BASE a six character value reads back as six
  characters padded to 64. On HEAD it reads back as six characters. Nothing writes a short value
  today, so this is latent rather than live.
- **The outcome is `finding`, medium severity.** Medium because the change is correct in the
  application and wrong in its deployment story: it takes an exclusive lock over every session and
  token table at once on a production database, and it cannot be undone once the wider values it
  exists to allow have been written.

What upstream should be told: split the migration so each column is altered in its own
transaction and use `ALTER TABLE ... ALTER COLUMN ... TYPE varchar(80) USING token::varchar(80)`
per table with a short `lock_timeout` and a retry, and treat the downgrade as unavailable once any
value longer than 64 characters has been written rather than shipping one that fails.

## An AppMap limitation this case exposes

Two of the five focused tests fail on BASE and pass on HEAD, and the comparison calls both of them
unchanged. The reason is in the recordings. On BASE the `INSERT` that PostgreSQL refuses is
recorded as an ordinary call followed by an ordinary return, with no exception on it, so the event
list is byte for byte the event list of the successful insert on HEAD. The failure survives only in
`metadata.test_status`, which the comparison does not read. A reviewer trusting the comparison
would be told nothing changed between a revision where storing a token fails and one where it
succeeds. This is written up for the AppMap developers as well as here.

## What is in this folder

    files/base, files/head   the recording config, the bootstrap, the manifest, the added tests
                             and the 35 gold traces as they were recorded on each revision
    evidence/                the migration measurements written by the focused tests on each
                             revision, column type, whether the table was rewritten, and how long
                             a concurrent reader waited
    REVIEW.md                the review written from the comparison
    reproduce.sh             rebuilds both branches from upstream and re-runs the comparison

## Reproduce the review

    ./reproduce.sh            rebuild the branches and compare the committed traces
    RECORD=1 ./reproduce.sh   also re-run the tests and re-record

Recording needs uv, Python 3.14 and the project's Docker Compose stack running, because every test
in the manifest talks to a real PostgreSQL and the two migration tests create a scratch database on
it. Comparing the committed traces needs only Node.
