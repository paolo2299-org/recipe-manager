# Minimal single-user OAuth for the MCP endpoint

*   **Author:** Paul
*   **Status:** Implemented (PR #22; live in production since 2026-12-15)
*   **Date:** 2026-12-15
*   **Replaces:** the earlier minimal plan (`docs/mcp-oauth-minimal-plan.md`,
    removed; last present at commit `9ea9294`)

--------------------------------------------------------------------------------

## Overview

Recipe Manager serves an MCP endpoint at `/mcp`. Today it accepts one
credential: a static bearer token, `MCP_TOKEN`, that the owner pastes into
Claude Code or Codex. claude.ai, the Claude mobile apps and ChatGPT cannot use
it: they connect from the vendor's servers and only support OAuth (or no
authentication).

This design adds a small OAuth authorization server inside the app so those
clients can connect, and removes `MCP_TOKEN`. After the change OAuth is the
only way into `/mcp`. The Claude and ChatGPT apps are the supported clients;
access from Claude Code or Codex is not required.

The design assumes there is exactly one user, who already logs in
to the web app with a username and password. That login doubles as the OAuth
consent step, which removes most of the work a general-purpose OAuth server
does. The target is roughly 200–300 lines of app code in one self-contained
module, with no new dependencies.

## The Problem

The owner wants to use their recipes from claude.ai, the Claude mobile apps and
ChatGPT. None of these can send a fixed bearer token, so `/mcp` is unreachable
from them.

Two earlier prototypes (branches `codex/mcp-oauth` and
`codex/mcp-oauth-authlib`) solved this with general-purpose OAuth servers of
about 900 lines each: open client registration with limits and pruning, a
Connected Apps page, a `/revoke` endpoint, and loopback redirects for desktop
tools. That code is large for a single-user app and would have to be copied
into every other app that wants the same thing. The decision record in
[docs/mcp-oauth.md](../mcp-oauth.md) deferred OAuth partly for this reason.

The proposed solution keeps only what the Claude and ChatGPT connectors
require: the two metadata documents, client registration, an authorization
step with PKCE (Proof Key for Code Exchange, RFC 7636), and a token endpoint
with refresh. Everything that exists to serve many users or many arbitrary
clients is left out.

Exact redirect URIs do not identify a person. Every claude.ai user has the
same callback, `https://claude.ai/api/mcp/auth_callback`. Anyone can add
Recipe Manager as a connector in their own claude.ai account and send the
owner the resulting sign-in link. If the owner is logged in and approves it,
that person's connector receives tokens, and the consent page cannot tell the
two connectors apart. The arm window in this design closes that gap.

## Goals

*   claude.ai (web), the Claude desktop and mobile apps and ChatGPT can add
    Recipe Manager as a connector, complete sign-in, and call the MCP tools in
    production.
*   `MCP_TOKEN` is removed: the setting, its startup check
    (`validate_mcp_config` in `app/__init__.py`), the bearer comparison in
    `app/routes/mcp.py`, and its documentation. `/mcp` has one kind of
    credential.
*   A token is issued only after the owner, logged in to the web app, presses
    Allow on the consent page.
*   Access tokens expire after one hour. Refresh tokens last 30 days and are
    replaced each time they are used.
*   Pressing "Connect a new app" in Recipe Manager *arms* the server for 10
    minutes. A new connection can only be approved while it is armed, and
    each approval uses up the arm. A sign-in link sent by someone else fails
    outside that window.
*   The owner can revoke every OAuth grant with one button.
*   The database stores only SHA-256 hashes of codes and tokens.
*   OAuth is off unless `MCP_OAUTH_REDIRECT_URIS` is set. With it unset, `/mcp`
    and the OAuth endpoints are disabled, as `/mcp` is today when `MCP_TOKEN`
    is unset.
*   No new Python dependencies, and no outbound HTTP from the OAuth code.
    About 200–300 lines of app code, not counting tests and templates.
*   The OAuth code lives in one module that imports nothing from the recipe
    code. It takes the database handle as an argument and relies on the
    app's existing login guard to protect its pages.

## Non-Goals

*   **Access from Claude Code or Codex.** The owner uses recipes from the
    Claude and ChatGPT apps only. Existing `MCP_TOKEN` setups in Claude Code
    or Codex stop working when the token is removed, and nothing replaces
    them. Claude Code may still reach the server through a connector added on
    claude.ai, but this design does not test or promise that.
*   **More than one user.** Every grant belongs to the single logged-in owner.
*   **Per-client revocation.** There is no list of connected apps and no
    `/revoke` endpoint. The Connections page shows only a count of active
    connections, the arm button and one "Revoke all" button.
*   **Stored client registrations.** `/register` (Dynamic Client
    Registration, DCR) stores nothing. It hands out
    a client ID only when every requested redirect URI is on the configured
    list. Client ID Metadata Documents (CIMD) are not advertised or fetched.
*   **Loopback redirects** (`http://127.0.0.1:<port>/...`) for desktop and CLI
    clients.
*   **Scopes, JWTs and signing keys.** There is one implicit scope. Tokens are
    random strings checked against stored hashes.
*   **Reuse by other apps.** The module imports nothing from the recipe code,
    but it relies on this app's login guard and its table lives in this app's
    schema. Making it a shared package waits until a second app needs it.
*   **Porting to the Go reminders app.** The design should be easy to port, but
    the port is separate work.

## Open Questions

*   **Vendor requirements may have moved.** This design's summary of what
    Claude and ChatGPT require was checked in December 2026. Re-check the
    2025-11-25 MCP authorization spec and both connector docs before
    implementation, in particular that both still fall back to DCR when CIMD
    is not advertised.
