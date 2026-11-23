# AppMap Behavioral Review: OAuth state tokens signed with the JWKS key

**Revisions:** `pr14596-head` (255148e1aa) vs `pr14596-base` (822463c150) · **Date:** 2026-09-17 ·
**Commit:** `255148e1aa` jwt: sign state tokens with the JWKS key (PR 14596, merged 17 Sep 2026)

> ⚠️ **How this review works.** Forty-seven test runs were recorded on both revisions with the
> AppMap Python agent. A recording is the tree of calls a test made, the HTTP requests and
> responses it produced, the security decisions it reached and the SQL it ran. Thirty-eight come
> from the project's own suite and make up the baseline. Nine were added at stage 5 of the
> protocol, after the first comparison showed exactly one baseline recording reaching the token
> code and nothing able to judge what the token became. Timing and data values are excluded from
> the comparison, so every difference below is a real difference in what ran. One caveat, stated
> once. Each recording was made twice on a single revision first, and three traces that differed
> between those two runs are treated as recording noise rather than drift, as set out in the
> drift section.

## What the change does

When someone connects Slack, Discord or a GitHub account to Polar, or links an account in the
customer portal, the server sends the browser off to that provider and gives it a small signed
note to carry back. The note says which integration this is, who asked for it, and where to send
the person afterwards, and the signature is what stops anyone editing it on the way. Until this
change the note was signed with the application's own secret. The change signs it instead with
the key the platform already publishes for identity tokens, whose private half sits in the
hosted key service in production and sandbox and never enters the application.

## Summary

