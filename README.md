# polar gold trace examples

AppMap gold trace review cases for polar: each case folder holds the setup files Devin wrote (appmap.yml, the gold trace manifest, focused tests, setup scripts), the recordings, the review, and a `reproduce.sh` that rebuilds it.

How every case is built is in [PROTOCOL.md](PROTOCOL.md). Folder layout is the same as the original `evlawler/goldtrace-examples` repository, so relative paths in the scripts still work.

## Cases

- [`polar-discord-bot-callback-trusts-stale-permission`](polar-discord-bot-callback-trusts-stale-permission) — from `main`
- [`polar-merchant-migration-stripe-scopes`](polar-merchant-migration-stripe-scopes) — from `main`
- [`polar-oauth-state-token-jwks-signing`](polar-oauth-state-token-jwks-signing) — from `main`
- [`polar-token-hash-column-widening`](polar-token-hash-column-widening) — from `main`

Copied from `evlawler/goldtrace-examples` on 2026-11-23. That repository is unchanged and still holds the full history and Devin's original branches.
