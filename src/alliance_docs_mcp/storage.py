"""File storage and retrieval for mirrored documentation."""

from __future__ import annotations

import gzip
import json
import logging
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)

_INVALID_FILENAME_CHARS_RE = re.compile(r'[ /\\:*?"<>|_]+')
_CATEGORY_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("getting", "started", "setup", "install"), "Getting Started"),
    (("user", "guide", "tutorial"), "User Guide"),
    (("api", "reference", "technical"), "Technical Reference"),
    (("troubleshoot", "problem", "issue"), "Troubleshooting"),
)


def strip_language_suffix(title: str) -> str:
    """Remove trailing English language markers like '/en' or '_en'."""
    if not title:
        return title
    trimmed = title.strip()
    lowered = trimmed.lower()
    for suffix in ("/en", "_en"):
        if lowered.endswith(suffix):
            return trimmed[: -len(suffix)]
    return trimmed


def extract_category(title: str) -> str:
    """Derive a documentation category from a page title."""
    if ":" in title:
        return title.split(":", 1)[0]
    title_lower = title.lower()
    for keywords, category in _CATEGORY_RULES:
        if any(word in title_lower for word in keywords):
            return category
    return "General"


def title_to_filename(title: str) -> str:
    """Convert a page title to a filesystem-safe stem."""
    cleaned = strip_language_suffix(title)
    return _INVALID_FILENAME_CHARS_RE.sub("_", cleaned).strip("_")


def parse_frontmatter(content: str) -> tuple[dict[str, Any], str]:
    """Split optional YAML frontmatter from markdown content."""
    if not content.startswith("---\n"):
        return {}, content

    lines = content.split("\n")
    end_marker = next(
        (i for i, line in enumerate(lines[1:], 1) if line.strip() == "---"),
        None,
    )
    if end_marker is None:
        return {}, content

    raw_yaml = "\n".join(lines[1:end_marker])
    try:
        frontmatter = yaml.safe_load(raw_yaml) or {}
        if not isinstance(frontmatter, dict):
            frontmatter = {}
    except yaml.YAMLError as exc:
        logger.warning("Error parsing frontmatter: %s", exc)
        frontmatter = {}

    return frontmatter, "\n".join(lines[end_marker + 1 :])