| Severity | Findings | Action required |
| --- | --- | --- |
| 🔴 High | 0 | none |
| 🟡 Medium | 0 | none |
| 🟢 Low | 2 · issuing a state token now costs a key service call on a user facing redirect (#1), and state tokens are signed with the same key as identity tokens (#2) | note the first in the runbook, and take a view on key separation |

Safe to merge. The change is deliberate, does what it claims, and is safe in both directions of a
release, with a token minted by the old code accepted by the new and the reverse both recorded
rather than argued.

## Findings

### 🟢 Low

- **1** · Handing out a state token now requires a network round trip to the hosted key service —
  [server/polar/kit/jwt.py](server/polar/kit/jwt.py) — the recordings show one signing call per
  token and no extra chatter, which is the intended shape, but it sits on the first click of
  every connect flow, where the old symmetric signing could not fail at all. The call is bounded
  at three seconds to connect and five to read and retried up to three times, so a bad day at the
  key service is about twenty four seconds before the person sees an error, and it happens before
  they ever reach the provider. Low because the bound is real, the platform already depends on
  that service for identity tokens, and the timeout arithmetic is read from the source rather
  than measured. Worth a line in the runbook saying a key service outage now breaks the start of
  every integration connect flow, not just token issuance. Related and also read rather than
  measured: the blocking signer is called through a worker thread so the event loop is not held,
  and the default thread pool is finite, so every connect flow takes a slot for the duration of
  the call.
- **2** · A state token is signed with the same key as the platform's identity tokens —
  [server/polar/kit/jwt.py](server/polar/kit/jwt.py) — two recordings, one of an identity token
  and one of a state token, show the same signer and the same key identifier, and only a type
  claim inside distinguishes them, with the state token carrying no issuer and no audience. A
  correctly written OpenID client checks both and would reject a state token, and nothing in the
  recordings shows this being exploited, which is why it is low. The consequence worth deciding
  on is rotation: the state token key cannot be rotated on a different schedule from the identity
  token key while both come from one signer.

## Checks performed

| Check | Result | Note |
| --- | --- | --- |
| Recorded behaviour compared | ⚠️ 10 changed, 0 new, 0 removed of 47 | nine stage 5 traces and the one baseline trace that reaches the token code. Three further traces the first comparison flagged are recording noise, see the drift section |
| Behaviour changed in code the pull request did not touch | ✅ none | no authentication or authorization step moved, the same dependencies run in the same order on both revisions, and the three rejection paths fail in the same place with the same status |
| Places that should have the check but do not | ✅ none | the verification side accepts both signing schemes deliberately, which is what makes the release reversible, and it still rejects an unpublished key, a wrong type and an expired token |
| Tests and recordings for the new behaviour | ✅ after stage 5 · ❌ before it | the single baseline trace that reaches the token code shows the signer appearing and cannot say what the token became |
| Database queries | ✅ clean | across all forty-seven entries there is no new and no removed SQL, and no statement text differs |
| HTTP responses | ✅ clean | no route, status code or response shape differs. The one new outbound call is the signing call in #1 |
| Intended changes confirmed by a recording | ✅ | the issued token moves from the application secret with no key identifier to RS256 with the published key's identifier, and verifies against the key served at the published key set |
| Existing defect on the base revision | none found | the base signing scheme is sound, and both findings are consequences of the new one |

<details>
<summary><b>Review detail</b>: features, coverage, labels, drift</summary>

### Feature list

1. **Sign state tokens with the published key** rather than the application secret.
2. **Keep accepting tokens signed the old way**, which is what makes the deploy safe.
3. **Do the signing off the event loop**, through a worker thread.

### Coverage matrix

| Feature | Covered by | Status |
| --- | --- | --- |
| The shape of an issued token | `test_header_and_claims` | ✅ added at stage 5, differs by design between revisions |
| It verifies against the published key set | `test_verifiable_with_a_published_key` | ✅ added at stage 5, skipped on base since there is no key identifier |
| A token survives the round trip through the callback | `test_round_trip_through_the_callback` | ✅ added at stage 5, 303 to the return address on both |
| Deploy safety, an old token accepted by the new code | `test_token_signed_with_the_application_secret` | ✅ added at stage 5, accepted on both |
| Rollback safety, a new token accepted by the old code | `test_token_signed_with_the_current_jwks_key` | ✅ added at stage 5, accepted on both |
| Wrong type, expired, and unpublished key are rejected | `test_token_of_another_type_rejected`, `test_expired_token_rejected`, `test_token_signed_with_an_unpublished_key_rejected` | ✅ added at stage 5, 400 on both |
| Key service calls per issued token | `test_kms_calls_per_issued_token_in_a_hosted_environment` | ✅ added at stage 5, one signing call and no public key fetch → #1 |
| The token code from the application's own flows | one baseline recording, the Slack callback test | ⚠️ it shows the signer appearing and nothing about the token |
| **The other integrations and the customer portal** | **no focused recording** | ❌ **uncovered** — they share the same token code, and only Slack was driven end to end |
| **Behaviour under key service failure or load** | **no recording** | ❌ **uncovered**, the timeout and thread pool remarks in #1 are read from the source |

### Suggested labels

- **`crypto.sign`** — `polar.kit.jwt.encode` — the whole change is which key signs, and labelling the signer is what makes that a one line difference in the comparison rather than a tree of coroutine events.
- **`http.client`** — the hosted signer's calls — #1 exists only because the recording shows a network call appearing where there was none, and counting those calls per issued token is the evidence.

### Behavioural drift

The intended drift is the signer changing, in nine stage 5 recordings and one baseline recording.
Around it, no query changed, no interface changed, and no authentication or authorization step
moved. The hosted signer fetches the public half of the key once and keeps it, and the signer
itself is cached for the life of the process, so a busy server does not refetch per request. The
recording confirms one signing call and no fetch for a single issued token.

Two classes of apparent change are not drift. Three recordings the first comparison flagged
differ only in the order of two eager loading queries that the ORM issues for one statement, and
rerecording those tests on a single revision reproduces the same difference, so it is non
determinism in the recording. This is worth saying plainly: without the stability rerun, three of
the thirteen changed traces would have looked like the change touching subscriptions, which it
does not. Separately, making the encode and decode functions asynchronous adds coroutine return
events to the call tree, and in the expired token recording the exception appears once on head
where it appeared twice on base, because it is now reraised across a thread boundary. The
endpoint answers 400 on both and no session is created on either, so that is shape rather than
behaviour.

### Size and what this cost

The server application is 1,052 Python files and about 186,900 lines, with 399 test files and
7,939 tests. The baseline is thirty-eight recordings from tests the project already had, none
added for it, chosen from a full recorded run by keeping the traces that covered the most
distinct application functions. They cover roughly a third to a half of the behaviour that
matters, strong on checkout, subscriptions, orders, payments and the OAuth2 provider, thin on the
integrations and the customer portal, and one recording deep on the token code this change is
about. Nine tests were added, and six are worth keeping permanently: the shape of an issued
token, verification against the published key set, the two compatibility directions, and the
expired and wrong type rejections. The two compatibility tests are the most valuable, because
they are the only automated statement anywhere in the project that a deploy and a rollback of a
signing change are safe. The key service call count is worth keeping as long as the hosted signer
exists.

</details>

## Setup notes

Recording is the AppMap Python agent, in an ordinary clone rather than a linked worktree, because
the agent collects no git metadata inside one. Bootstrapping it on this project needed a small
test time shim for the ORM, the GitHub client and the web framework. The nine added tests live in
`server/tests/kit/test_jwt_state_token_focused.py` and drive the real Slack authorize and
callback endpoints through the project's own client and fixture helpers, against the PostgreSQL,
Redis and object storage containers in the project's Compose stack. The only fake is the hosted
key service, replaced by a local RSA key with a call counter so the calls made per issued token
can be counted. No part of the application under review is mocked.

Copyright 2026 Elizabeth Lawler. CC BY 4.0.
