# polar: the Discord bot callback trusts a fifteen-minute-old permission check

<!-- cover:start -->
## At a glance

PR 14577 made the Discord bot install check the merchant's permission, then record the Discord server for their organization when Discord sends them back. The callback trusts the check made up to fifteen minutes earlier, so someone removed from the organization in between still attaches a Discord server to it. **Access control, web requests, SQL.** Novel, low severity; still on upstream main when reviewed.

![What goes wrong](diagrams/issue-flow.svg)

## What the recordings show

Every call, query and exception below is from the AppMap recordings committed in this folder. The boxes quote the source line behind each step. Drawn with the `appmap-diagram` skill from getappmap/skills; the notes behind them are in [`diagrams/`](diagrams/), so they can be drawn again.

**Before the change** (BASE `6252799c6`): the bot install records nothing, so a member removed mid-flow attaches nothing.

![sequence-base](diagrams/sequence-base.png)

**After the change** (HEAD `75e7d3979`, PR 14577): the permission check runs at authorize only. After the member is removed, the callback still inserts the `discord_guild_connections` row.

![sequence-head](diagrams/sequence-head.png)

## Reproduce it

```sh
./reproduce.sh            # rebuild both commits and compare the committed recordings
RECORD=1 ./reproduce.sh   # also re-run the tests and re-record
```