*   **ChatGPT's callback URI for a new connector, and whether all users share
    it.** OpenAI's docs name `https://chatgpt.com/connector_platform_oauth_redirect`
    only as a legacy URI for previously published apps. Read the value
    ChatGPT shows when the connector is created (CUJ 1b). If it is shared by
    all users, the arm window covers it just as it covers claude.ai.
*   **Does any vendor send an `Origin` header to `/mcp`?** The existing check
    (`app/routes/mcp.py:33-36`) returns 403 when the `Origin` host differs
    from the request host. Confirm in the production end-to-end check. If it
    fires, let requests that carry a valid bearer token through.
*   **Does the Claude mobile app sign in through a browser that has the
    Recipe Manager session?** If it opens a separate browser, the owner must
    log in there before the consent page appears. This works, but adds a step.
    Arming is stored in the database, not the browser session, so arming on a
    laptop still lets a phone connect.

## Critical User Journeys (CUJs)

### CUJ 1: Connect claude.ai

*   **Given**: OAuth is configured with `https://claude.ai/api/mcp/auth_callback`
    on the redirect list, and the owner can log in to Recipe Manager.
*   **When**: The owner opens Recipe Manager's Connections page and presses
    "Connect a new app", then in claude.ai adds a custom connector with the
    URL `https://<host>/mcp`, logs in to Recipe Manager when asked, and
    presses Allow.
*   **Then**: claude.ai shows the connector as connected and can call
    `search_recipes` and `get_recipe`. The claude.ai desktop and mobile apps
    see the same connector. The Connections page shows one more active
    connection, and the arm is used up.

### CUJ 1b: Connect ChatGPT

*   **Given**: The callback URI that ChatGPT shows when the connector is
    created has been added to `MCP_OAUTH_REDIRECT_URIS`, and the app has been
    restarted.
*   **When**: The owner presses "Connect a new app", adds the connector in
    ChatGPT with the URL `https://<host>/mcp`, logs in to Recipe Manager when
    asked, and presses Allow.
*   **Then**: ChatGPT can call `search_recipes`. The Connections page shows
    one more active connection, and the arm is used up.

### CUJ 2: A sign-in link from someone else

*   **Given**: Another claude.ai user has added Recipe Manager as a connector
    and sent the resulting sign-in link to the owner. The owner has not
    pressed "Connect a new app" in the last 10 minutes.
*   **When**: The owner, logged in, opens the link.
*   **Then**: Recipe Manager shows "No connection is expected. To connect an
    app, press Connect a new app on the Connections page first." No code is
    issued. The page has no button that arms the server.

### CUJ 3: Token refresh

*   **Given**: A connector has been connected for more than an hour.
*   **When**: It calls `/mcp`, gets a 401, and uses its refresh token at
    `/token`.
*   **Then**: It receives a new access token and a new refresh token. The old
    refresh token no longer works.

### CUJ 4: Revoke everything

*   **Given**: One or more connectors are connected.
*   **When**: The owner presses "Revoke all" on the Connections page.
*   **Then**: All access and refresh tokens are deleted. The next call from
    each connector gets a 401 and its refresh fails, so it asks the owner to
    reconnect.

## Technical Plan (Architecture)

### Components

All OAuth code lives in a new module, `app/mcp/oauth.py`, registered as a
Flask blueprint by `init_mcp_oauth(app, *, get_db, redirect_uris, issuer)`.
It imports nothing from the recipe code. It also exposes
`verify_access_token(token) -> bool`, which `app/routes/mcp.py` calls in
place of today's `MCP_TOKEN` comparison.

The module does not check login itself. It relies on the app's login guard:
`require_login` in `app/routes/auth.py`, a `before_app_request` hook that
redirects any request to an endpoint not in `EXEMPT_ENDPOINTS` to
`/login?next=…` unless the session has a logged-in user. The module exports
`PUBLIC_ENDPOINTS`, the endpoints that must stay reachable without login, and
the app adds them to `EXEMPT_ENDPOINTS`. Everything else the module serves,
including `/authorize` and the Connections page, is protected by the guard.
With `AUTH_ENABLED=false` (development only) the guard lets every request
through, so anyone who can reach the dev URL can approve. Production startup
refuses that combination.

```text
 claude.ai / ChatGPT servers                Recipe Manager (Flask)
 ---------------------------                ----------------------
 1. POST /mcp (no token) ------------------> /mcp: 401 + resource_metadata URL
 2. GET /.well-known/oauth-protected-resource/mcp
 3. GET /.well-known/oauth-authorization-server
 4. POST /register (DCR) ------------------> check redirect URIs, return id
 5. send owner's browser to /authorize ----> login guard -> arm check
                                              -> consent page -> Allow
 6. <---- redirect to callback with code, state, iss
 7. POST /token (code + PKCE verifier) ----> access token (1 h)
                                              + refresh token (30 d)
 8. POST /mcp with Bearer access token ----> verify_access_token -> tools
```

### Metadata

*   `GET /.well-known/oauth-protected-resource` and
    `GET /.well-known/oauth-protected-resource/mcp` return the same fixed JSON:
    `resource` is `<issuer>/mcp` and `authorization_servers` is `[<issuer>]`.
*   `GET /.well-known/oauth-authorization-server` returns fixed JSON:
    `issuer`, the `authorization_endpoint`, `token_endpoint` and
    `registration_endpoint` URLs, `response_types_supported: ["code"]`,
    `grant_types_supported: ["authorization_code", "refresh_token"]`,
    `code_challenge_methods_supported: ["S256"]`,
    and `token_endpoint_auth_methods_supported: ["none"]`. It does not
    include `client_id_metadata_document_supported`, so clients use DCR.
