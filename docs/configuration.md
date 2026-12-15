# Configuration reference

## Environment variables

| Variable | Required | Notes |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | yes | used for all Claude extraction features |
| `SECRET_KEY` | yes in production | must be a non-default value when `FLASK_ENV=production` |
| `AUTH_ENABLED` | no (default `true`) | when true, the app requires login |
| `AUTH_USERNAME` / `AUTH_PASSWORD` | yes if auth is enabled | the single login account |
| `MCP_OAUTH_REDIRECT_URIS` | no | comma-separated exact OAuth callback URIs; enables `/mcp` and its OAuth sign-in (see [MCP server](mcp.md)) |
| `MCP_OAUTH_ISSUER` | if `MCP_OAUTH_REDIRECT_URIS` is set | public base URL, e.g. `https://recipes.example.com`; must be `https://` in production, where `AUTH_ENABLED=true` is also required |
| `FLASK_ENV` | no | `development` (default) or `production` |
| `DATABASE_PATH` | no | SQLite file path; native `make dev` forces `.dev/recipes.db`, while the container defaults to `/app/data/recipes.db` |

Authentication is a single username/password (set via `AUTH_USERNAME` / `AUTH_PASSWORD`).
There is no multi-user support or external identity provider.

## Database

The schema is created automatically on startup. Native development stores
recipes in each worktree's ignored `.dev/recipes.db`. Production containers use
`/app/data/recipes.db`, backed by a persistent host directory.
