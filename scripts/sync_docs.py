#!/usr/bin/env python3
"""Synchronize Alliance MediaWiki documentation to local Markdown and search indexes."""

from __future__ import annotations

import argparse
import logging
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.logging import RichHandler
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
    TimeRemainingColumn,
)
from rich.table import Table

# Allow running directly as `python scripts/sync_docs.py` without installing the package.
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from alliance_docs_mcp.converter import WikiTextConverter  # noqa: E402
from alliance_docs_mcp.mirror import (  # noqa: E402
    MediaWikiClient,
    fetch_all_pages,
    fetch_page_contents,
    filter_to_target_language,
)
from alliance_docs_mcp.search_index import SearchIndex, SearchIndexUnavailable  # noqa: E402
from alliance_docs_mcp.storage import (  # noqa: E402
    DocumentationStorage,
    extract_category,
    parse_frontmatter,
    strip_language_suffix,
    title_to_filename,
)

console = Console()
logger = logging.getLogger(__name__)

DEFAULT_API_URL = "https://docs.alliancecan.ca/mediawiki/api.php"


def _configure_logging(verbose: bool = False) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(message)s",
        handlers=[
            logging.FileHandler("sync.log"),
            RichHandler(console=console, rich_tracebacks=True, show_time=False),
        ],
    )


def _prepare_search_index(
    docs_dir: str,
    index_dir: str | None,
    enable_index: bool,
    rebuild_index: bool,
) -> SearchIndex | None:
    if not enable_index:
        logger.info("Search indexing disabled (--no-index)")
        return None

    resolved_index_dir = Path(index_dir) if index_dir else Path(docs_dir) / "search_index"
    if rebuild_index and resolved_index_dir.exists():
        shutil.rmtree(resolved_index_dir)
        logger.info("Rebuilding search index at %s", resolved_index_dir)

    try:
        return SearchIndex(resolved_index_dir)
    except SearchIndexUnavailable as exc:
        logger.warning("Search index unavailable, continuing without it: %s", exc)
        return None


def _rebuild_all(docs_dir: str, index_dir: str | None) -> None:
    """Remove generated docs and search indexes for a clean rebuild."""
    docs_path = Path(docs_dir)
    targets = [
        docs_path / "pages",
        docs_path / "index.json",
        docs_path / "llms.txt",
        docs_path / "llms_full.txt",
        docs_path / "llms_full.txt.gz",
        Path(index_dir) if index_dir else docs_path / "search_index",
    ]
    for target in targets:
        if not target.exists():
            continue
        try:
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
            logger.info("Removed %s for rebuild", target)
        except OSError as exc:
            logger.warning("Failed to remove %s: %s", target, exc)


def _resolve_api_url() -> str:
    env_value = (os.getenv("MEDIAWIKI_API_URL") or "").strip()
    if env_value.startswith(("http://", "https://")):
        return env_value
    if env_value:
        logger.warning("MEDIAWIKI_API_URL is invalid; falling back to default.")
    return DEFAULT_API_URL


def _make_progress() -> Progress:
    return Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        MofNCompleteColumn(),
        TimeRemainingColumn(),
        console=console,
    )