*   Every URL is built from `MCP_OAUTH_ISSUER`, never from the request's Host
    header, so a forged Host cannot change them.

### Client identification: DCR only

Clients register with Dynamic Client Registration (DCR, RFC 7591). Client ID
Metadata Documents (CIMD), where the `client_id` is an `https://` URL pointing
to a JSON description of the client, are not supported. As of December 2026,
Claude uses CIMD only when the server advertises it and otherwise falls back
to DCR, and ChatGPT uses DCR when the server publishes a
`registration_endpoint`
([Claude connector authentication](https://www.claude.com/docs/connectors/building/authentication),
[OpenAI Apps SDK authentication](https://developers.openai.com/apps-sdk/build/auth)).

*   `POST /register` reads `redirect_uris`. If every one is on the redirect
    list it returns a random `client_id` and echoes the redirect URIs. It
    stores nothing.
*   `client_id` is any non-empty string of at most 255 characters, treated
    as opaque. It is not checked against a registry; it must only match
    between `/authorize` and `/token`. The redirect list is the only check on
    who can receive a code, so the consent page shows the redirect host, not
    a client name.
*   The server makes no outbound HTTP requests, so it cannot be used to reach
    internal services on the host.

### Arming and consent

*   **Arming:** the Connections page (`GET /oauth/connections`, behind the
    login guard) has a "Connect a new app" button. Pressing it
    (`POST /oauth/arm`, CSRF-protected) stores one `arm` row with a 10-minute
    expiry, replacing any earlier one. It is stored in the database rather
    than the browser session so that arming on one device covers a sign-in
    that opens in another browser.
*   **`GET /authorize`** (behind the login guard; an unauthenticated owner is
    sent to `/login?next=<authorize URL>` and returned) checks in this order:
    *   OAuth is enabled.
    *   `response_type=code`.
    *   `redirect_uri` is on the redirect list. If it is not, an error page is
        shown and the client is never redirected to.
    *   `code_challenge` is present and `code_challenge_method=S256`.
    *   `resource`, if sent, equals `<issuer>/mcp`.
    *   An unexpired `arm` row exists. If not, show the "No connection is
        expected" page from CUJ 2.
    *   `client_id` is present and at most 255 characters.
    *   If all pass, render the consent page. It shows the redirect host, an
        Allow and a Deny button, and a CSRF token kept in the session.
*   **`POST /authorize`** re-runs every check, including the arm, then
    checks the CSRF token.
    *   **Deny:** redirect with `error=access_denied` and `state`.
    *   **Allow:** consume the arm with
        `DELETE FROM oauth_grants WHERE kind='arm' AND expires_at>?` and
        continue only if `rowcount == 1`; otherwise show the not-armed page.
        Then store a code row and redirect to
        `redirect_uri?code=…&state=…&iss=<issuer>`. Consuming the arm means
        one press allows one connection, even if two Allow requests race.
*   **CSRF:** the app has no CSRF protection today, and session cookies are
    `SameSite=Lax`, which already stops cross-site form POSTs from carrying
    the session. The module still adds a per-session random token to its own
    forms (`/authorize`, `/oauth/arm`, `/oauth/revoke-all`) and checks it with
    `hmac.compare_digest`.

### Tokens

*   **Code:** 32 random bytes (`secrets.token_urlsafe`), stored as a hash with
    a 60-second expiry, the `code_challenge`, `redirect_uri`, `client_id` and
    `resource`.
*   **`POST /token`, `grant_type=authorization_code`:**
    *   Consume the code atomically with
        `DELETE FROM oauth_grants WHERE kind='code' AND token_hash=? AND expires_at>? RETURNING client_id, data`,
        then commit. No row returned means `invalid_grant`. Two concurrent
        requests cannot both get the row, because only one DELETE removes it.
        Production runs gunicorn with 4 workers and 2 threads, so this matters.
    *   Check that `redirect_uri` and `client_id` match, that
        `BASE64URL(SHA256(code_verifier))` equals the challenge, and that
        `resource` matches if sent.
    *   Return `access_token` (1 hour), `refresh_token` (30 days),
        `token_type: "Bearer"` and `expires_in`.
*   **`POST /token`, `grant_type=refresh_token`:** consume the refresh token
    the same way (`kind='refresh'`, `RETURNING client_id`), check that
    `client_id` matches, and issue a new access and refresh pair. A reused
    old refresh token fails with `invalid_grant`. It does not revoke the rest of that connection's tokens. That would need
    a grant ID linking tokens together. "Revoke all" is the response to a
    suspected leak.
*   Rotation is strict: there is no grace period in which the old refresh
    token still works. If the client never receives the new pair, the
    connection is lost (see Risks, "Lost or concurrent refresh"). Each
    refresh issues a new 30-day refresh token, so a connection that is used
    at least once a month stays connected indefinitely. That is intended.
*   Token errors use the OAuth JSON shape (`{"error": "invalid_grant"}`) with
    status 400, and `Cache-Control: no-store` on every token response.
*   **`/mcp`:** `verify_access_token` hashes the bearer token and looks for an
    unexpired `access` row. On failure, `/mcp` returns 401 with
    `WWW-Authenticate: Bearer resource_metadata="<issuer>/.well-known/oauth-protected-resource/mcp"`.
    The existing `Origin` check stays.

### Endpoint contracts

**`POST /register`** (JSON body):

| Case | Status | Body |
| --- | --- | --- |
| All `redirect_uris` on the list | 201 | `client_id`, `client_id_issued_at`, `redirect_uris` (echoed), `token_endpoint_auth_method: "none"`, `grant_types: ["authorization_code", "refresh_token"]`, `response_types: ["code"]` |
| Body not JSON, or `redirect_uris` missing, empty or not a list of strings | 400 | `{"error": "invalid_client_metadata"}` |
| Any URI not on the list | 400 | `{"error": "invalid_redirect_uri"}` |
| `token_endpoint_auth_method` present and not `none` | 400 | `{"error": "invalid_client_metadata"}` |

**`POST /token`** (form-encoded only; `client_id` is required on both grants):

| Case | Status | `error` |
| --- | --- | --- |
| `grant_type` missing or not one of the two supported | 400 | `unsupported_grant_type` |
| A required parameter missing (`code`, `code_verifier`, `redirect_uri`, `client_id`, `refresh_token`) | 400 | `invalid_request` |
| Unknown, used or expired code or refresh token; mismatched `client_id` or `redirect_uri`; wrong verifier | 400 | `invalid_grant` |
| `resource` sent and not equal to `<issuer>/mcp` | 400 | `invalid_target` |
| Success | 200 | none: body has `access_token`, `token_type: "Bearer"`, `expires_in: 3600`, `refresh_token`, and no `scope` |

`resource` is compared with `<issuer>/mcp` only; the value stored with the
code is not used. This requires SQLite 3.35 or later for `RETURNING`;
`python:3.12-slim`, the production base image, ships 3.40.

### Storage

One new table, created by the existing `CREATE TABLE IF NOT EXISTS` schema in
`app/storage/db.py`:

```text
oauth_grants
  kind        TEXT  -- 'code' | 'access' | 'refresh' | 'arm'
  token_hash  TEXT  PRIMARY KEY   -- SHA-256 hex; random value for 'arm'
  client_id   TEXT
  expires_at  INTEGER  -- Unix seconds
  data        TEXT  -- JSON: challenge, redirect_uri, resource (codes only)
```

Expired rows are deleted each time `/token` or `POST /authorize` runs. There is
no background job. "Revoke all" deletes every `access` and `refresh` row. The
Connections page count is the number of unexpired `refresh` rows.

### Configuration and startup

*   `MCP_OAUTH_REDIRECT_URIS`: comma-separated exact redirect URIs. When it is
    unset, the OAuth routes, the Connections page and `/mcp` all return 404.
*   `MCP_OAUTH_ISSUER`: the public base URL, for example
    `https://recipes.example.com`. It is required when the redirect list is set.
*   In production, startup fails if the redirect list is set but
    `AUTH_ENABLED` is not true, or the issuer is missing or not `https://`.
*   `MCP_TOKEN`, `validate_mcp_config` and `MIN_MCP_TOKEN_LENGTH` are removed.
*   **Login guard:** the exempt endpoints in `app/routes/auth.py` gain the two
    metadata routes, `/register` and `/token`. `/authorize` and the
    Connections routes stay behind the login guard.

### Deployment

The `hetzner-vm-setup` Caddyfile (`apps/caddy/Caddyfile`) proxies every path
on `recipes.{$PROJECT_DOMAIN}` to the app, so `/.well-known/...` reaches
Flask. Caddy's ACME HTTP challenge uses `/.well-known/acme-challenge/` on port
80 and does not overlap. Before release, confirm that the installed copy under
`/opt/hetzner-vm-setup` matches.

## Alternatives Considered

The first four alternatives come from the decision record in
[docs/mcp-oauth.md](../mcp-oauth.md). The rest were decided while drafting
this design.

### Alternative A: Keep only the static bearer token (`MCP_TOKEN`)

*   **Pros**: Already shipped. About 90 lines. No tables, pages or new routes.
*   **Cons**: claude.ai, the Claude mobile apps and ChatGPT cannot send a fixed
    token, so they cannot connect at all. A single shared secret that can only
    be revoked by changing it and restarting.
*   **Reason for Rejection**: It does not meet the main
    goal of using recipes from the Claude and ChatGPT apps.

### Alternative B: Hand-written general-purpose OAuth server (branch `codex/mcp-oauth`)

*   **Pros**: Already written and covered by 27 tests. Supports open
    registration, loopback redirects for Claude Code and Codex, `/revoke` and
    a Connected Apps page with per-client disconnect.
*   **Cons**: About 900 lines and three tables for a single user. Most of the
    code serves cases this app does not have: strangers registering clients,
    registration limits and pruning, and many redirect URI forms.
*   **Reason for Rejection**: Three to four times the code
    of this design for features a single-user app does not use, and too large
    to copy into the other apps on this host.

### Alternative C: Authlib-based OAuth server (branch `codex/mcp-oauth-authlib`)

*   **Pros**: The parts that are easiest to get subtly wrong (code grant,
    PKCE, redirect checks, refresh rotation, bearer checks) come from a widely
    used, maintained library, and fixes arrive by upgrading. This is the
    strongest argument against this design, which writes those parts by hand.
*   **Cons**: The prototype was about 960 lines. At this design's scope
    Authlib would still need custom code for the metadata documents, resource
    binding, the arm window, the consent and Connections pages, and SQLite
    storage through its model callbacks. Adds the `authlib` dependency.
    Authlib refuses plain HTTP outside loopback unless
    `AUTHLIB_INSECURE_TRANSPORT` is set, which is acceptable in development
    only.
*   **Reason for Rejection**: The library replaces a small part of the code,
    while the dependency stays. This reverses the preference for Authlib
    recorded in [docs/mcp-oauth.md](../mcp-oauth.md): at single-user scope the
    hand-written security logic is one S256 comparison, an atomic single-use
    delete and a delete-and-insert rotation, plus an exact-match redirect
    list. The tests in the
    [Detailed Implementation Plan](#detailed-implementation-plan) (item 11)
    must cover each of them, including code reuse, a wrong verifier, a
    mismatched redirect URI and refresh token reuse.

### Alternative D: Local stdio MCP server over SSH

*   **Pros**: No network authentication at all. For example,
    `ssh <vps> docker exec -i ... python -m app.mcp`.
*   **Cons**: Only works for clients that can launch a local command. claude.ai,
    the mobile apps and ChatGPT cannot.
*   **Reason for Rejection**: It does not reach the
    clients this design is for.

### Alternative E: Keep `MCP_TOKEN` alongside OAuth

*   **Pros**: Existing Claude Code and Codex setups keep working. About 10
    lines to keep.
*   **Cons**: Two credential types on `/mcp`, and a long-lived shared secret
    that stays valid after OAuth revocation.
*   **Reason for Rejection**: Access from Claude Code and
    Codex is not needed, so the second credential is not worth keeping.

### Alternative F: Accept the shared-callback risk and warn on the consent page

*   **Pros**: No extra code beyond warning text.
*   **Cons**: Every claude.ai user shares one callback URI. If the owner,
    while logged in, approves a sign-in link someone else sent, that person's
    connector can read recipes until the owner notices and revokes. The
    consent page cannot show the difference.
*   **Reason for Rejection**: A warning relies on the owner
    reading it every time. The arm window blocks the attack unless it arrives
    in the same 10 minutes.

### Alternative G: One connection per app (a new approval replaces older ones)

*   **Pros**: About 5 lines. A mistaken approval cuts off the owner's own
    connector, so the attack is noticed.
*   **Cons**: The attacker still gets access until the owner notices.
    Detection depends on the owner using the connector soon afterwards.
*   **Reason for Rejection**: It detects a mistaken
    approval rather than preventing it.

### Alternative H: Advertise CIMD and fetch the client's metadata document

*   **Pros**: Follows the 2025-11-25 MCP authorization spec's preferred
    registration method. Shows the client's self-declared name on the consent
    page and checks the client's own list of redirect URIs.
*   **Cons**: Adds outbound HTTP from `/authorize`, a hand-written guard
    against server-side request forgery (SSRF), and an accepted DNS-rebinding
    gap. Costs about 50–100 lines and six tests. Adds no security: the exact
    redirect list already decides who can receive a code, and the client's
    name is whatever the client says it is.
*   **Reason for Rejection**: Both Claude and ChatGPT fall back to DCR when
    CIMD is not advertised, so the fetch buys a display name at the cost of
    an SSRF surface. Revisit if a vendor stops supporting DCR.

### Alternative I: Advertise CIMD without fetching the document

*   **Pros**: About 10 lines. No outbound HTTP.
*   **Cons**: The server claims CIMD support but does not check the client's
    own redirect list or read its name. A stricter client could treat that as
    non-compliant.
*   **Reason for Rejection**: No supported client needs CIMD, so advertising
    it adds a second code path for nothing. This is the fallback if a vendor
    drops DCR.

## Risks

*   **Approval inside the arm window (accepted).** A sign-in link from someone
    else succeeds if the owner approves it within 10 minutes of arming.
    Response: "Revoke all", then reconnect.
*   **Lost or concurrent refresh (accepted).** Strict rotation can drop a
    connection if a vendor's server loses the `/token` response after the old
    refresh token was deleted, or sends two refreshes at once and the second
    gets `invalid_grant`. Symptom: the connector asks to reconnect. Response:
    arm and reconnect. Connections are made a few times a year, and a grace
    period or grant IDs would add code to every refresh. The refresh checks in
    the Verification Plan test this with the real clients. If connections
    drop in practice, revisit with a short grace period for the previous
    refresh token.
*   **A vendor changes its callback URI.** Symptom: `/authorize` shows the
    unknown-redirect page. Response: add the new URI to
    `MCP_OAUTH_REDIRECT_URIS` and restart.
*   **Database restore or loss.** All grants are gone. Response: reconnect
    each client.
*   **A vendor drops DCR.** Symptom: registration fails. Response: implement
    Alternative I.

## Non-Functional Requirements

*   **Security:** the controls are in the Technical Plan: issuer-based
    metadata, the redirect list, arming and consent, CSRF, and hashed
    single-use tokens. Accepted risks are listed under Risks.
*   **Rollout:** OAuth and the removal of `MCP_TOKEN` ship in one deploy.
    Existing `MCP_TOKEN` setups stop working; no replacement is provided.
    Rollback is a redeploy of the previous image. The `oauth_grants` table is
    left behind and is ignored by the old code.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

### Phases

Each phase is one commit and ends with `make test && make typecheck` passing.

1.  **Storage and config:** items 4 and 6, and `validate_mcp_oauth_config` in
    item 3. `MCP_TOKEN` still works.
2.  **OAuth module:** items 1, 7, 8, 9, 10 and 11, and the `init_mcp_oauth`
    call in item 3. `/mcp` still uses `MCP_TOKEN`.
3.  **Switch-over:** items 2, 5, 12, 13, 14 and 15, and removing
    `validate_mcp_config` and `MCP_TOKEN` from items 3 and 4.
4.  **Docs:** items 16 to 20.

### Target Files to Create/Modify

#### 1. `app/mcp/oauth.py` (Create)

*   **Type / Scope**: Python module and Flask blueprint `mcp_oauth`. About
    200–250 lines.
*   **Proposed Changes**:
    *   `init_mcp_oauth(app, *, get_db, redirect_uris: list[str],
        issuer: str) -> None` stores the settings in `app.extensions["mcp_oauth"]`
        and registers the blueprint. It is called only when `redirect_uris` is
        non-empty.
    *   `oauth_enabled() -> bool` reports whether `init_mcp_oauth` ran for the
        current app.
    *   `verify_access_token(token: str) -> bool` hashes the token and checks
        for an unexpired `access` row.
    *   `resource_metadata_url() -> str` returns
        `<issuer>/.well-known/oauth-protected-resource/mcp`.
    *   `PUBLIC_ENDPOINTS: frozenset[str]` holds the endpoint names that skip
        the login guard: the two metadata routes, `register` and `token`.
    *   Routes:
        *   `GET /.well-known/oauth-protected-resource` and `.../mcp`
        *   `GET /.well-known/oauth-authorization-server`
        *   `POST /register`
        *   `GET` and `POST /authorize`
        *   `POST /token`
        *   `GET /oauth/connections`
        *   `POST /oauth/arm`
        *   `POST /oauth/revoke-all`
    *   Helpers:
        *   `_hash(value) -> str`: SHA-256 hex.
        *   `_new_secret() -> str`: `secrets.token_urlsafe(32)`.
        *   `_check_csrf()`: compares the form token with the session token.
        *   `_validate_authorize_request(args) -> AuthorizeRequest | ErrorPage`:
            the shared GET/POST checks, in the order given in the Technical
            Plan.
        *   `_prune_expired(db)`.
    *   All SQL uses the `get_db` callable it was given. Imports only the
        standard library and `flask`; nothing from `app.*`.
    *   Responses from `/register` and `/token` set `Cache-Control: no-store`.
    *   Single-use rows (code, refresh token, arm) are consumed with the
        atomic `DELETE` statements given under Tokens and Arming and consent.

#### 2. `app/routes/mcp.py` (Modify)

*   **Type / Scope**: Flask blueprint.
*   **Proposed Changes**: In `require_token`, replace the `MCP_TOKEN` lookup
    and `hmac.compare_digest` with `oauth_enabled()` (404 when false) and
    `verify_access_token(token)`. `_unauthorized()` sets
    `WWW-Authenticate: Bearer resource_metadata="<url>"`, with the URL from
    `resource_metadata_url()`.
    Keep the `Origin` check. Update the module docstring. Drop the now-unused
    `hmac` import.

#### 3. `app/__init__.py` (Modify)

*   **Type / Scope**: App factory and startup validation.
*   **Proposed Changes**:
    *   Remove `MIN_MCP_TOKEN_LENGTH` and `validate_mcp_config`.
    *   Add `validate_mcp_oauth_config(app)`. When `MCP_OAUTH_REDIRECT_URIS`
        is set it requires `MCP_OAUTH_ISSUER` and rejects redirect URIs that are
        not absolute URLs. In production it also requires `AUTH_ENABLED`, an
        `https://` issuer and `https://` redirect URIs. Outside production,
        `http://` is accepted only when the host is `127.0.0.1`, on any port,
        for the issuer and for redirect URIs. Other `http` hosts, including
        `localhost`, are refused. The SDK test client in the Verification
        Plan needs this. It skips the production-only checks when `TESTING`
        is set, like the existing validators.
    *   After registering the existing blueprints, call
        `init_mcp_oauth(app, get_db=get_db, redirect_uris=..., issuer=...)`
        when the redirect list is non-empty.

#### 4. `app/config.py` (Modify)

*   **Type / Scope**: Configuration.
*   **Proposed Changes**: Remove `MCP_TOKEN`. Add `MCP_OAUTH_REDIRECT_URIS`
    (a list split on commas, whitespace stripped, empties dropped) and
    `MCP_OAUTH_ISSUER` (trailing slash stripped).

#### 5. `app/routes/auth.py` (Modify)

*   **Type / Scope**: Login guard.
*   **Proposed Changes**: Add `PUBLIC_ENDPOINTS` from `app.mcp.oauth` to
    `EXEMPT_ENDPOINTS`. Update the comment above it. `/authorize` and the
    Connections routes are not exempt, so the existing login redirect with
    `next=` handles a logged-out owner.

#### 6. `app/storage/db.py` (Modify)

*   **Type / Scope**: SQLite schema.
*   **Proposed Changes**: Append the `oauth_grants` table from the Technical
    Plan to `SCHEMA`, plus an index on `(kind, expires_at)` for pruning and
    counting. No migration code is needed: `CREATE TABLE IF NOT EXISTS` adds
    it to existing databases at startup.

#### 7. `app/templates/oauth_consent.html` (Create)

*   **Type / Scope**: Jinja template extending `base.html`.
*   **Proposed Changes**: Shows the redirect host (for example
    "claude.ai"). One form posts back every authorize parameter as a
    hidden field, plus the CSRF token, with Allow and Deny buttons.

#### 8. `app/templates/oauth_message.html` (Create)

*   **Type / Scope**: Jinja template extending `base.html`.
*   **Proposed Changes**: One page for every refusal that must not redirect
    to the client: not armed (with the CUJ 2 wording and no arm button), a
    redirect URI not on the list, and invalid request parameters. It shows a title and one sentence.

#### 9. `app/templates/oauth_connections.html` (Create)

*   **Type / Scope**: Jinja template extending `base.html`.
*   **Proposed Changes**:
    *   Shows the count of active connections.
    *   Shows whether the server is armed and until what time.
    *   Has two CSRF-protected forms: "Connect a new app" and "Revoke all".
        "Revoke all" uses a `confirm()` prompt.

#### 10. `app/templates/base.html` (Modify)

*   **Type / Scope**: Layout.
*   **Proposed Changes**: Add a "Connections" nav link for a logged-in user
    when OAuth is enabled. The flag comes from a context processor in
    `app/mcp/oauth.py`, so the template needs no import.

#### 11. `tests/test_mcp_oauth.py` (Create)

*   **Type / Scope**: pytest.
*   **Proposed Changes**: Start from the 24 tests in the same file on branch
    `codex/mcp-oauth` (the decision record says 27; the branch has 24). Keep
    the ones for metadata, PKCE, code exchange, refresh rotation, resource
    binding, `iss` and the `/mcp` 401 header. Drop those for registration
    limits, loopback ports, `/revoke` and Connected Apps. Required cases:
    *   Metadata documents: fields and issuer-based URLs, unaffected by a
        forged Host header; `client_id_metadata_document_supported` absent.
    *   `/register`: accepts allowed URIs, rejects any URI not on the list,
        stores nothing.
    *   `/authorize`:
        *   A logged-out owner is redirected to login with `next`.
        *   Not armed shows the message page.
        *   An unknown redirect URI shows an error page and does not redirect.
        *   A missing or `plain` code challenge is rejected.
        *   A wrong `resource` is rejected.
        *   Allow without a CSRF token is rejected.
        *   Allow consumes the arm, so a second Allow fails.
        *   Deny redirects with `access_denied`.
        *   An expired arm (time moved forward) is refused.
    *   `/token` code grant: success, code reuse, an expired code, a wrong
        verifier, a mismatched redirect URI, a mismatched client ID.
    *   `/token` refresh grant: rotation works; a reused old refresh token, a
        wrong `client_id` and an expired refresh token each return
        `invalid_grant`.
    *   Each row of the two tables under Endpoint contracts, including
        `unsupported_grant_type`, `invalid_request` and `invalid_target`.
    *   `Cache-Control: no-store` on `/register` and `/token`.
    *   The Allow redirect carries `iss`.
    *   POST `/authorize` after the arm expired shows the not-armed page.
    *   CSRF is rejected with 403 on `/oauth/arm` and `/oauth/revoke-all`.
    *   A full DCR flow: register, authorize, token, then a `/mcp` call.
    *   The Connections count equals the number of unexpired refresh rows.
    *   The Connections nav link is shown only when OAuth is on.
    *   `/mcp`:
        *   A valid access token works.
        *   An expired or unknown token gets 401 with `resource_metadata`.
        *   With OAuth off, `/mcp` returns 404.
    *   Revoke all: afterwards, the access token gets a 401 and the refresh
        token fails.
    *   Storage: the database contains no raw code or token values.
    *   Startup validation:
        *   Production with the redirect list set and auth off fails.
        *   A missing issuer fails.
        *   A non-https redirect URI fails in production and is accepted in
            development for `127.0.0.1`.

#### 12. `tests/test_mcp_routes.py` (Modify)

*   **Type / Scope**: pytest.
*   **Proposed Changes**: Replace the `MCP_TOKEN` fixture config with OAuth
    config, plus a helper that inserts a valid `access` row and returns the
    raw token. Delete the `validate_mcp_config` test and its import. Protocol
    and `Origin` tests stay unchanged apart from the header they send.

#### 13. `tests/test_auth.py` (Modify)

*   **Type / Scope**: pytest.
*   **Proposed Changes**: Assert that the OAuth public endpoints are reachable
    without login when auth is enabled. Assert that `/authorize` and
    `/oauth/connections` redirect to login.

#### 14. `.env.example` (Modify)

*   **Type / Scope**: Example configuration.
*   **Proposed Changes**: Replace the `MCP_TOKEN` block with commented
    `MCP_OAUTH_REDIRECT_URIS=https://claude.ai/api/mcp/auth_callback` and
    `MCP_OAUTH_ISSUER=https://recipes.example.com`, noting that
    `AUTH_ENABLED=true` is required in production.

#### 15. `scripts/dev_config.py` (Modify)

*   **Type / Scope**: Development config helper.
*   **Proposed Changes**: In `ALLOWED_KEYS`, replace `MCP_TOKEN` with
    `MCP_OAUTH_REDIRECT_URIS` and `MCP_OAUTH_ISSUER`. Check
    `tests/test_dev_config.py` still passes. It does not reference
    `MCP_TOKEN` today.

#### 16. `docs/mcp.md` (Modify)

*   **Type / Scope**: User documentation.
*   **Proposed Changes**:
    *   Replace the token setup and the Claude Code, Codex and `mcp-remote`
        examples with:
        *   enabling OAuth (the two settings);
        *   connecting claude.ai (Connections → "Connect a new app", then add
            a custom connector);
        *   connecting ChatGPT (add its callback from the app management page
            to the redirect list first);
        *   revoking access.
    *   Update the intro (lines 3–5) and lines 74–76, which still mention
        Claude Code, Codex and the Authlib plan.
    *   State that Claude Code and Codex are not supported, and that Claude
        Desktop chat uses the connector added to the claude.ai account.

#### 17. `docs/configuration.md` (Modify)

*   **Type / Scope**: Configuration reference.
*   **Proposed Changes**: Remove the `MCP_TOKEN` row. Add rows for
    `MCP_OAUTH_REDIRECT_URIS` and `MCP_OAUTH_ISSUER`.

#### 18. `docs/mcp-oauth.md` (Modify)

*   **Type / Scope**: Decision record.
*   **Proposed Changes**: Change the status line to: "OAuth is implemented
    per the [MCP OAuth design](designs/mcp-oauth-design.md); `MCP_TOKEN` was
    removed." Mark the "Preferred implementation: Authlib" and "Picking it up
    later" sections as historical, with one line linking to the design as the
    reason the Authlib preference was reversed. Leave the rest of the
    prototype history as is.

#### 19. `README.md` (Modify)

*   **Type / Scope**: User documentation.
*   **Proposed Changes**: Change the MCP line to "connecting claude.ai, the
    Claude desktop and mobile apps, and ChatGPT". Change the design-doc
    line's "the proposed way" to "how OAuth works". Change the decision-record
    description to "why OAuth replaced the bearer token". The README already
    links to the design doc.

#### 20. `docs/local-development.md` (Modify)

*   **Type / Scope**: Developer documentation.
*   **Proposed Changes**: Add `MCP_OAUTH_REDIRECT_URIS` and
    `MCP_OAUTH_ISSUER` to the supported private-config names (lines 33–43),
    so the list matches `ALLOWED_KEYS` in `scripts/dev_config.py`.

### Outside this repository (owner actions, not file edits here)

*   **`hetzner-vm-setup` repo:** add `MCP_OAUTH_REDIRECT_URIS` and
    `MCP_OAUTH_ISSUER` to `apps/recipe-manager/container.env.example`, and
    remove `MCP_TOKEN` from it.
*   **Production environment (needs the owner's approval):** run
    `sudoedit /etc/hetzner-apps/recipe-manager/container.env` to add the two
    settings, then restart following `hetzner-vm-setup/docs/pull-deployments.md`.
    Keep `MCP_TOKEN` in the live file until the rollout is confirmed, so a
    rollback to the previous image still works.
*   **Caddy:** no change expected; see Deployment.

### Verification Plan

*   **Unit tests**: `make test`. All new and changed tests pass.
*   **Type checking**: `make typecheck` passes with the new module typed
    (`disallow_untyped_defs` applies to `app.mcp.oauth`).
*   **Size check**: `wc -l app/mcp/oauth.py` reports 300 or fewer. If it
    reports more, list what grew in the PR description and get the owner's
    approval before merging.
*   **Docker boot**: AGENTS.md requires this for startup validation changes.
    *   Run `make prod-build`, then
        `docker run --rm -d --name rm-oauth-check -p 127.0.0.1:18080:8080 -e FLASK_ENV=production -e SECRET_KEY=<random> -e AUTH_ENABLED=true -e AUTH_USERNAME=a -e AUTH_PASSWORD=b -e MCP_OAUTH_ISSUER=https://recipes.example.com -e MCP_OAUTH_REDIRECT_URIS=https://claude.ai/api/mcp/auth_callback <image>`.
    *   Pass: after 10 seconds the container is running, and
        `curl -s 127.0.0.1:18080/.well-known/oauth-authorization-server`
        returns 200 with `"issuer": "https://recipes.example.com"`.
    *   Run the same command with `-e AUTH_ENABLED=false`. Pass: the container
        exits non-zero and `docker logs` names `AUTH_ENABLED`.
    *   Remove both containers afterwards.
*   **Development end to end**: this uses `flask run` rather than
    `make dev-start`, because the issuer needs a fixed port.
    *   Start the server with
        `FLASK_ENV=development AUTH_ENABLED=true AUTH_USERNAME=dev AUTH_PASSWORD=dev DATABASE_PATH=.dev/oauth-e2e.db MCP_OAUTH_ISSUER=http://127.0.0.1:5055 MCP_OAUTH_REDIRECT_URIS=http://127.0.0.1:5056/callback .venv/bin/flask --app app:create_app run --host 127.0.0.1 --port 5055`.
    *   Log in at `http://127.0.0.1:5055`, open Connections and arm.
    *   Run a client script kept in the session scratchpad (not committed)
        with `uv run --with mcp python <script>`. It uses
        `OAuthClientProvider` with in-memory token storage, a redirect
        handler that prints the authorize URL for the owner to open, and a
        callback listener on `127.0.0.1:5056` that returns `code` and `state`.
    *   Pass: the script lists the tools and a `search_recipes` call returns
        a result.
*   **Production end to end**: after deploy, arm and connect claude.ai on the
    web; arm again and connect ChatGPT.
    *   Pass: a question that calls `search_recipes` returns recipes from this
        server on claude.ai web, the Claude mobile app and ChatGPT.
    *   Pass: an `/authorize` link opened while unarmed shows the CUJ 2
        refusal page.
    *   Note whether any vendor sends an `Origin` header (Open Questions).
*   **Refresh with the real clients**: these exercise the strict rotation
    accepted under Risks. Do them before pressing "Revoke all".
    *   More than one hour after connecting, so the access token has expired,
        ask claude.ai and ChatGPT each a question that calls `search_recipes`.
        Pass: both return recipes from this server without asking to
        reconnect.
    *   Repeat the next day. Pass: same result.
    *   If either connector asks to reconnect, record which client and when,
        and treat it as the trigger to revisit a grace period.
*   **Revoke all**: press "Revoke all" and confirm both connectors ask to
    reconnect on their next `search_recipes` call.

*Drafted with EGM*
