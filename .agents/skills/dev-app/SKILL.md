---
name: dev-app
description: Start, restart, or stop the Recipe Manager development preview, or show its URL.
---

# Recipe Manager development preview

Run these commands from the Recipe Manager checkout or worktree open in this session.

- **Start** — Run `make setup` on first use or when dependencies change, then
  `make dev-start`. Reuse the running server if one is already up.
- **Show the preview** — Run `make dev-status`, check that `/health` responds, and
  share the URL it reports. The server stays running after the turn ends.
- **Stop** — Run `make dev-stop`.
- **Restart** — Run `make dev-stop` followed by `make dev-start`.

The preview uses the checkout's scratch SQLite database. Authentication is
disabled by default. AI features require a configured Anthropic key.

If startup fails, check `.dev/server.log`. See `docs/local-development.md` for troubleshooting.