def _process_and_save_pages(
    pages_with_content: list[dict[str, Any]],
    storage: DocumentationStorage,
    converter: WikiTextConverter,
    search_index: SearchIndex | None,
    strip_html: bool,
    show_progress: bool = False,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Convert, save, and batch-index a list of MediaWiki page records."""
    saved_pages: list[dict[str, Any]] = []
    index_docs: list[dict[str, Any]] = []
    errors: list[str] = []

    def _handle_page(page_data: dict[str, Any]) -> None:
        normalized_title = strip_language_suffix(page_data.get("title", ""))
        markdown_content = converter.convert_to_markdown(
            page_data["content"],
            page_data,
            strip_html=strip_html,
        )
        file_path = storage.save_page(page_data, markdown_content)

        saved_page = {
            "page_id": page_data["pageid"],
            "title": normalized_title,
            "url": page_data["url"],
            "category": extract_category(normalized_title),
            "last_modified": page_data["lastmodified"],
            "file_path": file_path,
            "slug": title_to_filename(normalized_title),
        }
        saved_pages.append(saved_page)

        if search_index is not None:
            _, body = parse_frontmatter(markdown_content)
            index_docs.append(
                {
                    "slug": saved_page["slug"],
                    "title": saved_page["title"],
                    "content": body,
                    "category": saved_page["category"],
                    "url": saved_page["url"],
                    "last_modified": saved_page["last_modified"],
                }
            )

    if show_progress:
        with _make_progress() as progress:
            task = progress.add_task(
                "[cyan]Converting to Markdown...", total=len(pages_with_content)
            )
            for page_data in pages_with_content:
                try:
                    _handle_page(page_data)
                except Exception as exc:
                    error_msg = f"{page_data.get('title', 'Unknown')}: {exc}"
                    errors.append(error_msg)
                    logger.error("Error processing page: %s", error_msg)
                progress.update(task, advance=1)
    else:
        for page_data in pages_with_content:
            try:
                _handle_page(page_data)
            except Exception as exc:
                error_msg = f"{page_data.get('title', 'Unknown')}: {exc}"
                errors.append(error_msg)
                logger.error("Error processing page: %s", error_msg)

    if search_index is not None and index_docs:
        search_index.index_pages(index_docs, optimize=True)

    return saved_pages, errors


def _merge_pages_by_slug(
    existing_pages: list[dict[str, Any]],
    updated_pages: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Merge incremental updates into the existing index, deduplicating by slug.

    Prefers `/en` subpage records over bare base pages when collapsing duplicates.
    """
    by_slug: dict[str, dict[str, Any]] = {}
    for page in existing_pages:
        slug = page.get("slug")
        if not slug:
            continue
        prev = by_slug.get(slug)
        if prev is None or (
            page.get("url", "").endswith("/en") and not prev.get("url", "").endswith("/en")
        ):
            by_slug[slug] = page

    for page in updated_pages:
        slug = page.get("slug")
        if not slug:
            continue
        prev = by_slug.get(slug)
        # Do not let a bare base-page edit clobber an explicit /en translation entry.
        if (
            prev is not None
            and prev.get("url", "").endswith("/en")
            and not page.get("url", "").endswith("/en")
        ):
            continue
        by_slug[slug] = page

    return list(by_slug.values())


def sync_documentation(
    enable_index: bool = True,
    rebuild_index: bool = False,
    index_dir: str | None = None,
    rebuild_all: bool = False,
    strip_html: bool = True,
) -> int:
    """Perform a full documentation sync."""
    api_url = _resolve_api_url()
    docs_dir = os.getenv("DOCS_DIR", "./docs")
    user_agent = os.getenv("USER_AGENT", "AllianceDocsMCP/1.0")

    console.print(
        Panel.fit(
            "[bold cyan]Alliance Documentation Synchronization[/bold cyan]\n"
            f"API: {api_url}\n"
            f"Docs: {docs_dir}",
            border_style="cyan",
        )
    )

    if rebuild_all:
        _rebuild_all(docs_dir, index_dir)

    storage = DocumentationStorage(docs_dir)
    search_index = _prepare_search_index(docs_dir, index_dir, enable_index, rebuild_index)
    converter = WikiTextConverter()
    start_time = datetime.now()

    try:
        with MediaWikiClient(api_url, user_agent) as client:
            with console.status("[bold green]Fetching page list from MediaWiki...", spinner="dots"):
                all_pages = fetch_all_pages(client)
            console.print(f"[green]✓[/green] Found [bold]{len(all_pages)}[/bold] pages")

            page_ids = [page["pageid"] for page in all_pages]
            console.print("\n[bold cyan]Fetching page content...[/bold cyan]")
            with _make_progress() as progress:
                fetch_task = progress.add_task("[cyan]Downloading pages...", total=len(page_ids))
                pages_with_content = fetch_page_contents(
                    client,
                    page_ids,
                    on_batch=lambda n: progress.update(fetch_task, advance=n),
                )
            console.print(
                f"[green]✓[/green] Downloaded [bold]{len(pages_with_content)}[/bold] pages\n"
            )

        console.print("[bold cyan]Processing and saving pages...[/bold cyan]")
        saved_pages, errors = _process_and_save_pages(
            pages_with_content,
            storage,
            converter,
            search_index,
            strip_html=strip_html,
            show_progress=True,
        )
        console.print(f"[green]✓[/green] Processed [bold]{len(saved_pages)}[/bold] pages\n")

        with console.status("[bold green]Updating index...", spinner="dots"):
            storage.update_index(saved_pages)
        console.print("[green]✓[/green] Index updated")

        with console.status("[bold green]Cleaning up old files...", spinner="dots"):
            storage.cleanup_old_files()
        console.print("[green]✓[/green] Cleanup complete")

        with console.status("[bold green]Building llms.txt files...", spinner="dots"):
            llms_txt_path = storage.build_llms_txt()
            llms_full_path = storage.build_llms_full_txt(compress=True)
        console.print(f"[green]✓[/green] Created {llms_txt_path}")
        console.print(f"[green]✓[/green] Created {llms_full_path}")

        duration = (datetime.now() - start_time).total_seconds()
        summary = Table(title="\n[bold cyan]Synchronization Summary[/bold cyan]", show_header=False)
        summary.add_column("Metric", style="cyan")
        summary.add_column("Value", style="green")
        summary.add_row("Total Pages", str(len(all_pages)))
        summary.add_row("Downloaded", str(len(pages_with_content)))
        summary.add_row("Saved Successfully", str(len(saved_pages)))
        summary.add_row("Errors", str(len(errors)))
        summary.add_row("Duration", f"{duration:.1f}s")
        summary.add_row("Pages/Second", f"{len(saved_pages) / max(duration, 1e-6):.1f}")
        console.print(summary)

        if errors:
            console.print(
                f"\n[yellow]⚠ {len(errors)} errors occurred. Check sync.log for details.[/yellow]"
            )
        return len(saved_pages)
    except Exception as exc:
        console.print(f"\n[bold red]✗ Synchronization failed: {exc}[/bold red]")
        logger.error("Synchronization failed: %s", exc)
        raise
    finally:
        if search_index is not None:
            search_index.close()


def sync_incremental(
    enable_index: bool = True,
    rebuild_index: bool = False,
    index_dir: str | None = None,
    rebuild_all: bool = False,
    strip_html: bool = True,
) -> int:
    """Perform an incremental sync of pages modified since the last run."""
    api_url = _resolve_api_url()
    docs_dir = os.getenv("DOCS_DIR", "./docs")
    user_agent = os.getenv("USER_AGENT", "AllianceDocsMCP/1.0")

    logger.info("Starting incremental synchronization")

    if rebuild_all:
        _rebuild_all(docs_dir, index_dir)

    storage = DocumentationStorage(docs_dir)
    search_index = _prepare_search_index(docs_dir, index_dir, enable_index, rebuild_index)
    converter = WikiTextConverter()

    try:
        with MediaWikiClient(api_url, user_agent) as client:
            index = storage.load_index()
            last_update = index.get("last_updated")

            if last_update:
                logger.info("Last update: %s", last_update)
                since_date = datetime.fromisoformat(last_update.replace("Z", "+00:00"))
                recent_changes = client.get_recent_changes(since=since_date, limit=500)
                logger.info("Found %d recent changes", len(recent_changes))
            else:
                logger.info("First run - fetching all pages")
                all_pages = fetch_all_pages(client)
                recent_changes = [
                    {"pageid": page["pageid"], "title": page["title"]} for page in all_pages
                ]

            filtered_changes = filter_to_target_language(recent_changes)
            if len(filtered_changes) != len(recent_changes):
                logger.info(
                    "Filtered %d non-target recent changes",
                    len(recent_changes) - len(filtered_changes),
                )

            if not filtered_changes:
                logger.info("No changes found")
                return 0

            page_ids = [change["pageid"] for change in filtered_changes]
            pages_with_content = fetch_page_contents(client, page_ids)

        saved_pages, _ = _process_and_save_pages(
            pages_with_content,
            storage,
            converter,
            search_index,
            strip_html=strip_html,
            show_progress=False,
        )

        merged_pages = _merge_pages_by_slug(storage.get_all_pages(), saved_pages)
        storage.update_index(merged_pages)

        logger.info("Building llms.txt files...")
        storage.build_llms_txt()
        storage.build_llms_full_txt(compress=True)

        logger.info("Incremental sync completed. Processed %d pages.", len(saved_pages))
        return len(saved_pages)
    except Exception as exc:
        logger.error("Incremental synchronization failed: %s", exc)
        raise
    finally:
        if search_index is not None:
            search_index.close()


def main() -> None:
    strip_html_disabled_env = os.getenv("DISABLE_STRIP_HTML", "").lower() in ("1", "true", "yes")

    parser = argparse.ArgumentParser(description="Sync Alliance documentation")
    parser.add_argument(
        "--incremental",
        action="store_true",
        help="Perform incremental sync (only changed pages)",
    )
    parser.add_argument("--verbose", "-v", action="store_true", help="Enable verbose logging")
    parser.add_argument(
        "--no-strip-html",
        action="store_true",
        help="Skip stripping HTML tags from converted markdown",
    )
    parser.add_argument(
        "--no-index",
        action="store_true",
        help="Skip building/updating the search index",
    )
    parser.add_argument(
        "--rebuild-index",
        action="store_true",
        help="Rebuild the search index before syncing",
    )
    parser.add_argument(
        "--rebuild-all",
        action="store_true",
        help="Remove docs, llms files, and all indexes before syncing",
    )
    parser.add_argument(
        "--index-dir",
        type=str,
        default=None,
        help="Optional path for the search index (defaults to DOCS_DIR/search_index)",
    )

    args = parser.parse_args()
    _configure_logging(verbose=args.verbose)
    strip_html = not (strip_html_disabled_env or args.no_strip_html)

    sync_fn = sync_incremental if args.incremental else sync_documentation
    try:
        result = sync_fn(
            enable_index=not args.no_index,
            rebuild_index=args.rebuild_index,
            index_dir=args.index_dir,
            rebuild_all=args.rebuild_all,
            strip_html=strip_html,
        )
        print(f"Sync completed successfully. Processed {result} pages.")
        sys.exit(0)
    except Exception as exc:
        logger.error("Sync failed: %s", exc)
        sys.exit(1)


if __name__ == "__main__":
    main()
