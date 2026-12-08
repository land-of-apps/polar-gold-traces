# polar: the Stripe key check for a merchant migration

<!-- cover:start -->
## At a glance

Polar refuses to migrate a Stripe platform (an account with Connect accounts under it). If the merchant's restricted key cannot list Connect accounts, the check reads "refused" as "none" and records the migration with HTTP 201. PR 14558 improved the key check but does not close this. **Web requests (Stripe), SQL, resiliency.** Novel, medium; latent on both commits.

![What goes wrong](diagrams/issue-flow.svg)

## What the recordings show

Every call, query and exception below is from the AppMap recordings committed in this folder. The boxes quote the source line behind each step. Drawn with the `appmap-diagram` skill from getappmap/skills; the notes behind them are in [`diagrams/`](diagrams/), so they can be drawn again.

**Before the change** (BASE `d36ddec10`): the Connect list is refused, read as none, and the migration is inserted.

![sequence-base](diagrams/sequence-base.png)

**After the change** (HEAD `5dc0e9f23f`, PR 14558): the new account read runs, but the Connect list is still read the same way and the migration is still inserted.

![sequence-head](diagrams/sequence-head.png)

## Reproduce it

```sh
./reproduce.sh            # rebuild both commits and compare the committed recordings
RECORD=1 ./reproduce.sh   # also re-run the tests and re-record
```

