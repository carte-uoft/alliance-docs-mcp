"""FastMCP server for Digital Research Alliance of Canada documentation."""

from __future__ import annotations

import asyncio
import gzip
import logging
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from fastmcp import FastMCP
from fastmcp.exceptions import ResourceError, ToolError
from fastmcp.server.lifespan import lifespan
from mcp_types import ToolAnnotations
from pydantic import Field
from starlette.requests import Request
from starlette.responses import PlainTextResponse

from .models import PageIndexEntry, PageInfo, PageSummary, RelatedPage, SearchHit
from .search_index import SearchIndex, SearchIndexUnavailable
from .storage import DocumentationStorage

logger = logging.getLogger(__name__)

_READ_ONLY = ToolAnnotations(read_only_hint=True, idempotent_hint=True)


def _discover_docs_directory() -> Path:
    """Locate the directory containing mirrored documentation files."""
    candidates: list[Path] = []
    if configured := os.getenv("DOCS_DIR"):
        candidates.append(Path(configured))

    module_path = Path(__file__).resolve()
    candidates.extend(
        [
            Path.cwd() / "docs",
            module_path.parent / "docs",
            module_path.parents[1] / "docs",
            module_path.parents[2] / "docs",
        ]
    )

    for candidate in candidates:
        if candidate.is_dir():
            return candidate.resolve()

    raise FileNotFoundError("Documentation directory not found. Set DOCS_DIR to the docs path.")


@dataclass
class ServerState:
    """Runtime state initialized once at server startup."""

    docs_path: Path | None
    storage: DocumentationStorage | None
    search_index: SearchIndex | None


# Populated by app_lifespan; tools and resources read from these.
docs_path: Path | None = None
storage: DocumentationStorage | None = None
search_index: SearchIndex | None = None


def _env_flag(name: str) -> bool:
    return os.getenv(name, "").lower() in ("1", "true", "yes")


def _build_search_index(
    resolved_docs_path: Path, doc_storage: DocumentationStorage
) -> SearchIndex | None:
    if _env_flag("DISABLE_SEARCH_INDEX"):
        logger.info("Search index disabled via DISABLE_SEARCH_INDEX")
        return None
    try:
        index_dir = Path(os.getenv("SEARCH_INDEX_DIR", resolved_docs_path / "search_index"))
        idx = SearchIndex(index_dir)
        if idx.is_empty():
            count = idx.populate_from_storage(doc_storage)
            logger.info("Populated search index with %d pages", count)
        return idx
    except Exception as exc:  # pragma: no cover - defensive initialization
        logger.warning("Search index unavailable, falling back to file search: %s", exc)
        return None


def build_state() -> ServerState:
    """Discover docs and build runtime indexes."""
    resolved = _discover_docs_directory()
    doc_storage = DocumentationStorage(resolved)
    return ServerState(
        docs_path=resolved,
        storage=doc_storage,
        search_index=_build_search_index(resolved, doc_storage),
    )


def _apply_state(state: ServerState) -> None:
    global docs_path, storage, search_index
    docs_path = state.docs_path
    storage = state.storage
    search_index = state.search_index


@lifespan
async def app_lifespan(server):
    """Initialize storage and search index on startup, closing the index on shutdown."""
    state = await asyncio.to_thread(build_state)
    _apply_state(state)
    logger.info("Alliance Docs MCP server ready (docs=%s)", state.docs_path)
    try:
        yield {}
    finally:
        if state.search_index is not None:
            state.search_index.close()


mcp = FastMCP("Alliance Docs", lifespan=app_lifespan)


def _require_storage(error_cls: type[Exception] = ToolError) -> DocumentationStorage:
    if storage is None:
        raise error_cls("Documentation storage is not initialized")
    return storage


