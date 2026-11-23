# AppMap behavioral review: polar 14577, record the guild connection at install

    BASE   6252799c6   main before the change
    HEAD   75e7d3979   the merge commit of pull request 14577
    scope  server/polar/integrations/discord/endpoints.py (discord_bot_authorize, discord_bot_callback),
           server/polar/integrations/discord/repository.py (DiscordGuildConnectionRepository, new),
           three client files that pass organization_id to the authorize URL
    traces files/traces/{base,head}, recorded with appmap-python 3.0.1 from the project's pytest rig
           against PostgreSQL 16, Redis 7 and MinIO in Docker

## Findings

### 1. The callback records a guild for an organization the user has already left (introduced by HEAD)

Severity: low. `GET /v1/integrations/discord/bot/authorize?organization_id=...` now checks
`OrganizationPermission.products_manage` for the organization and puts the organization id into
the signed state token. `GET /v1/integrations/discord/bot/callback?state=...` then reads the
organization id back out of the token and inserts a `discord_guild_connections` row for it. The
callback checks that the token belongs to the caller and that `auth_type` is `bot`, and nothing
else: the permission is not looked at again. The token is valid for fifteen minutes
(`polar.kit.jwt.DEFAULT_EXPIRATION`), so a member who is removed from the organization after
starting the flow, or who starts it knowing they are about to be removed, still attaches a
Discord server to that organization. Low because the row is only written by HEAD and read by
nothing yet in this revision, and because it is the caller's own guild that gets attached, not
someone else's; it becomes the record that later Discord benefit code trusts, which is the
reason the PR adds it.

What the traces show. The probe authorizes as a member of the organization, deletes the
`user_organizations` row, then completes the callback with the same state
(`files/traces/head/...test_member_removed_after_authorize_cannot_finish...appmap.json`, call
table in `files/evidence/head-trees-2026-09-22.txt`):

    service.assert_organization_permission
        SQL  SELECT user_organizations.organization_id FROM user_organizations JOIN organizations ...
    SQL  DELETE FROM user_organizations
    endpoints.get_decoded_token_state
    DiscordGuildConnectionRepository.create_if_absent
        SQL  INSERT INTO discord_guild_connections (organization_id, guild_id, user_id, id, created_at) ...
    http.add_query_parameters
    SQL  SELECT discord_guild_connections.organization_id, ...

The membership query runs once, before the delete; between `get_decoded_token_state` and the
insert there is no query against `user_organizations` and no call into `polar.authz`. The
response is the success redirect with `guild_id`, and the probe's final select returns the row
(`AssertionError: assert [DiscordGuildConnection(id=...)] == []`). On BASE the same sequence
inserts nothing, since BASE records nothing (`files/traces/base/...`): `get_decoded_token_state`,
the redirect, an empty select. The same result without the agent
(`files/evidence/head-no-agent-pytest.txt`, `base-no-agent-pytest.txt`).

The fix is one call in the callback, after the token is verified: `assert_organization_permission`
for `decoded_state["organization_id"]`, as the authorize endpoint does. The callback on upstream
main at the time of writing (after #14590, #14596, #14632, #14725) still has no such call.

### 2. A state token minted before the deploy gets a 500 at the callback (introduced by HEAD, transient)

Severity: low. The BASE authorize endpoint signs `{auth_type, user_id, return_to}`. The HEAD
callback does `UUID(decoded_state["organization_id"])` with no default, so a user who was sent to
Discord by BASE and comes back to HEAD gets `KeyError: 'organization_id'`
(`polar/integrations/discord/endpoints.py:136`), which the operational-error middleware does not
recognise and re-raises as a 500. The window is the token lifetime, fifteen minutes after the
deploy. The trace (`files/traces/head/...test_state_minted_before_the_change...`):

    endpoints.get_decoded_token_state
    operational_errors.handle_operational_error

with no insert and no redirect. The same token on BASE completes with the `guild_id` redirect
(`5 failed, 1 passed`: this is the one that passes). A `KeyError` is the kind Sentry pages on;
the project's own convention is a status-coded `PolarError`. Noted at low because it fixes
itself within fifteen minutes and affects only users mid-flow at deploy time.

### Intended behaviour confirmed

- A user who is not a member of the organization is refused at authorize on HEAD:
  `assert_organization_permission`, the `select_accessible_org_ids` query, `polar_exception_handler`,
  403. On BASE the same user is sent to Discord (303), since BASE takes no organization.
- A member is sent to Discord with the organization id in the signed state (303, state decodes
  with `organization_id`).
- Completing the callback twice for the same guild leaves one active row: two
  `INSERT INTO discord_guild_connections` with `ON CONFLICT DO NOTHING` on the partial unique
  index, one row selected afterwards.
- The migration from the sibling PR #14576 (`d38387d01757 add discord_guild_connections`) applied
  cleanly on a fresh database during step 0 and the table is written and read by the traces above.

## Coverage

Symbols changed by the PR and reached by the recordings: `discord_bot_authorize` (both sides),
`discord_bot_callback` (both sides), `DiscordGuildConnectionRepository.create_if_absent` (HEAD),
`assert_organization_permission` from the authorize path (HEAD). The project has no test for
either Discord bot endpoint at BASE or HEAD; the PR adds none. Every recording here is the
stage 5 probe. `DiscordGuildConnectionRepository.get_by_organization_and_guild` is added by the PR
and called by nothing in this revision, so it is not reached.

## Limits of this review

- The recordings carry no HTTP server events for requests sent through the project's
  `httpx.AsyncClient` on `ASGITransport`; the route appears as its function calls and the
  response status is read from the probe assertions.
- The Discord token exchange (`oauth.bot_client.get_access_token`) is mocked to return a guild
  id; the guild is not a real Discord server.
- What later code does with a `discord_guild_connections` row was not exercised, since nothing
  reads it at HEAD.
