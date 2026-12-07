import pytest

import alliance_docs_mcp.server as server
from alliance_docs_mcp.search_index import SearchIndex


class DummyStorage:
    def __init__(self):
        self.last_search_content = None
        self.pages = [
            {
                "title": "Test Page",
                "url": "https://example.com/test",
                "category": "General",
                "slug": "test_page",
                "last_modified": "2025-01-01T00:00:00Z",
            }
        ]

    def search_pages(self, query, category=None, search_content=True):
        self.last_search_content = search_content
        query_lower = query.lower()
        return [page for page in self.pages if query_lower in page["title"].lower()]

    def get_all_pages(self):
        return self.pages

    def get_page_by_slug(self, slug: str):
        return next((p for p in self.pages if p.get("slug") == slug), None)


@pytest.mark.asyncio
async def test_search_docs_uses_index(monkeypatch, tmp_path):
    search_index = SearchIndex(tmp_path / "search_index")
    try:
        search_index.index_page(
            slug="gpu_guide",
            title="GPU Usage Guide",
            content="Use --gpus-per-node flags for GPU jobs.",
            category="Technical",
            url="https://example.com/gpu",
            last_modified="2025-01-01T00:00:00Z",
        )

        monkeypatch.setattr(server, "storage", DummyStorage())
        monkeypatch.setattr(server, "search_index", search_index)

        results = await server.search_docs("GPU", limit=5, search_content=True)
        assert results
        assert results[0].slug == "gpu_guide"
        assert results[0].score is not None
        assert results[0].snippet is not None
        assert results[0].last_modified is not None and "T" in results[0].last_modified
    finally:
        search_index.close()


@pytest.mark.asyncio
async def test_search_docs_falls_back_without_index(monkeypatch):
    dummy_storage = DummyStorage()
    monkeypatch.setattr(server, "storage", dummy_storage)
    monkeypatch.setattr(server, "search_index", None)

    results = await server.search_docs("Test", limit=5, search_content=False)
    assert results
    assert results[0].title == "Test Page"
    assert results[0].score is None
    assert dummy_storage.last_search_content is False


@pytest.mark.asyncio
async def test_find_related_pages_uses_more_like_this(monkeypatch, tmp_path):
    # Companion shares no title tokens and a different category, so only content
    # similarity (more_like_this) can surface it.
    storage = DummyStorage()
    storage.pages.append(
        {
            "title": "Provisioning Compute Nodes",
            "url": "https://example.com/companion",
            "category": "Technical",
            "slug": "companion",
            "last_modified": "2025-01-02T00:00:00Z",
        }
    )

    search_index = SearchIndex(tmp_path / "search_index")
    try:
        search_index.index_page(
            slug="test_page",
            title="Test Page",
            content="Slurm scheduling on the cluster with sbatch and partitions.",
            category="General",
            url="https://example.com/test",
            last_modified="2025-01-01T00:00:00Z",
        )
        search_index.index_page(
            slug="companion",
            title="Provisioning Compute Nodes",
            content="Slurm scheduling uses sbatch and partitions on the cluster.",
            category="Technical",
            url="https://example.com/companion",
            last_modified="2025-01-02T00:00:00Z",
        )

        monkeypatch.setattr(server, "storage", storage)
        monkeypatch.setattr(server, "search_index", search_index)

        results = await server.find_related_pages("test_page", limit=3)
        slugs = [r.slug for r in results]
        assert "test_page" not in slugs
        assert "companion" in slugs
    finally:
        search_index.close()


@pytest.mark.asyncio
async def test_find_related_pages_falls_back_to_heuristic(monkeypatch):
    dummy_storage = DummyStorage()
    dummy_storage.pages.append(
        {
            "title": "Test Page Guide",
            "url": "https://example.com/test2",
            "category": "General",
            "slug": "test_page_2",
            "last_modified": "2025-01-02T00:00:00Z",
        }
    )

    monkeypatch.setattr(server, "storage", dummy_storage)
    monkeypatch.setattr(server, "search_index", None)

    results = await server.find_related_pages("test_page", limit=3)
    assert results
    assert results[0].slug == "test_page_2"
    assert results[0].last_modified == "2025-01-02T00:00:00Z"