def _format_timestamp(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _to_page_summary(page: dict[str, Any]) -> PageSummary:
    return PageSummary(
        title=page.get("title"),
        url=page.get("url"),
        category=page.get("category"),
        slug=page.get("slug"),
        last_modified=page.get("last_modified"),
    )


def _resolve_page_path(file_path: str) -> Path:
    if storage is not None and hasattr(storage, "resolve_page_path"):
        return storage.resolve_page_path(file_path)
    path = Path(file_path)
    if path.is_absolute():
        return path
    if path.parts and path.parts[0] == "docs":
        path = Path(*path.parts[1:])
    return (docs_path / path).resolve() if docs_path else path.resolve()


@mcp.resource("alliance-docs://page/{slug}", mime_type="text/markdown")
def page_resource(slug: str) -> str:
    """Return the markdown content of a documentation page."""
    doc_storage = _require_storage(ResourceError)
    page = doc_storage.get_page_by_slug(slug)
    if not page:
        raise ResourceError(f"Page not found: {slug}")

    absolute_path = _resolve_page_path(page["file_path"])
    if not absolute_path.exists():
        raise ResourceError(f"Page file missing on disk: {slug}")

    if absolute_path.suffix == ".gz":
        with gzip.open(absolute_path, "rt", encoding="utf-8") as fh:
            return fh.read()
    return absolute_path.read_text(encoding="utf-8")


@mcp.resource("alliance-docs://pages", mime_type="application/json")
def pages_index() -> list[dict[str, Any]]:
    """Discovery index: every page's slug, title, url, and category."""
    doc_storage = _require_storage(ResourceError)
    return [
        PageIndexEntry(
            slug=page["slug"],
            title=page.get("title"),
            url=page.get("url"),
            category=page.get("category"),
        ).model_dump()
        for page in doc_storage.get_all_pages()
    ]


@mcp.tool(annotations=_READ_ONLY)
async def search_docs(
    query: Annotated[str, Field(description="Search terms to look for.")],
    category: Annotated[str | None, Field(description="Restrict results to this category.")] = None,
    limit: Annotated[int, Field(ge=1, description="Maximum number of results.")] = 20,
    search_content: Annotated[
        bool, Field(description="Search full page content, not just titles.")
    ] = True,
    fuzzy: Annotated[bool, Field(description="Allow approximate (fuzzy) matches.")] = False,
) -> list[SearchHit]:
    """Search documentation using the full-text index with file-search fallback."""
    doc_storage = _require_storage()
    if limit <= 0 or not query.strip():
        return []

    if search_content and search_index is not None:
        try:
            hits = await asyncio.to_thread(
                search_index.search, query, category=category, limit=limit, fuzzy=fuzzy
            )
            return [
                SearchHit(
                    title=hit.get("title"),
                    url=hit.get("url"),
                    category=hit.get("category"),
                    slug=hit.get("slug"),
                    last_modified=_format_timestamp(hit.get("last_modified")),
                    score=hit.get("score"),
                    snippet=hit.get("highlights"),
                )
                for hit in hits
            ]
        except SearchIndexUnavailable:
            logger.warning("Search index unavailable, falling back to file search")
        except Exception as exc:
            logger.error("Full-text search failed: %s", exc, exc_info=True)
            raise ToolError(f"Search failed: {exc}") from exc

    try:
        pages = await asyncio.to_thread(doc_storage.search_pages, query, category, search_content)
    except Exception as exc:
        logger.error("File-based search failed: %s", exc, exc_info=True)
        raise ToolError(f"Search failed: {exc}") from exc

    return [
        SearchHit(
            title=page.get("title"),
            url=page.get("url"),
            category=page.get("category"),
            slug=page.get("slug"),
            last_modified=page.get("last_modified"),
        )
        for page in pages[:limit]
    ]


@mcp.tool(annotations=_READ_ONLY)
async def list_categories() -> list[str]:
    """List all available documentation categories."""
    return _require_storage().get_categories()


def _heuristic_related(
    doc_storage: DocumentationStorage, page: dict[str, Any], limit: int
) -> list[RelatedPage]:
    """Title-token and category fallback when content similarity is unavailable."""
    base_tokens = set((page.get("title") or "").lower().split())
    base_slug = page.get("slug")
    base_category = page.get("category")
    candidates: list[tuple[int, dict[str, Any]]] = []

    for candidate in doc_storage.get_all_pages():
        if candidate.get("slug") == base_slug:
            continue
        score = 2 if candidate.get("category") == base_category else 0
        score += len(base_tokens & set((candidate.get("title") or "").lower().split()))
        if score > 0:
            candidates.append((score, candidate))

    candidates.sort(key=lambda item: item[0], reverse=True)
    return [
        RelatedPage(
            title=candidate.get("title"),
            url=candidate.get("url"),
            category=candidate.get("category"),
            slug=candidate.get("slug"),
            last_modified=candidate.get("last_modified"),
            score=float(score),
        )
        for score, candidate in candidates[:limit]
    ]


@mcp.tool(annotations=_READ_ONLY)
async def get_page_by_title(
    title: Annotated[str, Field(description="Exact page title to look up.")],
) -> PageSummary | None:
    """Find a page by exact title (case-insensitive). Returns None if not found."""
    doc_storage = _require_storage()
    if hasattr(doc_storage, "get_page_by_title"):
        page = doc_storage.get_page_by_title(title)
    else:
        target = title.lower()
        page = next(
            (p for p in doc_storage.get_all_pages() if p.get("title", "").lower() == target),
            None,
        )
    return _to_page_summary(page) if page else None


@mcp.tool(annotations=_READ_ONLY)
async def list_recent_updates(
    limit: Annotated[int, Field(ge=1, description="Maximum number of pages.")] = 10,
) -> list[PageSummary]:
    """List recently updated pages."""
    return [_to_page_summary(page) for page in _require_storage().get_recent_pages(limit)]


@mcp.tool(annotations=_READ_ONLY)
async def find_related_pages(
    slug: Annotated[str, Field(description="Slug of the page to find relations for.")],
    limit: Annotated[int, Field(ge=1, description="Maximum number of related pages.")] = 5,
) -> list[RelatedPage]:
    """Find related pages via content similarity, falling back to title/category overlap."""
    doc_storage = _require_storage()
    page = doc_storage.get_page_by_slug(slug)
    if not page:
        raise ToolError(f"Page not found: {slug}")
    if limit <= 0:
        return []

    if search_index is not None:
        try:
            results = await asyncio.to_thread(search_index.more_like_this, slug, limit=limit)
            if results:
                return [
                    RelatedPage(
                        title=hit.get("title"),
                        url=hit.get("url"),
                        category=hit.get("category"),
                        slug=hit.get("slug"),
                        score=hit.get("score"),
                        last_modified=_format_timestamp(hit.get("last_modified")),
                    )
                    for hit in results
                ]
        except SearchIndexUnavailable as exc:
            logger.warning("Search index unavailable for related %s: %s", slug, exc)
        except Exception as exc:
            logger.error("Related lookup error for %s: %s", slug, exc, exc_info=True)

    return _heuristic_related(doc_storage, page, limit)


@mcp.tool(annotations=_READ_ONLY)
async def get_page_info(
    slug: Annotated[str, Field(description="Slug of the page.")],
) -> PageInfo:
    """Get detailed metadata for a page."""
    doc_storage = _require_storage()
    page_data = doc_storage.get_page_by_slug(slug)
    if not page_data:
        raise ToolError(f"Page not found: {slug}")

    page_content = await asyncio.to_thread(doc_storage.load_page, page_data["file_path"])
    if not page_content:
        raise ToolError(f"Could not load page: {slug}")

    return PageInfo(
        title=page_data.get("title"),
        url=page_data.get("url"),
        category=page_data.get("category"),
        slug=page_data.get("slug"),
        last_modified=page_data.get("last_modified"),
        page_id=page_data.get("page_id"),
        metadata=page_content["metadata"],
    )


@mcp.tool(annotations=_READ_ONLY)
async def list_all_pages() -> list[PageSummary]:
    """List all available documentation pages."""
    return [_to_page_summary(page) for page in _require_storage().get_all_pages()]


@mcp.tool(annotations=_READ_ONLY)
async def get_page_content(
    slug: Annotated[str, Field(description="Slug of the page (filename stem).")],
) -> str:
    """Get the full markdown content of a page."""
    doc_storage = _require_storage()
    page_data = doc_storage.get_page_by_slug(slug)
    if not page_data:
        raise ToolError(f"Page not found: {slug}")

    page_content = await asyncio.to_thread(doc_storage.load_page, page_data["file_path"])
    if not page_content:
        raise ToolError(f"Could not load page: {slug}")

    return page_content["content"]


# MCP Prompts


@mcp.prompt(
    name="documentation_search_guide",
    description="Guide for effectively searching Alliance documentation",
    tags={"search", "documentation"},
)
def documentation_search_guide(query: str, category: str | None = None) -> str:
    """Prompt guiding a search across Alliance documentation."""
    filter_note = (
        f'- Filter by category: "{category}"'
        if category
        else "- Add a category filter if results are too broad"
    )
    return (
        f"Search the Alliance documentation for: {query}\n\n"
        f'1. Call `search_docs(query="{query}"'
        + (f', category="{category}"' if category else "")
        + ").\n"
        f"{filter_note}\n"
        "2. Check relevance scores, snippets, and categories to pick the best matches.\n"
        "3. Call `get_page_content` on relevant slugs to read the full pages."
    )


@mcp.prompt(
    name="technical_question_template",
    description="Template for answering technical questions using documentation",
    tags={"technical", "question", "documentation"},
)
def technical_question_template(question: str, context: str | None = None) -> str:
    """Prompt guiding a documentation-backed technical answer."""
    ctx_line = f"\nContext: {context}\n" if context else "\n"
    return (
        f"Answer this technical question using the Alliance documentation: {question}"
        f"{ctx_line}\n"
        "1. Call `search_docs` to locate relevant pages.\n"
        "2. Read the top matches with `get_page_content`.\n"
        "3. Use `find_related_pages` on key pages to catch prerequisites or companion guides.\n"
        "4. Synthesize a concrete answer with commands, configs, and caveats from the docs."
    )


@mcp.prompt(
    name="category_exploration_guide",
    description="Guide for exploring documentation by category",
    tags={"category", "exploration", "documentation"},
)
def category_exploration_guide(category: str, purpose: str | None = None) -> str:
    """Prompt guiding exploration of a documentation category."""
    purpose_line = f"\nPurpose: {purpose}\n" if purpose else "\n"
    return (
        f'Explore the "{category}" category in the Alliance documentation.'
        f"{purpose_line}\n"
        "1. Call `list_categories` if you need to confirm exact category names.\n"
        f'2. Call `search_docs` with `category="{category}"` (or `list_all_pages`) to inspect pages.\n'
        "3. Use `get_page_content` and `find_related_pages` to read the most relevant entries."
    )


@mcp.prompt(
    name="related_content_discovery",
    description="Guide for finding related documentation pages",
    tags={"related", "discovery", "documentation"},
)
def related_content_discovery(topic: str, goal: str | None = None) -> str:
    """Prompt guiding related-page discovery."""
    goal_line = f"\nGoal: {goal}\n" if goal else "\n"
    return (
        f"Find documentation pages related to: {topic}"
        f"{goal_line}\n"
        "1. Find the starting page slug via `search_docs` or `get_page_by_title`.\n"
        "2. Call `find_related_pages(slug=...)` to rank related pages by content similarity "
        "(higher scores indicate stronger overlap).\n"
        "3. Read relevant matches with `get_page_content`."
    )


@mcp.prompt(
    name="getting_started_helper",
    description="Template for helping new users get started",
    tags={"getting-started", "onboarding", "documentation"},
)
def getting_started_helper(use_case: str) -> str:
    """Prompt guiding onboarding help for new Alliance users."""
    return (
        f"Help a new user get started with: {use_case}\n\n"
        f'1. Call `search_docs(query="{use_case}", category="Getting Started")`.\n'
        "2. Check `list_recent_updates` for recent onboarding changes.\n"
        "3. Read matching guides with `get_page_content` and follow up with `find_related_pages`.\n"
        "4. Give clear, step-by-step instructions grounded in the documentation."
    )


@mcp.custom_route("/health", methods=["GET"])
async def health_check(request: Request) -> PlainTextResponse:
    """Liveness probe endpoint."""
    return PlainTextResponse("ok")


@mcp.custom_route("/", methods=["GET"])
async def root(request: Request) -> PlainTextResponse:
    """Basic status response."""
    return PlainTextResponse("Alliance Docs MCP server is running. Check /health for status.")


def main() -> None:
    """Run the MCP server over stdio for local development."""
    import argparse

    parser = argparse.ArgumentParser(description="Alliance Docs MCP Server")
    parser.add_argument("--verbose", action="store_true", help="Enable verbose logging")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )
    logger.info("Starting Alliance Docs MCP Server")
    mcp.run()


if __name__ == "__main__":
    main()
