# Alliance Documentation MCP Server

A Model Context Protocol (MCP) server providing programmatic access to the Digital Research Alliance of Canada's technical documentation. It mirrors pages from the Alliance MediaWiki site into local Markdown files and exposes full-text search, related-page discovery, resources, and prompt templates via FastMCP.

## Quick Start

Requires Python 3.11+ and [uv](https://github.com/astral-sh/uv).

```bash
git clone <repository-url>
cd alliance-docs-mcp
uv sync
uv run python -m alliance_docs_mcp.server
```

To run over HTTP via FastMCP (configured in [`fastmcp.json`](fastmcp.json)):

```bash
uv run fastmcp run fastmcp.json
```

## MCP Interface

### Tools

All tools are read-only, idempotent, return typed Pydantic models, and raise `ToolError` on backend or missing-page failures (empty search matches return `[]`).

| Tool | Description |
| --- | --- |
| `search_docs(query, category=None, limit=20, search_content=True, fuzzy=False)` | Full-text Whoosh search with relevance scores and snippets; falls back to file search if index is unavailable. |
| `get_page_content(slug)` | Return the full Markdown content of a page. |
| `get_page_info(slug)` | Return page metadata and YAML frontmatter fields. |
| `get_page_by_title(title)` | Case-insensitive exact title lookup (`None` if not found). |
| `find_related_pages(slug, limit=5)` | Content-similarity lookup via Whoosh `more_like_this`, with title/category fallback. |
| `list_categories()` | List all documentation categories. |
| `list_recent_updates(limit=10)` | List the most recently modified pages. |
| `list_all_pages()` | List summaries of all mirrored pages. |

### Resources

- `alliance-docs://page/{slug}` — Markdown content of an individual page (served on demand; transparently decompresses `.md.gz`).
- `alliance-docs://pages` — JSON discovery index of all pages (`slug`, `title`, `url`, `category`).

### Prompts

- `documentation_search_guide(query, category=None)`
- `technical_question_template(question, context=None)`
- `category_exploration_guide(category, purpose=None)`
- `related_content_discovery(topic, goal=None)`
- `getting_started_helper(use_case)`

## Documentation Sync

The repository ships with a mirrored corpus under `docs/` refreshed weekly by `.github/workflows/weekly-sync.yml`.

```bash
uv run python scripts/sync_docs.py                 # Full sync
uv run python scripts/sync_docs.py --incremental   # Only pages changed since last sync
uv run python scripts/sync_docs.py --rebuild-index # Rebuild Whoosh index
uv run python scripts/sync_docs.py --rebuild-all   # Wipe docs and rebuild from scratch
uv run python scripts/sync_docs.py --no-index      # Skip Whoosh indexing
```

Each sync also regenerates:
- `docs/llms.txt` — directory of all page titles, categories, and URLs.
- `docs/llms_full.txt` — concatenated corpus (gzipped to `.gz` when ≥ 50 MB).

Individual pages ≥ 10 MB are stored as `.md.gz` and decompressed transparently at read time.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `DOCS_DIR` | `./docs` (`/data/docs` in Docker) | Mirrored documentation directory |
| `MEDIAWIKI_API_URL` | `https://docs.alliancecan.ca/mediawiki/api.php` | Upstream MediaWiki API |
| `USER_AGENT` | `AllianceDocsMCP/1.0` | HTTP `User-Agent` header |
| `SEARCH_INDEX_DIR` | `$DOCS_DIR/search_index` | Custom Whoosh index location |
| `DISABLE_SEARCH_INDEX` | unset | Set to `1`/`true`/`yes` to disable Whoosh |
| `DISABLE_STRIP_HTML` | unset | Set to `1`/`true`/`yes` to keep raw HTML during sync |

Local stdio CLI accepts `--verbose` for debug logging.

## Deployment

### Docker

The Docker image bakes the committed `docs/` directory into `/app/docs`. On boot, `docker-entrypoint.sh` primes `DOCS_DIR` if empty, starts the FastMCP HTTP server on port `8080` (`/mcp/` for MCP, `/health` for liveness), and then triggers a background incremental sync once healthy.

- `RUN_SYNC_ON_START=0` — disable startup sync.
- `SYNC_MODE=full` — run a full sync instead of incremental on startup.

### Fly.io

Configured in [`fly.toml`](fly.toml) with auto-deploy via `.github/workflows/deploy.yml`. See [`docs/deploy-fly.md`](docs/deploy-fly.md).

## Project Structure

```text
alliance-docs-mcp/
├── src/alliance_docs_mcp/
│   ├── converter.py     # WikiText -> Markdown + YAML frontmatter
│   ├── mirror.py        # MediaWiki API client & language filtering
│   ├── models.py        # Pydantic response schemas
│   ├── search_index.py  # Whoosh full-text search & more-like-this
│   ├── server.py        # FastMCP server, tools, resources, prompts
│   └── storage.py       # Disk storage, stat-cached index, llms.txt builders
├── scripts/sync_docs.py # CLI sync runner
├── docs/                # Mirrored corpus (pages/, index.json, llms*.txt)
├── tests/               # Pytest suite
├── fastmcp.json         # FastMCP HTTP deployment config
├── Dockerfile
└── fly.toml
```

## Development

```bash
uv run pytest
uv run ruff check src/ tests/ scripts/
uv run ruff format --check src/ tests/ scripts/
```
