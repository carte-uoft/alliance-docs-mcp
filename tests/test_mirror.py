"""Tests for MediaWiki mirroring functionality."""

from datetime import UTC, datetime
from unittest.mock import Mock, patch

import pytest
import requests

from alliance_docs_mcp.mirror import (
    MediaWikiClient,
    fetch_page_contents,
    filter_to_target_language,
)


class TestMediaWikiClient:
    def test_init(self):
        with MediaWikiClient("https://example.com/api.php", "TestAgent/1.0") as client:
            assert client.api_url == "https://example.com/api.php"
            assert client.session.headers["User-Agent"] == "TestAgent/1.0"

    @patch("requests.Session.get")
    def test_make_request_success(self, mock_get):
        mock_response = Mock()
        mock_response.json.return_value = {"query": {"pages": []}}
        mock_response.raise_for_status.return_value = None
        mock_get.return_value = mock_response

        with MediaWikiClient("https://example.com/api.php") as client:
            result = client._make_request({"action": "query"})
            assert result == {"query": {"pages": []}}

    @patch("requests.Session.get")
    def test_make_request_failure(self, mock_get):
        mock_get.side_effect = requests.ConnectionError("Network error")

        with MediaWikiClient("https://example.com/api.php") as client:
            with pytest.raises(requests.RequestException):
                client._make_request({"action": "query"})

    @patch("requests.Session.get")
    def test_get_all_pages(self, mock_get):
        mock_response = Mock()
        mock_response.json.return_value = {
            "query": {
                "allpages": [
                    {"pageid": 1, "title": "Test Page 1"},
                    {"pageid": 2, "title": "Test Page 2"},
                ]
            }
        }
        mock_response.raise_for_status.return_value = None
        mock_get.return_value = mock_response

        with MediaWikiClient("https://example.com/api.php") as client:
            pages, next_token = client.get_all_pages()
            assert len(pages) == 2
            assert pages[0]["title"] == "Test Page 1"
            assert next_token is None

    @patch("requests.Session.get")
    def test_get_page_content(self, mock_get):
        mock_response = Mock()
        mock_response.json.return_value = {
            "query": {
                "pages": {
                    "123": {
                        "title": "Test Page",
                        "fullurl": "https://example.com/Test_Page",
                        "revisions": [
                            {
                                "*": "Test content",
                                "timestamp": "2025-01-01T00:00:00Z",
                            }
                        ],
                    }
                }
            }
        }
        mock_response.raise_for_status.return_value = None
        mock_get.return_value = mock_response

        with MediaWikiClient("https://example.com/api.php") as client:
            content = client.get_page_content(123)
            assert content is not None
            assert content["title"] == "Test Page"
            assert content["content"] == "Test content"

    @patch("requests.Session.get")
    def test_get_pages_content_batches_pageids_without_rvlimit(self, mock_get):
        mock_response = Mock()
        mock_response.json.return_value = {
            "query": {
                "pages": {
                    "1": {
                        "title": "Page 1",
                        "fullurl": "https://example.com/1",
                        "revisions": [{"*": "Body 1", "timestamp": "2025-01-01T00:00:00Z"}],
                    },
                    "2": {
                        "title": "Page 2",
                        "fullurl": "https://example.com/2",
                        "revisions": [{"*": "Body 2", "timestamp": "2025-01-02T00:00:00Z"}],
                    },
                }
            }
        }
        mock_response.raise_for_status.return_value = None
        mock_get.return_value = mock_response

        with MediaWikiClient("https://example.com/api.php") as client:
            records = client.get_pages_content([1, 2])
            assert len(records) == 2
            sent_params = mock_get.call_args.kwargs["params"]
            assert sent_params["pageids"] == "1|2"
            assert "rvlimit" not in sent_params

    @patch("requests.Session.get")
    def test_get_recent_changes_uses_rcend_and_deduplicates(self, mock_get):
        first = Mock()
        first.raise_for_status.return_value = None
        first.json.return_value = {
            "query": {
                "recentchanges": [
                    {"pageid": 10, "title": "Page A", "timestamp": "2026-12-05T10:00:00Z"},
                    {"pageid": 10, "title": "Page A", "timestamp": "2026-12-04T10:00:00Z"},
                ]
            },
            "continue": {"rccontinue": "tok1"},
        }
        second = Mock()
        second.raise_for_status.return_value = None
        second.json.return_value = {
            "query": {
                "recentchanges": [
                    {"pageid": 20, "title": "Page B", "timestamp": "2026-12-03T10:00:00Z"},
                ]
            }
        }
        mock_get.side_effect = [first, second]

        since = datetime(2026, 12, 1, tzinfo=UTC)
        with MediaWikiClient("https://example.com/api.php") as client:
            changes = client.get_recent_changes(since=since, limit=50)

        assert [c["pageid"] for c in changes] == [10, 20]
        first_params = mock_get.call_args_list[0].kwargs["params"]
        assert first_params["rcend"] == since.isoformat()
        assert "rcstart" not in first_params

    def test_fetch_page_contents_batches_and_filters_language(self, monkeypatch):
        client = Mock()
        client.get_pages_content.return_value = [
            {"pageid": 1, "title": "English", "content": "This is an English technical page."},
            {
                "pageid": 2,
                "title": "Français",
                "content": "Ceci est une documentation technique rédigée entièrement en français avec des accents éàèùôç.",
            },
        ]
        monkeypatch.setattr("alliance_docs_mcp.mirror.time.sleep", lambda _: None)

        seen_batches = []
        pages = fetch_page_contents(client, [1, 2, 1], batch_size=10, on_batch=seen_batches.append)
        assert seen_batches == [2]
        assert [p["pageid"] for p in pages] == [1]

    def test_filter_to_target_language(self):
        pages = [
            {"pageid": 1, "title": "ABINIT"},
            {"pageid": 2, "title": "ABINIT/en"},
            {"pageid": 3, "title": "ABINIT/fr"},
            {"pageid": 4, "title": "Standalone Page"},
            {"pageid": 5, "title": "Guide/Section"},
            {"pageid": 6, "title": "Guide/Section/en"},
            {"pageid": 7, "title": "Guide/Section/fr"},
        ]

        filtered = filter_to_target_language(pages)
        assert [page["pageid"] for page in filtered] == [2, 4, 6]
