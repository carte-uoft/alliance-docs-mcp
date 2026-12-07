# Deploying to Fly.io

The server runs as a single always-on, stateless machine configured in [`fly.toml`](../fly.toml).

## Architecture

- **Stateless (no volume):** the committed `docs/` corpus is baked into the image at `/app/docs`, primed into `/data/docs` on boot, and indexed by Whoosh in a few seconds.
- **Always-on (`auto_stop_machines = "off"`, `min_machines_running = 1`):** avoids cold starts.
- **VM:** `shared-cpu-1x`, 512 MB RAM (~150–250 MB runtime footprint).

## Initial Setup

```bash
fly auth login
fly apps create alliance-docs-mcp
fly deploy
```

Default environment variables (`MEDIAWIKI_API_URL`, `USER_AGENT`, `DOCS_DIR`) live in `fly.toml`. Add any future secrets with `fly secrets set NAME=value`.

## Verification

```bash
fly status
curl https://alliance-docs-mcp.fly.dev/health  # -> ok
fly logs
```

MCP Streamable HTTP endpoint:

```
https://alliance-docs-mcp.fly.dev/mcp/
```

Point health checks and load balancers at `/health`. The endpoint is unauthenticated; add a FastMCP auth provider or bearer middleware if restricting access.

## Content Freshness & Continuous Deploy

There is no periodic sync loop inside the container—it runs one incremental sync after boot. Ongoing freshness is driven by GitHub Actions:

1. `weekly-sync.yml` runs every Sunday at 06:00 UTC (or manually via workflow dispatch) and commits updated `docs/` to `main`.
2. `manual-rebuild-all.yml` can be triggered manually for a full corpus rebuild.
3. `deploy.yml` runs `flyctl deploy` on pushes to `main`, on completion of either sync workflow, and on manual dispatch.

Configure the `FLY_API_TOKEN` repository secret to enable continuous deploy:

```bash
fly tokens create deploy
```

## Operations

```bash
fly logs
fly status
fly releases
fly releases rollback
fly ssh console
```