class DocumentationStorage:
    """Handles storage, caching, and retrieval of mirrored documentation."""

    def __init__(self, docs_dir: str | Path = "./docs", compress_threshold_mb: int = 10) -> None:
        self.docs_dir = Path(docs_dir)
        self.pages_dir = self.docs_dir / "pages"
        self.index_file = self.docs_dir / "index.json"
        self.compress_threshold_bytes = max(compress_threshold_mb, 0) * 1024 * 1024

        self.docs_dir.mkdir(parents=True, exist_ok=True)
        self.pages_dir.mkdir(parents=True, exist_ok=True)

        # Stat-keyed cache of index.json to avoid reparsing on every lookup.
        self._index_cache_key: tuple[int, int] | None = None
        self._index_cache: dict[str, Any] | None = None
        self._by_slug: dict[str, dict[str, Any]] = {}
        self._by_title: dict[str, dict[str, Any]] = {}

    def resolve_page_path(self, file_path: str | Path) -> Path:
        """Resolve a stored page path against docs_dir when relative."""
        path = Path(file_path)
        if path.is_absolute():
            return path
        if path.parts and path.parts[0] == "docs":
            path = Path(*path.parts[1:])
        return (self.docs_dir / path).resolve()

    def save_page(self, page_data: dict[str, Any], markdown_content: str) -> str:
        """Save a page as plain or gzipped markdown and return its path."""
        normalized_title = strip_language_suffix(page_data.get("title", ""))
        category = extract_category(normalized_title)
        category_dir = self.pages_dir / category
        category_dir.mkdir(parents=True, exist_ok=True)

        filename = title_to_filename(normalized_title)
        base_path = category_dir / f"{filename}.md"
        gz_path = base_path.with_suffix(".md.gz")

        encoded = markdown_content.encode("utf-8")
        should_compress = (
            self.compress_threshold_bytes > 0 and len(encoded) >= self.compress_threshold_bytes
        )
        file_path = gz_path if should_compress else base_path

        stale_path = base_path if should_compress else gz_path
        try:
            stale_path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("Unable to remove stale file %s: %s", stale_path, exc)

        try:
            if should_compress:
                with gzip.open(file_path, "wb") as fh:
                    fh.write(encoded)
                logger.info(
                    "Saved compressed page %s (%.2f MB -> %.2f MB)",
                    file_path,
                    len(encoded) / (1024 * 1024),
                    file_path.stat().st_size / (1024 * 1024),
                )
            else:
                file_path.write_text(markdown_content, encoding="utf-8")
                logger.info("Saved page: %s", file_path)
            return str(file_path)
        except OSError as exc:
            logger.error("Error saving page %s: %s", page_data.get("title", ""), exc)
            raise

    def read_raw_page(self, file_path: str | Path) -> str:
        """Read raw markdown text (including frontmatter) from a plain or gzipped file."""
        path = self.resolve_page_path(file_path)
        if path.suffix == ".gz":
            with gzip.open(path, "rt", encoding="utf-8") as fh:
                return fh.read()
        return path.read_text(encoding="utf-8")

    def load_page(self, file_path: str | Path) -> dict[str, Any] | None:
        """Load a page's parsed frontmatter and markdown body, or None on error."""
        try:
            raw = self.read_raw_page(file_path)
            frontmatter, body = parse_frontmatter(raw)
            return {
                "content": body,
                "metadata": frontmatter,
                "file_path": str(file_path),
            }
        except OSError as exc:
            logger.error("Error loading page %s: %s", file_path, exc)
            return None

    def _invalidate_cache(self) -> None:
        self._index_cache_key = None
        self._index_cache = None
        self._by_slug = {}
        self._by_title = {}

    def _ensure_index_loaded(self) -> dict[str, Any]:
        if not self.index_file.exists():
            self._invalidate_cache()
            return {"last_updated": None, "total_pages": 0, "pages": []}

        try:
            stat = self.index_file.stat()
            cache_key = (stat.st_mtime_ns, stat.st_size)
            if self._index_cache is not None and self._index_cache_key == cache_key:
                return self._index_cache

            with self.index_file.open(encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception as exc:
            logger.error("Error loading index: %s", exc)
            return {"last_updated": None, "total_pages": 0, "pages": []}

        pages = data.get("pages", [])
        by_slug: dict[str, dict[str, Any]] = {}
        by_title: dict[str, dict[str, Any]] = {}
        for page in pages:
            slug = page.get("slug")
            if slug and slug not in by_slug:
                by_slug[slug] = page
            title = page.get("title")
            if title:
                by_title.setdefault(title.lower(), page)
                normalized = strip_language_suffix(title).lower()
                by_title.setdefault(normalized, page)

        self._index_cache_key = cache_key
        self._index_cache = data
        self._by_slug = by_slug
        self._by_title = by_title
        return data

    def update_index(self, pages: list[dict[str, Any]]) -> None:
        """Write page metadata to index.json."""
        index_data = {
            "last_updated": datetime.now(UTC).isoformat(),
            "total_pages": len(pages),
            "pages": pages,
        }
        try:
            with self.index_file.open("w", encoding="utf-8") as fh:
                json.dump(index_data, fh, indent=2, ensure_ascii=False)
            self._invalidate_cache()
            logger.info("Updated index with %d pages", len(pages))
        except OSError as exc:
            logger.error("Error updating index: %s", exc)
            raise

    def load_index(self) -> dict[str, Any]:
        """Load the index file metadata."""
        return self._ensure_index_loaded()

    def get_all_pages(self) -> list[dict[str, Any]]:
        """Return all pages from the index."""
        return list(self._ensure_index_loaded().get("pages", []))

    def search_pages(
        self,
        query: str,
        category: str | None = None,
        search_content: bool = True,
    ) -> list[dict[str, Any]]:
        """Substring search over titles and (optionally) on-disk page content."""
        query_lower = query.lower()
        category_lower = category.lower() if category else None
        results: list[dict[str, Any]] = []

        for page in self.get_all_pages():
            if category_lower and page.get("category", "").lower() != category_lower:
                continue

            if query_lower in page.get("title", "").lower():
                results.append(page)
                continue

            if not search_content:
                continue

            if "content" in page:
                if query_lower in page["content"].lower():
                    results.append(page)
                continue

            file_path = page.get("file_path")
            if not file_path:
                continue

            page_data = self.load_page(file_path)
            if page_data and query_lower in page_data.get("content", "").lower():
                results.append(page)

        return results

    def get_categories(self) -> list[str]:
        """Return sorted unique category names."""
        return sorted({page.get("category", "General") for page in self.get_all_pages()})

    def get_recent_pages(self, limit: int = 10) -> list[dict[str, Any]]:
        """Return the most recently modified pages."""
        if limit <= 0:
            return []
        pages = sorted(
            self.get_all_pages(),
            key=lambda p: p.get("last_modified", ""),
            reverse=True,
        )
        return pages[:limit]

    def get_page_by_slug(self, slug: str) -> dict[str, Any] | None:
        """Look up a page by its slug in O(1)."""
        self._ensure_index_loaded()
        return self._by_slug.get(slug)

    def get_page_by_title(self, title: str) -> dict[str, Any] | None:
        """Look up a page by exact title (case-insensitive) in O(1)."""
        self._ensure_index_loaded()
        return self._by_title.get(title.lower())

    def cleanup_old_files(self, keep_recent: int = 100) -> None:
        """Remove markdown files no longer referenced in index.json."""
        try:
            markdown_files = [
                *self.pages_dir.rglob("*.md"),
                *self.pages_dir.rglob("*.md.gz"),
            ]
            current_files = {
                self.resolve_page_path(page["file_path"])
                for page in self.get_all_pages()
                if page.get("file_path")
            }

            orphans = [p for p in markdown_files if p.resolve() not in current_files]
            orphans.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            for file_path in orphans[keep_recent:]:
                try:
                    file_path.unlink()
                    logger.info("Removed old file: %s", file_path)
                except OSError as exc:
                    logger.warning("Error removing file %s: %s", file_path, exc)
        except Exception as exc:
            logger.error("Error during cleanup: %s", exc)

    def build_llms_txt(self) -> str:
        """Build llms.txt listing all page titles, categories, and URLs."""
        pages_sorted = sorted(self.get_all_pages(), key=lambda p: p.get("title", ""))
        llms_txt_path = self.docs_dir / "llms.txt"

        lines = [
            "# Alliance Documentation - Page Directory",
            f"# Generated: {datetime.now(UTC).isoformat()}",
            f"# Total pages: {len(pages_sorted)}",
            "",
            *(
                f"- {p.get('title', 'Unknown')} ({p.get('category', 'General')}): {p.get('url', '')}"
                for p in pages_sorted
            ),
        ]
        llms_txt_path.write_text("\n".join(lines), encoding="utf-8")
        logger.info("Created llms.txt with %d pages at %s", len(pages_sorted), llms_txt_path)
        return str(llms_txt_path)

    def build_llms_full_txt(
        self, compress: bool = True, compress_threshold_mb: float = 50.0
    ) -> str:
        """Build llms_full.txt (or .gz when above threshold) containing all page content."""
        pages_sorted = sorted(self.get_all_pages(), key=lambda p: p.get("title", ""))
        base_path = self.docs_dir / "llms_full.txt"
        gz_path = self.docs_dir / "llms_full.txt.gz"
        threshold_bytes = max(int(compress_threshold_mb * 1024 * 1024), 0)

        with base_path.open("w", encoding="utf-8") as fh:
            fh.write("# Alliance Documentation - Full Content\n")
            fh.write(f"# Generated: {datetime.now(UTC).isoformat()}\n")
            fh.write(f"# Total pages: {len(pages_sorted)}\n")
            fh.write("=" * 80 + "\n\n")

            for page in pages_sorted:
                title = page.get("title", "Unknown")
                fh.write("\n" + "=" * 80 + "\n")
                fh.write(f"PAGE: {title}\n")
                fh.write(f"URL: {page.get('url', '')}\n")
                fh.write(f"Category: {page.get('category', 'General')}\n")
                fh.write("=" * 80 + "\n\n")

                file_path = page.get("file_path", "")
                if not file_path:
                    fh.write(f"[No file path for {title}]\n\n")
                    continue

                page_data = self.load_page(file_path)
                if page_data and "content" in page_data:
                    fh.write(page_data["content"])
                    fh.write("\n\n")
                else:
                    fh.write(f"[Content not available for {title}]\n\n")

        total_bytes = base_path.stat().st_size
        if compress and total_bytes >= threshold_bytes:
            with base_path.open("rb") as src, gzip.open(gz_path, "wb") as dst:
                shutil.copyfileobj(src, dst)
            base_path.unlink(missing_ok=True)
            logger.info(
                "Created compressed %s (%.2f MB -> %.2f MB)",
                gz_path,
                total_bytes / (1024 * 1024),
                gz_path.stat().st_size / (1024 * 1024),
            )
            return str(gz_path)

        gz_path.unlink(missing_ok=True)
        logger.info("Created %s (%.2f MB)", base_path, total_bytes / (1024 * 1024))
        return str(base_path)

    # Kept for direct callers/tests using the private method names.
    _parse_frontmatter = staticmethod(parse_frontmatter)
    _extract_category = staticmethod(extract_category)
    _title_to_filename = staticmethod(title_to_filename)
    _strip_language_suffix = staticmethod(strip_language_suffix)
