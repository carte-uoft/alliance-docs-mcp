"""Full-text search index backed by Whoosh."""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from whoosh import index
from whoosh.analysis import StemmingAnalyzer
from whoosh.fields import DATETIME, ID, KEYWORD, TEXT, Schema
from whoosh.qparser import FuzzyTermPlugin, MultifieldParser, OrGroup
from whoosh.query import Term

logger = logging.getLogger(__name__)

_QUERY_OPERATORS = frozenset({"AND", "OR", "NOT"})
_BARE_TERM_RE = re.compile(r"^[A-Za-z0-9_-]{3,}$")
_SPECIAL_QUERY_SYNTAX = ('"', "~", "*", "?", ":")


class SearchIndexUnavailable(Exception):
    """Raised when the search index cannot be used."""


def _fuzzify_query(query: str) -> str:
    """Append `~` to bare terms when the caller requested fuzzy search without explicit syntax."""
    if any(ch in query for ch in _SPECIAL_QUERY_SYNTAX):
        return query
    tokens = query.split()
    return " ".join(
        f"{tok}~" if tok not in _QUERY_OPERATORS and _BARE_TERM_RE.match(tok) else tok
        for tok in tokens
    )


class SearchIndex:
    """Whoosh-based full-text search and content similarity index."""

    def __init__(self, index_dir: Path, enabled: bool = True) -> None:
        self.enabled = enabled
        self.index_dir = Path(index_dir)
        self.schema = self._build_schema()
        self._index = self._create_or_open_index() if enabled else None

    def _build_schema(self) -> Schema:
        return Schema(
            slug=ID(stored=True, unique=True),
            title=TEXT(stored=True, analyzer=StemmingAnalyzer()),
            content=TEXT(stored=True, analyzer=StemmingAnalyzer()),
            category=KEYWORD(stored=True, lowercase=True, commas=True, scorable=True),
            url=ID(stored=True),
            last_modified=DATETIME(stored=True),
        )

    def _create_or_open_index(self):
        self.index_dir.mkdir(parents=True, exist_ok=True)
        try:
            if index.exists_in(self.index_dir):
                return index.open_dir(self.index_dir)
            return index.create_in(self.index_dir, self.schema)
        except Exception as exc:  # pragma: no cover - defensive logging
            logger.error("Unable to initialize search index: %s", exc)
            raise SearchIndexUnavailable(str(exc)) from exc

    def close(self) -> None:
        """Close the underlying Whoosh index."""
        if self._index is not None:
            self._index.close()
            self._index = None

    @staticmethod
    def _normalize_datetime(value: Any) -> datetime | None:
        if isinstance(value, datetime):
            return value
        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                return None
        return None

    def index_page(
        self,
        slug: str,
        title: str,
        content: str,
        category: str,
        url: str,
        last_modified: Any,
    ) -> None:
        """Add or update a single page in the index."""
        self.index_pages(
            [
                {
                    "slug": slug,
                    "title": title,
                    "content": content,
                    "category": category,
                    "url": url,
                    "last_modified": last_modified,
                }
            ]
        )

    def index_pages(self, pages: Iterable[dict[str, Any]], optimize: bool = False) -> int:
        """Batch-index pages in a single Whoosh writer transaction.

        Deduplicates by slug within the batch so `unique=True` holds cleanly
        inside a single uncommitted transaction.
        """
        if not self.enabled or not self._index:
            return 0

        deduped: dict[str, dict[str, Any]] = {}
        for page in pages:
            slug = page.get("slug") or ""
            if slug:
                deduped[slug] = page

        if not deduped:
            return 0

        try:
            with self._index.writer() as writer:
                for slug, page in deduped.items():
                    writer.update_document(
                        slug=slug,
                        title=page.get("title") or slug,
                        content=page.get("content") or "",
                        category=page.get("category") or "General",
                        url=page.get("url") or "",
                        last_modified=self._normalize_datetime(page.get("last_modified")),
                    )
            if optimize:
                self.optimize()
            return len(deduped)
        except Exception as exc:
            logger.warning("Failed to batch-index %d pages: %s", len(deduped), exc)
            return 0

    def search(
        self,
        query: str,
        category: str | None = None,
        limit: int = 20,
        fuzzy: bool = False,
    ) -> list[dict[str, Any]]:
        """Search the index with relevance ranking and content highlights."""
        if not self.enabled or not self._index:
            raise SearchIndexUnavailable("Search index disabled or unavailable")
        if limit <= 0 or not query or not query.strip():
            return []

        try:
            with self._index.searcher() as searcher:
                parser = MultifieldParser(
                    ["title", "content"],
                    schema=self._index.schema,
                    fieldboosts={"title": 2.0, "content": 1.0},
                    group=OrGroup.factory(0.9),
                )
                effective_query = query
                if fuzzy:
                    parser.add_plugin(FuzzyTermPlugin())
                    effective_query = _fuzzify_query(query)

                parsed_query = parser.parse(effective_query)
                category_filter = Term("category", category.lower()) if category else None

                results = searcher.search(parsed_query, limit=limit, filter=category_filter)
                return [
                    {
                        "title": hit.get("title"),
                        "slug": hit.get("slug"),
                        "url": hit.get("url"),
                        "category": hit.get("category"),
                        "score": hit.score,
                        "highlights": hit.highlights("content", top=3),
                        "last_modified": hit.get("last_modified"),
                    }
                    for hit in results
                ]
        except SearchIndexUnavailable:
            raise
        except Exception as exc:
            logger.warning("Search failed: %s", exc)
            raise SearchIndexUnavailable(str(exc)) from exc

    def more_like_this(self, slug: str, limit: int = 5) -> list[dict[str, Any]]:
        """Return pages most similar in content to `slug` (excluding itself)."""
        if not self.enabled or not self._index:
            raise SearchIndexUnavailable("Search index disabled or unavailable")
        if limit <= 0:
            return []

        try:
            with self._index.searcher() as searcher:
                docnum = searcher.document_number(slug=slug)
                if docnum is None:
                    return []

                stored = searcher.stored_fields(docnum) or {}
                content = stored.get("content") or ""
                if not content:
                    return []

                results = searcher.more_like(docnum, "content", text=content, top=limit + 1)
                hits: list[dict[str, Any]] = []
                for hit in results:
                    if hit.get("slug") == slug:
                        continue
                    hits.append(
                        {
                            "title": hit.get("title"),
                            "slug": hit.get("slug"),
                            "url": hit.get("url"),
                            "category": hit.get("category"),
                            "score": hit.score,
                            "last_modified": hit.get("last_modified"),
                        }
                    )
                    if len(hits) >= limit:
                        break
                return hits
        except SearchIndexUnavailable:
            raise
        except Exception as exc:
            logger.warning("more_like_this failed for %s: %s", slug, exc)
            raise SearchIndexUnavailable(str(exc)) from exc

    def is_empty(self) -> bool:
        """Return True if the index contains no documents."""
        if not self.enabled or not self._index:
            return True
        try:
            with self._index.searcher() as searcher:
                return searcher.doc_count() == 0
        except Exception as exc:
            logger.debug("Error checking if index is empty: %s", exc)
            return True

    def populate_from_storage(self, storage) -> int:
        """Bulk-populate the index from all pages in DocumentationStorage."""
        if not self.enabled or not self._index:
            return 0

        pages = storage.get_all_pages()
        logger.info("Populating search index from %d pages...", len(pages))

        docs: list[dict[str, Any]] = []
        for page in pages:
            file_path = page.get("file_path")
            if not file_path:
                continue
            page_data = storage.load_page(file_path)
            if not page_data:
                logger.debug("Skipping %s: could not load content", page.get("slug"))
                continue
            docs.append(
                {
                    "slug": page.get("slug", ""),
                    "title": page.get("title", ""),
                    "content": page_data.get("content", ""),
                    "category": page.get("category", "General"),
                    "url": page.get("url", ""),
                    "last_modified": page.get("last_modified"),
                }
            )

        count = self.index_pages(docs, optimize=True)
        logger.info("Populated search index with %d pages", count)
        return count

    def optimize(self) -> None:
        """Merge segments to optimize index storage."""
        if not self.enabled or not self._index:
            return
        try:
            self._index.optimize()
        except Exception as exc:
            logger.debug("Index optimize failed: %s", exc)


__all__ = ["SearchIndex", "SearchIndexUnavailable"]
