# MCP server

The app exposes a read-only [Model Context Protocol](https://modelcontextprotocol.io)
endpoint at `/mcp`, so claude.ai, the Claude desktop and mobile apps, and
ChatGPT can search your recipes and read them in full.

Tools:

- `search_recipes` — match title, description, tags and ingredient names; omit
  `query` to list the most recent recipes
- `get_recipe` — full recipe, including ingredients and steps, by id

Connectors sign in with OAuth, using a small authorization server built into the
app. It has one user, the web app's login, and approving a connection is part of
that login. See the [MCP OAuth design](designs/mcp-oauth-design.md) for details.

## Enabling it

The endpoint and its OAuth sign-in are off until both of these are set in the
server's environment:

```bash
# Comma-separated exact callback URIs of the connectors you use.
MCP_OAUTH_REDIRECT_URIS=https://claude.ai/api/mcp/auth_callback
# This site's public base URL. Every OAuth URL is built from it.
MCP_OAUTH_ISSUER=https://recipes.example.com
```

In production both must be `https://`, and `AUTH_ENABLED=true` is required,
because the login is what protects the approval step. Restart the app after
changing them.

## Connecting claude.ai

1. Sign in to Recipe Manager, open **Connections** and press **Connect a new
   app**. The server then accepts one new connection in the next 10 minutes.
2. In claude.ai, add a custom connector with the URL
   `https://recipes.example.com/mcp`.
3. When claude.ai opens the sign-in page, log in to Recipe Manager if asked,
   check that the page names `claude.ai`, and press **Allow**.

The connector belongs to your claude.ai account, so the Claude desktop and
mobile apps (including Claude Desktop chat) use it too.

If a sign-in page says "No connection is expected", the server was not armed:
press **Connect a new app** first. Every claude.ai user shares the same
callback URI, so this step is what stops a sign-in link that someone else sent
you from connecting their account to your recipes. Only press **Allow** for a
connection you have just started yourself.

## Connecting ChatGPT

1. Add the MCP server in ChatGPT with the URL `https://recipes.example.com/mcp`
   and copy the exact OAuth callback URI it shows on the server's management
   page. With this server it is usually
   `https://chatgpt.com/connector_platform_oauth_redirect`.
2. Add that URI to `MCP_OAUTH_REDIRECT_URIS` (comma-separated) and restart the
   app.
3. Press **Connect a new app** on the Connections page, then finish connecting
   in ChatGPT and press **Allow**.

## Revoking access

The Connections page shows how many connections are active. **Revoke all**
deletes every access and refresh token at once; each connector then asks you to
reconnect. There is no per-app revocation.

Access tokens last one hour. Refresh tokens last 30 days and are replaced on
every use, so a connector used at least once a month stays connected.

Codes and tokens are stored only as SHA-256 hashes. A browser session does not
grant MCP access, and an MCP token does not grant access to the web UI.

## Unsupported clients

Claude Code and Codex are not supported. The static bearer token they used
(`MCP_TOKEN`) has been removed, and loopback redirects for desktop and CLI
sign-in are not accepted. See [MCP authentication](mcp-oauth.md) for the
history.

## Protocol notes

The server is stateless: each `POST /mcp` carries one JSON-RPC message and gets
one JSON response (no SSE streams or `Mcp-Session-Id`), which works with
multi-worker gunicorn. `GET` and `DELETE` return 405. Requests with a
cross-site `Origin` header are rejected.