Full requirements and steps: [Reproduce the review](#reproduce-the-review).

---
<!-- cover:end -->

track          novel, HEAD introduced it; still on upstream main when reviewed
    upstream       polarsource/polar
    what it is     Payments and billing platform for developers: a FastAPI API over PostgreSQL with Redis
                   and S3, Dramatiq workers, a Next.js dashboard; Discord is one of the benefit
                   integrations, a merchant installs Polar's bot into their Discord server
    stack          Python 3.14, FastAPI, SQLAlchemy 2 async, PostgreSQL 16, Redis 7, MinIO, uv, pytest
                   E2E endpoint tests against the real database
    BASE           6252799c6   main before the change (committed 2026-09-17 08:58:27 UTC)
    HEAD           75e7d3979   main after the change, the merge commit of pull request 14577 (2026-09-17 09:14:14 UTC)
    PR under review "discord: record the guild connection at install": the bot authorize endpoint takes an
                   organization_id, checks products_manage for it and signs it into the OAuth state; the
                   callback inserts a discord_guild_connections row for that organization and guild
    finding        introduced by HEAD, low: the callback writes the row on the strength of the permission
                   check the authorize endpoint made up to fifteen minutes earlier, and never repeats it; a
                   state minted before the deploy gets a 500 at the callback
    queue          evlawler/appmap-rules, polar row 14577

The review of HEAD against BASE is in [REVIEW.md](REVIEW.md), written as the review the pull
request would have received before merge. This README records how it was produced, one
section per stage of the [protocol](../PROTOCOL.md). Novel track: the PR was picked from the
queue, not from a known bug, and the finding is whatever the traces showed.

## What the application does

`GET /v1/integrations/discord/bot/authorize` signs a state token and redirects the merchant to
Discord's bot-install page. Discord sends them back to
`GET /v1/integrations/discord/bot/callback?state=...&code=...`, which exchanges the code for a
token that names the guild the bot was added to, verifies the state belongs to the caller, and
redirects to the dashboard with `guild_id`. Before the PR, that guild id was only carried in the
redirect; the PR makes the server remember which organization installed which guild.

## Stage 0: prerequisites, before AppMap

- Build: `uv sync` in both worktrees, exit 0 (Python 3.14 from `.python-version`).
- The project's own tests: PostgreSQL 16 (`polar-pg`, host port 5433 since 5432 was taken),
  Redis 7 and MinIO in Docker, the MinIO buckets from `.minio/local.sh` and `.minio/configure.sh`.
  `uv run python -m pytest tests/benefit/test_endpoints.py tests/benefit/test_service.py -k discord`:
  `1 passed, 78 deselected` on both sides (`files/evidence/step0-tests-{base,head}-2026-09-22.txt`).
- App starts and answers a real request: `alembic upgrade head` on a fresh `polar` database, the
  last migration being `d38387d01757 add discord_guild_connections` from the sibling PR #14576,
  then `uvicorn polar.app:app` as `POLAR_ENV=development` against it: `GET /healthz` 200,
  anonymous `GET /v1/integrations/discord/bot/authorize` 401
  (`files/evidence/step0-request-head-2026-09-22.txt`). The testing environment leaves the
  auth and transaction middlewares to the test fixtures, which is why the server is run as
  development for this check.
- The recorded tests reach the code without mocks: Polar's endpoint tests send real requests
  through `ASGITransport` to the real app with the real middlewares, and every fixture row goes
  into the real database. Only the outbound Discord token exchange is mocked.

All four held, so AppMap was set up.

## Stage 1: where the change is

`server/polar/integrations/discord/endpoints.py`: `discord_bot_authorize` gains
`organization_id: OrganizationID` (query), calls `assert_organization_permission(...,
OrganizationPermission.products_manage)` and adds `organization_id` to the state;
`discord_bot_callback` calls `DiscordGuildConnectionRepository.create_if_absent(
UUID(decoded_state["organization_id"]), guild_id, auth_subject.subject.id)` before the redirect.
`server/polar/integrations/discord/repository.py` is new: `get_by_organization_and_guild` and
`create_if_absent`, an `INSERT ... ON CONFLICT DO NOTHING` on the partial unique index over
active rows. Three client files pass `organization_id` to the authorize URL. The model and the
migration are the sibling PR #14576, already on BASE. No test is changed or added.

## Stage 2: the baseline on BASE

**Recording depth.** `appmap.yml` (`files/appmap.yml`): `polar` with the schema, routing,
versioning and annotation-heavy modules excluded, JWT functions labelled. The Python agent
needs a bootstrap on this project (`files/appmap_bootstrap.py`, loaded from `tests/conftest.py`
when `APPMAP` is set, `files/conftest-appmap.patch`): import `appmap.sqlalchemy` first, keep the
agent's import hook away from `githubkit`, and unwrap `APIRouter.add_api_route` which the agent
otherwise wraps in a way FastAPI's route registration rejects. `appmap_shorten.py` shortens the
recording file names, which pytest's parametrised ids would otherwise push past the filesystem
limit.

**What was recorded.** The project has no test for either bot endpoint, on BASE or on HEAD, so
the baseline is the probe below: six recordings per side
(`files/evidence/base-no-agent-pytest.txt` for the outcome without the agent).

## Stage 3: apply the change

Same `appmap.yml`, bootstrap, probe, containers and agent on HEAD.

## Stage 4: review the drift and the coverage

With no project test reaching the endpoints there is no drift to compare; `covers` on the
changed symbols is empty on both sides. The change adds an authorization check at the front of a
two-step flow and a database write at the back, joined by a signed token. Stage 5 asked whether
the back step is guarded by anything but the token.

## Stage 5: go deep on that area, on both branches

`files/test_bot_connection_probe.py`, placed in `tests/integrations/discord/`, uses the project's
fixtures (`user`, `user_second`, `organization`, `user_organization`, `client`,
`@pytest.mark.auth`) and mocks only `oauth.bot_client.get_access_token`. Six scenarios:

    authorize   a member is sent to Discord with organization_id in the state
    authorize   a user outside the organization is refused
    callback    the guild is recorded for the organization
    callback    the same guild twice keeps one row
    callback    a state minted before the change (no organization_id) still completes
    callback    the member is removed from the organization between authorize and callback

BASE `5 failed, 1 passed`: no organization in the state, no refusal, no row, and the pre-change
state completes. HEAD `2 failed, 4 passed`: the pre-change state raises `KeyError:
'organization_id'`, and the callback after the member left inserts the row and redirects with
`guild_id`. Same result without the agent on both sides
(`files/evidence/{base,head}-no-agent-pytest.txt`).

## Stage 6: compare and review

`files/tree.py` prints the permission check, the token decode, the repository call and each SQL
statement against `user_organizations` and `discord_guild_connections` per recording
(`files/evidence/{base,head}-trees-2026-09-22.txt`):

    HEAD member removed   assert_organization_permission, SELECT user_organizations ... , DELETE FROM user_organizations,
                          get_decoded_token_state, create_if_absent, INSERT INTO discord_guild_connections, redirect
    HEAD old state        get_decoded_token_state, handle_operational_error          no insert, no redirect
    BASE either           get_decoded_token_state, redirect                          no insert

The review is [REVIEW.md](REVIEW.md). Two findings, both introduced by HEAD, both low: the
callback trusts the authorize-time permission for the token's fifteen-minute life, and a token
from before the deploy is a 500.

**Which stage made the bug visible.** Stage 4 had nothing to compare. Stage 5 found it by
walking the two-step flow with a membership change in the middle.

**Not an artifact of tracing.** The same probe under plain `uv run python -m pytest` gives the
same pass/fail on both sides.

## What the environment could not show

The dashboard was not run; the real Discord install page and token exchange were not called.
Nothing at HEAD reads `discord_guild_connections`, so what a wrongly attached guild would
later grant was not exercised.

## Tool limitations met

- appmap-python 3.0.1 wraps `fastapi.routing.APIRouter.add_api_route` in a way this FastAPI
  version rejects at route registration, and its import hook breaks `githubkit`; both are worked
  around in `files/appmap_bootstrap.py`.
- Parametrised test ids (`AuthSubjectFixture(subject='user', scopes={...})`) make recording file
  names longer than the filesystem allows; `files/appmap_shorten.py` renames them after the run.
- The recordings carry no HTTP server events for requests through `ASGITransport`; the route
  appears as function calls and the status is read from the probe.

## What is in this folder

    REVIEW.md                    the AppMap behavioral review, findings first
    reproduce.sh                 unattended: preflight, both worktrees installed, containers, step 0, probe under
                                 appmap-python, call tables per side (AGENT=0 for the no-agent control)
    bin/preflight.sh             dependency check run first by reproduce.sh
    files/appmap.yml             the recorder configuration
    files/appmap_bootstrap.py    agent compatibility shims for this project, loaded by the conftest patch
    files/appmap_shorten.py      shortens the recording file names after a run
    files/conftest-appmap.patch  loads the bootstrap from tests/conftest.py when APPMAP is set
    files/test_bot_connection_probe.py   the stage 5 probe
    files/manifest.yaml          gold-trace entries for the six probe scenarios
    files/tree.py                permission check, token decode, repository call and SQL per recording
    files/traces/{base,head}/    the six probe recordings per side
    files/evidence/              step 0 logs, probe output with and without the agent, call tables, dated 2026-09-22

Nothing here is sent to the upstream project. The probe and configuration are added on top
of two of its existing commits in local worktrees.

## Reproduce the review

Needs Linux x86_64 with Docker, uv, git, python3, and network to github.com, PyPI and Docker Hub.
About 15 minutes, most of it `uv sync` and the PostgreSQL image.

    git clone https://github.com/evlawler/goldtrace-examples
    cd goldtrace-examples/polar-discord-bot-callback-trusts-stale-permission
    ./reproduce.sh

Expected: `5 failed, 1 passed` on BASE, `2 failed, 4 passed` on HEAD, the two HEAD failures
being the pre-change state and the removed member. Then `AGENT=0 ./reproduce.sh` for the same
pass/fail with no agent.

Repositories, commits and pull request numbers are named. The people who wrote them are not.

Copyright 2026 Elizabeth Lawler. CC BY 4.0.
