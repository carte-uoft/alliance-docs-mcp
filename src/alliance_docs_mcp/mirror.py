"""MediaWiki API client for fetching documentation pages."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

import requests
from langdetect import DetectorFactory, LangDetectException, detect_langs
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)

TARGET_LANGUAGE = "en"
TRANSLATION_SUFFIXES = {TARGET_LANGUAGE, "fr"}
SKIP_TITLE_SUBSTRINGS = ("wheels",)
MEDIAWIKI_BATCH_LIMIT = 50

DetectorFactory.seed = 0


def _get_translation_suffix(title: str) -> str | None:
    """Return translation suffix if title is a known translation subpage."""
    if not title or "/" not in title:
        return None
    suffix = title.rsplit("/", 1)[1].strip().lower()
    return suffix if suffix in TRANSLATION_SUFFIXES else None


def _should_skip_title(title: str) -> bool:
    """Return True if the page title should be skipped during syncing."""
    if not title:
        return False
    normalized = title.strip().lower()
    return any(substring in normalized for substring in SKIP_TITLE_SUBSTRINGS)


def filter_to_target_language(
    pages: list[dict[str, Any]],
    target_language: str = TARGET_LANGUAGE,
) -> list[dict[str, Any]]:
    """Keep target-language subpages and base pages that lack a target-language subpage."""
    english_titles = {
        page.get("title", "").strip().lower()
        for page in pages
        if not _should_skip_title(page.get("title", ""))
        and _get_translation_suffix(page.get("title", "")) == target_language
    }

    filtered: list[dict[str, Any]] = []
    for page in pages:
        title = page.get("title", "").strip()
        if _should_skip_title(title):
            continue

        suffix = _get_translation_suffix(title)
        if suffix and suffix != target_language:
            continue
        if not suffix and f"{title}/{target_language}".lower() in english_titles:
            continue

        filtered.append(page)

    return filtered


def _is_probably_english(text: str, min_probability: float = 0.7) -> bool:
    """Heuristic English detector using an ASCII fast-path and langdetect."""
    if not text:
        return True

    sample = text[:5000]
    if sum(1 for ch in sample if ord(ch) < 128) / len(sample) > 0.95:
        return True

    try:
        predictions = detect_langs(sample)
    except LangDetectException:
        return False

    return any(pred.lang == "en" and pred.prob >= min_probability for pred in predictions)


def _extract_page_record(page_id: str | int, page_data: dict[str, Any]) -> dict[str, Any] | None:
    """Normalize a single MediaWiki query page object into our page dict."""
    if str(page_id) == "-1":
        return None
    revisions = page_data.get("revisions")
    if not revisions:
        return None
    revision = revisions[0]
    timestamp = revision.get("timestamp", "")
    return {
        "pageid": int(page_id),
        "title": page_data.get("title", ""),
        "url": page_data.get("fullurl", ""),
        "displaytitle": page_data.get("displaytitle", ""),
        "content": revision.get("*", ""),
        "timestamp": timestamp,
        "lastmodified": timestamp,
    }


class MediaWikiClient:
    """HTTP client for the MediaWiki action API."""

    def __init__(self, api_url: str, user_agent: str = "AllianceDocsMCP/1.0") -> None:
        self.api_url = api_url
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": user_agent})

        retry_strategy = Retry(
            total=3,
            backoff_factor=1,
            status_forcelist=[429, 500, 502, 503, 504],
        )
        adapter = HTTPAdapter(max_retries=retry_strategy)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)

    def __enter__(self) -> MediaWikiClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _make_request(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self.session.get(self.api_url, params=params, timeout=30)
            response.raise_for_status()
            return response.json()
        except requests.RequestException as exc:
            logger.error("API request failed: %s", exc)
            raise

    def get_all_pages(
        self,
        limit: int = 500,
        continue_token: str | None = None,
        redirect_filter: str = "nonredirects",
    ) -> tuple[list[dict[str, Any]], str | None]:
        """Fetch one page of titles from the main namespace."""
        params: dict[str, Any] = {
            "action": "query",
            "format": "json",
            "list": "allpages",
            "aplimit": limit,
            "apnamespace": 0,
        }
        if redirect_filter:
            params["apfilterredir"] = redirect_filter
        if continue_token:
            params["apcontinue"] = continue_token

        response = self._make_request(params)
        pages = response.get("query", {}).get("allpages", [])
        next_token = response.get("continue", {}).get("apcontinue")
        return pages, next_token

    def get_page_content(self, page_id: int) -> dict[str, Any] | None:
        """Fetch the latest revision and metadata for a single page ID."""
        params = {
            "action": "query",
            "format": "json",
            "prop": "revisions|info",
            "pageids": page_id,
            "rvprop": "content|timestamp",
            "rvlimit": 1,
            "inprop": "url|displaytitle",
        }
        response = self._make_request(params)
        page_data = response.get("query", {}).get("pages", {}).get(str(page_id))
        if not page_data:
            return None
        return _extract_page_record(page_id, page_data)

    def get_pages_content(self, page_ids: list[int]) -> list[dict[str, Any]]:
        """Fetch latest revisions and metadata for up to 50 page IDs in one API call."""
        if not page_ids:
            return []
        params = {
            "action": "query",
            "format": "json",
            "prop": "revisions|info",
            "pageids": "|".join(str(pid) for pid in page_ids),
            "rvprop": "content|timestamp",
            "inprop": "url|displaytitle",
        }
        response = self._make_request(params)
        pages = response.get("query", {}).get("pages", {})
        records: list[dict[str, Any]] = []
        for page_id, page_data in pages.items():
            record = _extract_page_record(page_id, page_data)
            if record is not None:
                records.append(record)
        return records

    def get_page_by_title(self, title: str) -> dict[str, Any] | None:
        """Fetch the latest revision and metadata for a page title."""
        params = {
            "action": "query",
            "format": "json",
            "prop": "revisions|info",
            "titles": title,
            "rvprop": "content|timestamp",
            "rvlimit": 1,
            "inprop": "url|displaytitle",
        }
        response = self._make_request(params)
        for page_id, page_data in response.get("query", {}).get("pages", {}).items():
            record = _extract_page_record(page_id, page_data)
            if record is not None:
                return record
        return None

    def get_recent_changes(
        self,
        since: datetime | None = None,
        limit: int = 500,
        redirect_filter: str = "!redirect",
    ) -> list[dict[str, Any]]:
        """Fetch unique recently changed main-namespace pages since a timestamp.

        Uses `rcend` with default `rcdir="older"` (newest -> oldest) so changes
        are strictly bounded to those at or after `since`, paginating until
        exhausted or `limit` unique pages are collected.
        """
        seen_ids: set[int] = set()
        changes: list[dict[str, Any]] = []
        continue_token: str | None = None

        while len(changes) < limit:
            params: dict[str, Any] = {
                "action": "query",
                "format": "json",
                "list": "recentchanges",
                "rcnamespace": 0,
                "rclimit": min(500, limit - len(changes)),
                "rcprop": "title|timestamp|ids",
            }
            if since:
                params["rcend"] = since.isoformat()
            if redirect_filter:
                params["rcshow"] = redirect_filter
            if continue_token:
                params["rccontinue"] = continue_token

            response = self._make_request(params)
            batch = response.get("query", {}).get("recentchanges", [])
            for item in batch:
                page_id = item.get("pageid")
                if page_id and page_id not in seen_ids:
                    seen_ids.add(page_id)
                    changes.append(item)

            continue_token = response.get("continue", {}).get("rccontinue")
            if not continue_token or not batch:
                break

        return changes

    def close(self) -> None:
        """Close the underlying HTTP session."""
        self.session.close()


def fetch_all_pages(client: MediaWikiClient) -> list[dict[str, Any]]:
    """Fetch and language-filter all main-namespace pages from MediaWiki."""
    all_pages: list[dict[str, Any]] = []
    continue_token: str | None = None

    logger.info("Fetching page list from MediaWiki")
    while True:
        try:
            pages, next_token = client.get_all_pages(
                limit=500,
                continue_token=continue_token,
                redirect_filter="nonredirects",
            )
            all_pages.extend(pages)
            logger.info("Fetched %d pages (total: %d)", len(pages), len(all_pages))

            if not next_token:
                break
            continue_token = next_token
            time.sleep(0.2)
        except Exception as exc:
            logger.error("Error fetching pages: %s", exc)
            break

    filtered = filter_to_target_language(all_pages)
    logger.info(
        "Kept %d pages after filtering (dropped %d)",
        len(filtered),
        len(all_pages) - len(filtered),
    )
    return filtered


def fetch_page_contents(
    client: MediaWikiClient,
    page_ids: list[int],
    batch_size: int = MEDIAWIKI_BATCH_LIMIT,
    on_batch: Callable[[int], None] | None = None,
) -> list[dict[str, Any]]:
    """Fetch content for page IDs in API batches, skipping non-English pages."""
    unique_ids = list(dict.fromkeys(page_ids))
    effective_batch = max(1, min(batch_size, MEDIAWIKI_BATCH_LIMIT))
    pages_with_content: list[dict[str, Any]] = []

    for start in range(0, len(unique_ids), effective_batch):
        batch = unique_ids[start : start + effective_batch]
        try:
            records = client.get_pages_content(batch)
            for record in records:
                if _is_probably_english(record.get("content", "")):
                    pages_with_content.append(record)
                else:
                    logger.info("Skipping non-English page: %s", record.get("title"))
        except Exception as exc:
            logger.error("Error fetching batch starting at %d: %s", start, exc)

        if on_batch is not None:
            on_batch(len(batch))

        if start + effective_batch < len(unique_ids):
            time.sleep(0.25)

    return pages_with_content
