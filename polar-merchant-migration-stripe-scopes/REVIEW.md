# AppMap Behavioral Review: the Stripe key check for a merchant migration

**Revisions:** `pr14558-head` (5dc0e9f23f) vs `pr14558-base` (d36ddec10) · **Date:** 2026-09-17 ·
**Commit:** `5dc0e9f23f` merchant migration: check the Stripe key can read the account (PR 14558)

> ⚠️ **How this review works.** Forty-two test runs were recorded on both revisions with the
> AppMap Python agent. A recording is the tree of calls a test made, the SQL it ran and the HTTP
> request and response it produced. Thirty-four come from the project's own suite and are the
> baseline. Eight were written at stage 5 of the protocol, after the first comparison showed that
> no baseline recording reaches the code this change touches. Timing and generated values are
> excluded from the comparison, so every difference below is a real difference in what ran. Two
> caveats, stated once. Four baseline entries were dropped before the comparison because they did
> not record the same way twice on one revision, and two further entries were re-recorded on the
> same revision on later passes, so the two non-focused traces the comparison reports as changed
> are recording noise rather than behaviour. The eight added tests assert the head revision's
> behaviour, so three of them fail on the base revision by design and their recordings are the old
> behaviour.

## What the change does

A merchant who wants to move their business from Stripe to Polar hands over a Stripe API key.
Polar checks the key can read what the migration needs, records a migration, and copies the data.
This change adds one more check, that the key can read the Stripe account itself, and changes the
answer a merchant gets when it cannot. Before the change that merchant was told "We couldn't
verify the Stripe key right now. Please try again." with HTTP 502, which is the answer for a
Stripe outage. After the change they are told the key is missing access to "All accounts" with
HTTP 400, together with any other missing permission. The change also refuses a live key in a
test environment and vice versa, and reworks the wording of the other messages.

## Summary