Full requirements and steps: [Reproduce the review](#reproduce-the-review).

---
<!-- cover:end -->

track          novel, latent on BASE and unchanged by HEAD; blind review of a feature PR
    upstream       polarsource/polar
    what it is     payment and merchant of record platform: a FastAPI server over PostgreSQL,
                   with subscriptions, orders, a customer portal, a background worker and a
                   migration tool that copies a merchant's data out of Stripe
    stack          Python 3.14, FastAPI, SQLAlchemy 2 over PostgreSQL, Redis, MinIO, uv
    BASE           d36ddec10    the revision the pull request branched from
    HEAD           5dc0e9f23f   merchant migration: check the Stripe key can read the account
    pull request   14558, focused on the Stripe key check in the migration adapter
    known bug      none reported

Provenance: this case was produced in the goldtrace-foresight trials (16 to 20 Sep 2026) and copied
here unchanged. Unlike the fineract and Stirling 7806 cases, it has not been rerun on a clean machine
and has no control run without the AppMap agent attached. The reproduce script is the one that was
used at the time; treat its expected output as recorded, not re-verified.

This is a foresight trial. The protocol in [../PROTOCOL.md](../PROTOCOL.md) was run as the
reviewer of the pull request. The review is in [REVIEW.md](REVIEW.md).

## What the application does

A merchant who sells on Stripe can ask Polar to move their business over. The first step is to
hand Polar a Stripe API key. Polar checks that the key can read the things the migration will
need, records a migration for the organization, and only then starts copying products, prices,
customers and subscriptions. If the key cannot do everything the migration needs, the merchant
has to be told which permission is missing, before anything is recorded.

## What the change does

The check gains a probe for reading the Stripe account itself, called "All accounts", and the
answer to a key that cannot do that changes. Before the change the account read happened later
and its failure was swallowed, so the merchant was told "We couldn't verify the Stripe key right
now. Please try again." with HTTP 502, which is the answer for a Stripe outage. After the change
the missing permission is found during the key check and the merchant is told the key is missing
access to "All accounts" with HTTP 400, in the same list as any other missing permission. The
change also checks a live key against a live environment and improves the wording of the other
messages.

## Stage 1: what was known

The pull request number, the branch point, the head commit and the file list. The description and
the diff were read at stage 4, not before.

## Stage 2: the baseline, on BASE

The recording setup built for the previous Polar case was reused: `appmap.yml` records the
`polar` package, a bootstrap module imported from `tests/conftest.py` when `APPMAP` is set
attaches the SQLAlchemy listener and repairs two agent hooks that fail on Python 3.14, and
recording file names are shortened to a hash because parametrised pytest ids in this suite
exceed the file name limit.

The baseline is 38 of the project's own tests, chosen for breadth rather than for this change:
checkout, orders, subscriptions, payments, refunds, disputes, customers, meters, benefits,
license keys, webhooks, the OAuth2 provider, organizations, users and the worker. No test was
written for the baseline. Everything runs against the real engine, PostgreSQL in the project's
Docker Compose stack with Redis and MinIO beside it.

## Stage 3: the change applied

The same entries re-recorded on HEAD, and a stability run on the same revision first. Four
entries did not record the same way twice and were dropped from the comparison, so the broad
baseline is 34 entries:

    TestSubscriptionProductUpdate::test_valid
    TestClientConfirm::test_confirm_with_discount_code
    TestCreateOrder::test_valid_unit_based
    TestCreateSubscription::test_valid_with_external_customer_id

Two more entries, an OAuth2 authorize test and a subscription seat test, were re-blessed on later
passes on the same revision. Their flattened call lists and query counts match, so they are the
same kind of recording noise and not behaviour.

## Stage 4: the drift and the coverage, before adding anything

No baseline entry reaches the merchant migration endpoint or the Stripe adapter at all. The
changed code was not exercised, so the comparison of the broad baseline says nothing about the
change. The behaviours that needed to be pinned:

1. What a merchant is told when the key cannot read the Stripe account.
2. Whether anything is recorded for the organization when the key is refused.
3. Whether a key missing two permissions hears about both.
4. Which Stripe calls one connection now makes.
5. Whether a fully scoped key still connects and is recorded with the right account.
6. Whether the source account checks that run after the key check still hold.

## Stage 5: going deep on those behaviours, on both revisions

Eight tests in one file, `tests/merchant_migration/test_create_key_scopes_focused.py`, recorded
on both revisions. They post to the real `/v1/merchant-migrations/` endpoint with the project's
own fixtures and a real PostgreSQL behind them, and read back what was stored. Stripe is the
only thing faked, at the client boundary, with an explicit object per Stripe resource that
records the call names and can be told to refuse a named call the way a restricted key does.

Three of the eight fail on BASE. Two of those are the behaviour the change fixes. The third fails
on both revisions and is finding 1 below.

## Stage 6: what was found, and by which stage

- **The stage 2 baseline found nothing because it reached nothing.** Every result below came from
  the stage 5 tests.
- **The change does what it says.** On HEAD a key that cannot read the account is answered with
  HTTP 400 and the words "All accounts", and nothing is written for the organization. On BASE the
  same key is answered with HTTP 502, the answer reserved for a Stripe outage, which sends the
  merchant back to try again at a key that will never work.
- **A key missing two permissions now hears about both.** On BASE the answer names only
  "Customers", so the merchant fixes one permission, retries, and is refused again.
- **A fully scoped key still connects**, the Stripe account id is stored on the migration, and the
  connection makes one read per Stripe resource plus the account read and one write probe.
- **Finding, medium: a key that cannot list Connect accounts lets a source through a check that
  is supposed to reject it.** This is on BASE as well as on HEAD, so it is not introduced here,
  but it is inside the behaviour this change is about and the new account read does not close it.
  Detail and the fix are in the review.
- **The outcome is `finding`, medium severity.** Medium because a Stripe platform that cannot be
  migrated correctly is accepted and recorded whenever the merchant's key is restricted, and the
  merchant finds out later in the copy rather than at the point of connecting.

What upstream should be told: the account read added here does not cover listing connected
accounts, so `_has_connected_accounts` still answers "no Connect accounts" for a key that is
simply not allowed to look, and the source is accepted. Either add the Connect list to the probe
list or treat a refused list as unknown rather than as absent.

## What is in this folder

    files/base, files/head   the recording config, the bootstrap, the manifest, the added tests
                             and the 42 gold traces as they were recorded on each revision
    REVIEW.md                the review written from the comparison
    reproduce.sh             rebuilds both branches from upstream and re-runs the comparison

## Reproduce the review

    ./reproduce.sh            rebuild the branches and compare the committed traces
    RECORD=1 ./reproduce.sh   also re-run the tests and re-record

Recording needs uv, Python 3.14 and the project's Docker Compose stack running, because every
test in the manifest talks to a real PostgreSQL. Comparing the committed traces needs only Node.
