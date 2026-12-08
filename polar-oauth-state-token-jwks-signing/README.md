# polar: OAuth state tokens signed with the JWKS key

<!-- cover:start -->
## At a glance

PR 14596 moved OAuth state tokens (the token that remembers who is connecting Slack, Discord or GitHub) from signing with the app secret to the platform's published JWKS key, held in Amazon KMS in production. Two low findings: every connect flow now starts with a network call to the key service, and state tokens share the identity-token key, so the two cannot be rotated separately. **Cryptography, web requests (KMS).** Novel, low.

![What goes wrong](diagrams/issue-flow.svg)

## What the recordings show

Every call, query and exception below is from the AppMap recordings committed in this folder. The boxes quote the source line behind each step. Drawn with the `appmap-diagram` skill from getappmap/skills; the notes behind them are in [`diagrams/`](diagrams/), so they can be drawn again.

**Before the change** (BASE `822463c150`): the state token is encoded and signed locally with the application secret.

![sequence-base](diagrams/sequence-base.png)

**After the change** (HEAD `255148e1aa`, PR 14596): `encode` now asks for the platform signer and signs with the JWKS key: in production, a KMS call per token.

![sequence-head](diagrams/sequence-head.png)

## Reproduce it

```sh
./reproduce.sh            # rebuild both commits and compare the committed recordings
RECORD=1 ./reproduce.sh   # also re-run the tests and re-record
```