| Severity | Findings | Action required |
| --- | --- | --- |
| 🔴 High | 0 | none |
| 🟡 Medium | 1 · a key that cannot list Connect accounts lets a Stripe platform through the check that is supposed to reject it (#1) | not introduced here, worth fixing in the same area |
| 🟢 Low | 0 | none |

Not merge blocking. The change is correct and fixes a real dead end for the merchant. The one
finding is a hole in the same check that this change does not close.

## Findings

### 1 · 🟡 MEDIUM — a merchant on a Stripe platform account is accepted for migration when their key cannot see the platform

**File:** [server/polar/merchant_migration/adapters/stripe.py:162](server/polar/merchant_migration/adapters/stripe.py)
`_has_connected_accounts` · **Evidence:** focused trace
`TestConnectKey::test_connect_read_denied_hides_the_connect_blocker`, on both revisions

**Background.** Some Stripe merchants are platforms: they have Connect accounts underneath them,
and other businesses sell through them. Polar can only copy data that belongs to the platform
account itself, so a source with Connect accounts is deliberately refused at the moment it is
connected, by `account_blockers` in `precheck.py`. Whether the source has Connect accounts is
answered by `_has_connected_accounts`, which asks Stripe to list one connected account.

```
merchant posts a Stripe key
      |
      v
verify_scopes: customers, products, prices, subscriptions, payment methods,
               subscription write, and (new here) read the account
      |
      +-- any refused -> HTTP 400 "missing access to: ..."   [tested]
      |
      v
get_source_account: read the account   +   list connected accounts
                                            |
                        key allowed to list -+-> one found -> HTTP 400 refused  [tested]
                                            |
                        key refused to list -+-> treated as none
                                                 |
                                                 v
                                        migration recorded, HTTP 201   [the finding]
```

**What is right.** With a key that can list Connect accounts, a platform source is refused with
HTTP 400 and nothing is written, on both revisions. The new account read is also correct in
itself: the permission it needs is now asked for up front rather than discovered later.

**What is off.** A merchant whose key is restricted so that it cannot list connected accounts is
told their migration has been created, HTTP 201, and the row is written. The recording shows the
insert into `merchant_migrations` and no refusal. The reason is that `_has_connected_accounts`
catches every Stripe error and answers "no connected accounts", so a key that is not allowed to
look is indistinguishable from a platform that has none. The account read added by this change
does not cover it, because listing connected accounts is a different Stripe permission from
reading the account. The merchant then discovers the problem during the copy, with a half
migrated business, instead of at the point of connecting. This is on the base revision too, so it
is not introduced here, but it sits inside the behaviour this change is about.

**Fix.** Either add the Connect account list to the probes in `verify_scopes`, so a key that
cannot look is refused like any other missing permission, or keep the call where it is and have a
refused list mean "unknown" rather than "none", which then refuses the source. The regression
test is the one already in this case:

```python
async def test_connect_read_denied_hides_the_connect_blocker(...) -> None:
    _stripe(mocker, denied={"accounts.list"}, connected_accounts=1)
    response = await client.post("/v1/merchant-migrations/", json=_body(organization))
    assert response.status_code == 400
```

## Checks performed

| Check | Result | Note |
| --- | --- | --- |
| Recorded behaviour compared | ⚠️ 10 changed, 0 new, 0 removed of 42 | eight are the focused traces of the changed check. The other two are an OAuth2 test and a subscription seat test whose call lists and query counts are identical, and which also change between two recordings of one revision |
| Behaviour changed in code the pull request did not touch | ✅ none | every changed call in the focused traces is the scope check or the code it stops calling |
| Places that should have the check but do not | 🟡 → #1 | the new permission check does not cover listing Connect accounts, which is the one check that rejects a platform source |
| Tests and recordings for the new behaviour | ✅ after stage 5 · ❌ before it | the pull request ships unit tests for the adapter. No test in the project drove the endpoint, and no baseline recording reached it |
| Database queries | ✅ no new query pattern | a refused key runs fewer queries because nothing is written. The one extra select in a refused case is the test reading the table back |
| HTTP responses | ⚠️ intended | the same request that answered 502 on base answers 400 on head, with the missing permission named. No other status changed |
| Intended changes confirmed by a recording | ✅ | on head the recording contains `_probe_account_read` inside the scope check, and the refused case never reaches the source account step or the insert |
| Existing defect on the base revision | reported, not scored | finding #1 fails on both revisions and is not counted against the change |

<details>
<summary><b>Review detail</b>: features, coverage, labels, drift</summary>

### Feature list

1. **Probe the account read** with a new "All accounts" entry in `StripeAdapter.verify_scopes`.
2. **Answer a missing account read as a missing permission**, HTTP 400, instead of as a Stripe
   outage, HTTP 502.
3. **Report every missing permission in one answer**, so a key missing two hears about both.
4. **Refuse a key whose mode does not match the environment**, a live key in test and the reverse.
5. **Keep a connection error a connection error**, so a genuine Stripe outage still answers 502.

### Coverage matrix

| Feature | Covered by | Status |
| --- | --- | --- |
| Account read probed | `TestConnectKey::test_stripe_reads_per_connection` | ✅ added at stage 5 |
| Missing account read answered as a client error | `TestConnectKey::test_key_without_account_read_is_a_client_error` | ✅ added at stage 5, fails on base, and it is the drift |
| Nothing written for a refused key | `TestConnectKey::test_key_without_account_read_persists_nothing` | ✅ added at stage 5 |
| Two missing permissions in one answer | `TestConnectKey::test_key_missing_two_permissions_reports_both` | ✅ added at stage 5, fails on base |
| A fully scoped key connects and is stored | `TestConnectKey::test_fully_scoped_key_connects` | ✅ added at stage 5 |
| Missing subscription write refused | `TestConnectKey::test_key_without_subscription_write_is_rejected` | ✅ added at stage 5 |
| A platform source refused | `TestConnectKey::test_source_with_connect_accounts_is_rejected` | ✅ added at stage 5, passes on both |
| **A platform source refused when the key cannot look** | **fails on both revisions** | ❌ **uncovered** → #1 |
| **Live and test key mode against the environment** | **nothing, on either revision** | ❌ **uncovered**, the endpoint under test runs in one environment, so the mismatch cannot be driven from it |
| **The copy itself, after the migration is recorded** | **nothing, on either revision** | ❌ **uncovered**, out of trace scope, it needs a real Stripe account |

### Suggested labels

- **`io.http`** — [server/polar/merchant_migration/adapters/stripe.py:70](server/polar/merchant_migration/adapters/stripe.py) `verify_scopes` — every probe is a call to Stripe, and labelling them makes the number of outbound calls per connection visible in a comparison.
- **`security.authorization`** — [server/polar/merchant_migration/precheck.py](server/polar/merchant_migration/precheck.py) `account_blockers` — this is the decision that refuses a source, and finding #1 is exactly a case of it silently not firing.

### Behavioural drift

The intended drift is all in the eight focused traces. On head each connection contains
`_probe_scope` around every probe and a new `_probe_account_read`, and the two refused cases stop
before the source account step, so the calls that follow it and the insert into
`merchant_migrations` are absent. The subsystems around it held still: no baseline trace changed
in a way that survives a same revision re-recording, no query pattern was added anywhere, and no
authentication or transaction boundary moved. No trace is new to the project outside the eight
added here.

### Size and what this cost

The server application is 1,052 Python files and about 186,900 lines, with 399 test files and
7,939 tests. The baseline is the project's own tests, thirty-eight recorded and thirty-four kept
after four were dropped for not recording the same way twice on one revision, and no test was
written for the baseline. They cover roughly a third to a half of the behaviour that matters and
none of the merchant migration endpoint. Eight tests were added, and all eight are worth keeping,
since they are the only tests anywhere that drive the connection endpoint rather than the adapter
in isolation, and one of them is the regression test for #1.

</details>

## Setup notes

Recording is the AppMap Python agent, in an ordinary clone rather than a linked worktree, because
the agent collects no git metadata inside one. Bootstrapping it on this project needed a small
test time shim for the ORM, the GitHub client and the web framework. The eight added tests drive
`/v1/merchant-migrations/` through the project's own client and fixture helpers against the
PostgreSQL, Redis and object storage containers in the project's Compose stack. The only fake is
Stripe itself, replaced by explicit typed resource classes with a call recorder and a set of
denied calls, so a restricted key can be expressed exactly. No part of the application under
review is mocked.

Copyright 2026 Elizabeth Lawler. CC BY 4.0.
