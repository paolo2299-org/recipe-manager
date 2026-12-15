# Plan: minimal single-user OAuth for MCP

Status: proposed, not started. This plan replaces the Authlib route in
[MCP authentication](mcp-oauth.md) as the way to add OAuth.

## Goal

Let claude.ai, the Claude mobile apps and ChatGPT connect to `/mcp`, in about
200–300 lines of app code with no new dependencies. Write it so it can become a
small library shared by the other Flask + SQLite apps.

## Why this can be much smaller than the prototypes

The earlier prototypes (about 900 lines each) were general-purpose OAuth
servers. This app has exactly one user, and that user already has a password
login. That removes most of the work:

- **Allowlisted redirect URIs instead of open, validated registration.** Only
  redirect URIs from a configured list are accepted. A client registered by
  anyone else cannot receive a code, so we do not store, prune or cap
  registrations, and we do not fetch client metadata documents.
- **The existing login is the consent step.** `/authorize` stays behind the
  login guard and shows one Allow button.
- **Keep `MCP_TOKEN` for Claude Code and Codex.** Those clients keep using the
  static token, so OAuth does not need loopback redirects on any port, and no
  existing setup breaks.
- **No Connected Apps page and no `/revoke` endpoint.** To revoke access,
  delete all grants with a CLI command (or one button on an existing page).
- **One scope, opaque tokens.** No JWTs, signing keys or scope handling.

## What Claude and ChatGPT require (checked December 2026)

- Both read the RFC 9728 protected-resource metadata and the RFC 8414
  authorization-server metadata.
- Both support Client ID Metadata Documents (CIMD) and dynamic client
  registration (DCR). Claude uses CIMD only if the metadata advertises
  `client_id_metadata_document_supported` and lists `none` in
  `token_endpoint_auth_methods_supported`; otherwise it uses DCR.
- Both require PKCE with S256. ChatGPT sends the RFC 8707 `resource` parameter
  through the whole flow.
- Claude's callback is `https://claude.ai/api/mcp/auth_callback`. ChatGPT shows
  its callback on its app management page.

## Endpoints

1. `GET /.well-known/oauth-protected-resource` (and the `/mcp` suffixed path):
   fixed JSON naming this app as the authorization server.
2. `GET /.well-known/oauth-authorization-server`: fixed JSON. Advertises S256
   only, the `none` token auth method, CIMD support and the `/register` URL.
3. `POST /register` (DCR): if every redirect URI is on the allowlist, return a
   random `client_id`. Store nothing.
4. `GET /authorize`: behind the login guard. Check the redirect URI against the
   allowlist, require an S256 `code_challenge` and check `resource` if it is
   sent. Show a consent page naming the client and redirect host.
5. `POST /authorize`: CSRF-protected Allow button. Store a single-use code
   (hashed, 60-second expiry) with the challenge, redirect URI, client ID and
   resource. Redirect with `code`, `state` and `iss`.
6. `POST /token`: the `authorization_code` grant checks the PKCE verifier and
   that the redirect URI and client ID match. Issue a one-hour access token and
   a 30-day refresh token. The `refresh_token` grant rotates the refresh token.
7. `/mcp`: accept either `MCP_TOKEN` or a valid OAuth access token. A 401 adds
   `resource_metadata="…"` to `WWW-Authenticate`.

## Storage and configuration

- One SQLite table `oauth_grants` (kind, token hash, client ID, expiry), plus
  the short-lived codes. Only SHA-256 hashes are stored.
- `MCP_OAUTH_REDIRECT_URIS`: comma-separated allowlist. OAuth is off when it is
  unset.
- `MCP_OAUTH_ISSUER`: the public base URL, for metadata and `iss`.
- Production must still require `AUTH_ENABLED`, because consent relies on the
  login.

## Shape for reuse

- Write it as one module, `app/mcp/oauth.py`, exposing something like
  `init_mcp_oauth(app, *, get_db, is_logged_in, redirect_uris, issuer)` and a
  `verify_access_token(token)` helper.
- Keep it free of recipe-specific imports. Extract it into a shared package
  once a second app uses it.
- The reminders app (Go) can port the same design: it needs only `net/http` and
  its existing SQLite driver. That is cheaper than rewriting the app in Python.

## Steps

1. Re-check the current MCP authorization spec and the Claude and ChatGPT
   connector docs for changes.
2. Reuse the 27 tests in `tests/test_mcp_oauth.py` on `codex/mcp-oauth`. Keep the
   ones that still apply and drop those for registration limits, loopback ports
   and `/revoke`.
3. Implement the module, the table migration and the consent template.
4. Check that Caddy passes `/.well-known/` through to the app.
5. Test end to end in development with the MCP Python SDK's
   `OAuthClientProvider`, then in production with claude.ai and ChatGPT.
6. Update `docs/mcp.md`, `docs/configuration.md` and the status line in
   `docs/mcp-oauth.md`.

## Risks

- Connector bugs on the vendors' side (several are open against claude.ai).
  Test with the real clients early.
- ChatGPT's callback URI or plan availability may change. The allowlist keeps
  that a configuration change.
