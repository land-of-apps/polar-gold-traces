# polar gold trace examples

<!-- cover:start -->
## The issues in this repository

Each issue has its own folder with its own README and `reproduce.sh`. Pick one, open its folder, and follow "Reproduce it". The pictures are drawn from the recordings in that folder.

### [polar: the Discord bot callback trusts a fifteen-minute-old permission check](polar-discord-bot-callback-trusts-stale-permission/)

PR 14577 made the Discord bot install check the merchant's permission, then record the Discord server for their organization when Discord sends them back. The callback trusts the check made up to fifteen minutes earlier, so someone removed from the organization in between still attaches a Discord server to it. **Access control, web requests, SQL.** Novel, low severity; still on upstream main when reviewed.

[![What goes wrong](polar-discord-bot-callback-trusts-stale-permission/diagrams/issue-flow.svg)](polar-discord-bot-callback-trusts-stale-permission/)

<details><summary>Show the before and after traces</summary>

**Before the change** (BASE `6252799c6`): the bot install records nothing, so a member removed mid-flow attaches nothing.

![sequence-base](polar-discord-bot-callback-trusts-stale-permission/diagrams/sequence-base.png)

**After the change** (HEAD `75e7d3979`, PR 14577): the permission check runs at authorize only. After the member is removed, the callback still inserts the `discord_guild_connections` row.

![sequence-head](polar-discord-bot-callback-trusts-stale-permission/diagrams/sequence-head.png)

</details>

Reproduce: [polar-discord-bot-callback-trusts-stale-permission/](polar-discord-bot-callback-trusts-stale-permission/) (see its README).

### [polar: the Stripe key check for a merchant migration](polar-merchant-migration-stripe-scopes/)

Polar refuses to migrate a Stripe platform (an account with Connect accounts under it). If the merchant's restricted key cannot list Connect accounts, the check reads "refused" as "none" and records the migration with HTTP 201. PR 14558 improved the key check but does not close this. **Web requests (Stripe), SQL, resiliency.** Novel, medium; latent on both commits.

[![What goes wrong](polar-merchant-migration-stripe-scopes/diagrams/issue-flow.svg)](polar-merchant-migration-stripe-scopes/)

<details><summary>Show the before and after traces</summary>

**Before the change** (BASE `d36ddec10`): the Connect list is refused, read as none, and the migration is inserted.

![sequence-base](polar-merchant-migration-stripe-scopes/diagrams/sequence-base.png)

**After the change** (HEAD `5dc0e9f23f`, PR 14558): the new account read runs, but the Connect list is still read the same way and the migration is still inserted.

![sequence-head](polar-merchant-migration-stripe-scopes/diagrams/sequence-head.png)

</details>

Reproduce: [polar-merchant-migration-stripe-scopes/](polar-merchant-migration-stripe-scopes/) (see its README).

### [polar: OAuth state tokens signed with the JWKS key](polar-oauth-state-token-jwks-signing/)

PR 14596 moved OAuth state tokens (the token that remembers who is connecting Slack, Discord or GitHub) from signing with the app secret to the platform's published JWKS key, held in Amazon KMS in production. Two low findings: every connect flow now starts with a network call to the key service, and state tokens share the identity-token key, so the two cannot be rotated separately. **Cryptography, web requests (KMS).** Novel, low.

[![What goes wrong](polar-oauth-state-token-jwks-signing/diagrams/issue-flow.svg)](polar-oauth-state-token-jwks-signing/)

<details><summary>Show the before and after traces</summary>

**Before the change** (BASE `822463c150`): the state token is encoded and signed locally with the application secret.

![sequence-base](polar-oauth-state-token-jwks-signing/diagrams/sequence-base.png)

**After the change** (HEAD `255148e1aa`, PR 14596): `encode` now asks for the platform signer and signs with the JWKS key: in production, a KMS call per token.

![sequence-head](polar-oauth-state-token-jwks-signing/diagrams/sequence-head.png)

</details>

Reproduce: [polar-oauth-state-token-jwks-signing/](polar-oauth-state-token-jwks-signing/) (see its README).

### [polar: widening the token and hash columns to varchar(80)](polar-token-hash-column-widening/)

PR 14598 widened eight token and hash columns from character(64) to varchar(80) in one migration. It works in the app, but the migration rewrites all eight tables (sessions, API tokens, OAuth clients) in one transaction, blocking every sign-in while it runs, and its rollback fails once a wide value has been written. Upstream reverted it the same day. **SQL, resiliency, credentials.** Novel, medium.

[![What goes wrong](polar-token-hash-column-widening/diagrams/issue-flow.svg)](polar-token-hash-column-widening/)

<details><summary>Show the before and after traces</summary>

**Before the change** (BASE `52c4169fc`): upgrading the database runs no `ALTER COLUMN`; the token columns stay `character(64)`.

![sequence-base](polar-token-hash-column-widening/diagrams/sequence-base.png)

**After the change** (HEAD `36ba3c6348`, PR 14598): eight `ALTER COLUMN ... TYPE VARCHAR` statements in one transaction, each rewriting a table every sign-in reads.

![sequence-head](polar-token-hash-column-widening/diagrams/sequence-head.png)

</details>

Reproduce: [polar-token-hash-column-widening/](polar-token-hash-column-widening/) (see its README).
<!-- cover:end -->

AppMap gold trace review cases for polar: each case folder holds the setup files Devin wrote (appmap.yml, the gold trace manifest, focused tests, setup scripts), the recordings, the review, and a `reproduce.sh` that rebuilds it.

How every case is built is in [PROTOCOL.md](PROTOCOL.md). Folder layout is the same as the original `evlawler/goldtrace-examples` repository, so relative paths in the scripts still work.

## Cases

- [`polar-discord-bot-callback-trusts-stale-permission`](polar-discord-bot-callback-trusts-stale-permission) — from `main`
- [`polar-merchant-migration-stripe-scopes`](polar-merchant-migration-stripe-scopes) — from `main`
- [`polar-oauth-state-token-jwks-signing`](polar-oauth-state-token-jwks-signing) — from `main`
- [`polar-token-hash-column-widening`](polar-token-hash-column-widening) — from `main`

Copied from `evlawler/goldtrace-examples` on 2026-11-23. That repository is unchanged and still holds the full history and Devin's original branches.