Full requirements and steps: [Reproduce the review](#reproduce-the-review).

---
<!-- cover:end -->

track          novel, HEAD introduced it (low, design and cost findings); blind review of a feature PR
    upstream       polarsource/polar
    what it is     payment and merchant of record platform: a FastAPI server over PostgreSQL,
                   with OAuth2 as a provider, OAuth clients for Slack, Discord and GitHub, a
                   customer portal, subscriptions, orders and a background worker
    stack          Python 3.14, FastAPI, SQLAlchemy 2 over PostgreSQL, Redis, MinIO, uv
    BASE           822463c150   jwt: verify tokens signed with the JWKS key (#14595)
    HEAD           255148e1aa   jwt: sign state tokens with the JWKS key (#14596)
    merged         17 Sep 2026
    pull request   14596 "jwt: sign state tokens with the JWKS key", 10 files
    known bug      none reported

Provenance: this case was produced in the goldtrace-foresight trials (16 to 20 Sep 2026) and copied
here unchanged. Unlike the fineract and Stirling 7806 cases, it has not been rerun on a clean machine
and has no control run without the AppMap agent attached. The reproduce script is the one that was
used at the time; treat its expected output as recorded, not re-verified.

This is a foresight trial. The protocol in [../PROTOCOL.md](../PROTOCOL.md) was run as the reviewer
of a merged pull request with no reported defect. The review is in [REVIEW.md](REVIEW.md).

## What the application does

When a merchant connects Slack, Discord or a GitHub account, or when a customer links an account
in the customer portal, the server sends the browser to the other provider and has to remember
what the person was doing. It does that with a state token: a short lived JSON Web Token carrying
the integration id, the subject id and the address to return to, handed to the provider as the
`state` parameter and handed back to the server on the callback. The server has to be able to
prove the token is the one it issued, because the values inside it decide which account the
connection is attached to.

Separately, the platform already signs OAuth2 id_tokens and its SSO client assertion with a key
pair whose public half is published at `/.well-known/jwks.json`. In production and sandbox the
private half lives in the hosted key service, Amazon KMS, and never enters the process. Locally
and in tests a key set in configuration is used instead.

## What the change does

Until this change, state tokens were signed symmetrically with the application secret. The
previous pull request, 14595, taught the verifier to accept tokens signed with the published key
as well as with the secret. This change switches the issuing side over: `polar.kit.jwt.encode`
now builds the claims and signs them through `sign_jws(get_signer())`, so a state token is an
RS256 token carrying the key id of the published key. Because signing and verification can now
block, `encode` and `decode` become asynchronous and push the work to a worker thread, which
makes `build_authorize_url` and `decode_state` on the Slack service asynchronous too.

## Stage 1: what was known

The pull request number, its title, the two commits, and that it is ten files. The description and
the diff were not read until stage 4.

## Stage 2: the baseline, on BASE

Recording had to be set up from nothing for this project, which is the first Python one in the
series. The AppMap Python agent attaches through `appmap-python pytest`, `appmap.yml` records the
`polar` package in full, and a small bootstrap module imported from `tests/conftest.py` when
`APPMAP` is set does three things the agent does not do by itself: it imports the SQLAlchemy
listener so recordings contain SQL, it imports githubkit with the agent's import observer
detached, because the agent wraps a classmethod the library installs on the import path and
calling it fails on Python 3.13 and later, and it unwinds the agent's FastAPI hook, which reads
the endpoint as a positional argument that this codebase always passes by keyword. Sixteen
modules are excluded in `appmap.yml`, all of them for the same reason: Python 3.14 evaluates
annotations lazily and the agent's wrapper forces them, so a module annotated with a name that
only exists for type checking fails to import when it is instrumented. Recording file names had
to be shortened to a hash, because a parametrised pytest id in this suite exceeds the file name
limit.

The suite has 7,939 tests. They were recorded, and the recordings were then narrowed to the set
that covers the most distinct application functions for the fewest traces: 38 recordings, listed
in `gold_traces/manifest.yaml`, spanning checkout, orders, subscriptions, payments, refunds,
disputes, customers, customer sessions, meters, benefits, license keys, webhooks, the OAuth2
provider including the id_token, organizations, users, magic links and the worker. No test was
added for the baseline. Two tests were dropped from it because they did not record the same way
twice.

The whole baseline runs against the real engine: PostgreSQL in the project's own Docker Compose
stack, with Redis and MinIO beside it, no mocked database anywhere.

## Stage 3: the change applied

The same setup and the same 38 entries on HEAD. Both revisions recorded clean.

Stability was checked before anything was read as drift, and it mattered here. Re-recording two
subscription entries on the same revision produces a recording that differs from the stored one:
two eager loading queries that SQLAlchemy issues for the same statement swap places. That is
non determinism in the recording, not behaviour, and the three subscription traces the comparison
reports as changed at stage 4 are exactly this.

## Stage 4: the drift and the coverage, before adding anything

The comparison of the two baselines: 13 of 47 entries changed, no new or removed SQL query, no
API change, no scanner finding. Of those 13, nine are the focused entries described in stage 5,
three are the subscription orderings above, and one is real: the Slack callback test, which is the
only test in the whole baseline that reaches `polar.kit.jwt` at all. On BASE it records `encode`
and nothing else. On HEAD the same recording contains `get_signer`, `load_jwks`, `sign_jws`,
`LocalSigner.sign` on the issuing side and `get_published_signers`, `LocalSigner.public_jwk` on the
verifying side.

So the coverage answer is one recording of 38, and that one recording only shows that the new path
runs. It says nothing about what the token looks like, whether anything else can verify it, what
happens to tokens issued before the change, or what the hosted key service is asked to do.

The behaviours the change touches and the baseline does not pin:

1. What an issued state token now is: its algorithm, its key id, its claims.
2. Whether it verifies against the key the server publishes.
3. Whether a token issued by the old code is still accepted, which is what a deploy needs.
4. Whether a token issued by the new code is accepted by the old code, which is what a rollback
   needs.
5. What the hosted key service is asked to do per issued token, since signing moved from an
   in process HMAC to a network call.
6. That the rejections still reject: wrong type, expired, signed by a key that is not published.

## Stage 5: going deep on those behaviours, on both revisions

Nine tests were added in one file, `tests/kit/test_jwt_state_token_focused.py`, and the same file
was recorded on both revisions. They drive the real Slack authorize and callback endpoints over
the real database, read the state out of the redirect the server returns, and feed states back to
the callback. Nothing calls `polar.kit.jwt` directly, because its signature changes between the
two revisions and the point is to run one file on both.

Two tests skip on BASE rather than fail, because the behaviour they describe only exists on HEAD:
the header and key id of an issued token, and verifying an issued token against the published key
set. Everything else runs on both.

The hosted key service is the one thing that is faked, with a local RSA key standing in for KMS
and a counter on the calls, and the environment switched to sandbox so the hosted signer is
chosen. That is the boundary this project cannot reach in a test. It is also the only fake in the
case.

## Stage 6: what was found, and by which stage

- **The stage 2 baseline saw the path but could not judge it.** One recording of 38 reaches the
  changed code, and all it showed was new calls appearing. Everything below came from the stage 5
  tests.
- **The change does what it says.** On HEAD the state token the authorize endpoint hands out is
  RS256, carries the key id of the published key, keeps the same claims, and verifies against a
  key published at `/.well-known/jwks.json`. On BASE it is signed with the application secret and
  carries no key id.
- **Deploying it and rolling it back are both safe, and this was run rather than reasoned.** A
  token signed with the application secret is still accepted on HEAD, so tokens in flight when the
  change ships survive. A token signed with the published key is accepted on BASE as well, which
  is what pull request 14595 was for, so a rollback does not strand the tokens issued in between.
- **Every rejection still rejects, on both revisions.** A token of another type, an expired token
  and a token signed with a key that is not published are all refused with 400 and no session is
  created.
- **Finding: in a hosted environment, issuing a state token now costs a call to the key service
  on the request path.** The recordings show exactly one `sign` call per issued token and no
  public key fetch, which is the good case and the one the design intends, and it is still one
  network round trip that the symmetric signing it replaces did not need. It is bounded at three
  seconds to connect and five to read with three attempts, so roughly twenty four seconds worst
  case, and it lands on every connect flow: Slack, Discord, the GitHub repository benefit and the
  customer portal account link. If the key service is slow or unavailable, those flows stop at the
  first redirect rather than at the callback.
- **Observation, not a defect in this change: the state token is now signed with the same key as
  the OAuth2 id_token.** The baseline recording of the id_token test and the focused recording of
  an issued state token contain the same signer and the same key id. Only the `type` claim
  separates the two kinds of token, and the state token carries no issuer or audience. Nothing in
  the recordings shows this being exploited, and a verifier that checks issuer and audience, as an
  OpenID client must, would reject a state token.
- **What was ruled out.** No SQL query was added or removed anywhere in the 47 entries, no HTTP
  contract changed, no authentication or authorization step moved, and no transaction boundary
  changed. The three subscription recordings the comparison flagged are eager loading query order
  that varies between two runs of the same revision.
- **The outcome is `finding`, low severity.** Low because the change is correct, safe to deploy
  and safe to roll back, and the one cost it adds is a bounded dependency on a service the
  platform already depends on for id_tokens, moved onto a user facing redirect.

What upstream should be told: issuing a state token now depends on the hosted key service on the first click of every connect flow, which is worth a runbook line, and the state token shares the identity token key, so the two cannot be rotated apart.

## What is in this folder

    files/base, files/head   the recording config, the bootstrap, the manifest, the added test
                             and the 47 gold traces as they were recorded on each revision
    REVIEW.md                the review written from the comparison
    reproduce.sh             rebuilds both branches from upstream and re-runs the comparison

## Reproduce the review

    ./reproduce.sh            rebuild the branches and compare the committed traces
    RECORD=1 ./reproduce.sh   also re-run the tests and re-record

Recording needs uv, Python 3.14 and the project's Docker Compose stack running, because every test
in the manifest talks to a real PostgreSQL. Comparing the committed traces needs only Node.
