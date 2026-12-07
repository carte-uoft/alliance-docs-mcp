import pytest

from alliance_docs_mcp.search_index import SearchIndex, SearchIndexUnavailable
from alliance_docs_mcp.storage import DocumentationStorage


def test_search_index_creates_and_searches(tmp_path):
    search_index = SearchIndex(tmp_path / "search_index")
    try:
        search_index.index_page(
            slug="gpu_usage",
            title="GPU Usage Guide",
            content="Request GPUs with --gpus-per-node flags.",
            category="Technical",
            url="https://example.com/gpu",
            last_modified="2025-01-01T00:00:00Z",
        )
        search_index.index_page(
            slug="cpu_usage",
            title="CPU Usage Guide",
            content="CPU guide",
            category="Technical",
            url="https://example.com/cpu",
            last_modified="2025-01-02T00:00:00Z",
        )

        results = search_index.search("GPU", limit=5)
        assert results
        assert results[0]["slug"] == "gpu_usage"
        assert "gpus" in results[0]["highlights"].lower()
        assert results[0]["score"] >= 0
    finally:
        search_index.close()


def test_search_index_batch_deduplicates_and_supports_fuzzy(tmp_path):
    search_index = SearchIndex(tmp_path / "search_index")
    try:
        count = search_index.index_pages(
            [
                {
                    "slug": "slurm",
                    "title": "Old Slurm",
                    "content": "Outdated body",
                    "category": "General",
                    "url": "https://example.com/slurm",
                    "last_modified": "2024-01-01T00:00:00Z",
                },
                {
                    "slug": "slurm",
                    "title": "Running Slurm Jobs",
                    "content": "Submit jobs using sbatch on the cluster.",
                    "category": "Getting Started",
                    "url": "https://example.com/slurm/en",
                    "last_modified": "2025-01-01T00:00:00Z",
                },
            ]
        )
        assert count == 1

        fuzzy_hits = search_index.search("slrm", fuzzy=True, limit=5)
        assert [h["slug"] for h in fuzzy_hits] == ["slurm"]

        cat_hits = search_index.search("sbatch", category="Getting Started")
        assert [h["slug"] for h in cat_hits] == ["slurm"]

        assert search_index.search("", limit=5) == []
        assert search_index.search("slurm", limit=0) == []
    finally:
        search_index.close()


def test_populate_from_storage_indexes_in_single_batch(tmp_path):
    storage = DocumentationStorage(tmp_path / "docs")
    md = '---\ntitle: "GPU"\n---\n\nUse sbatch --gpus-per-node.'
    fp = storage.save_page({"title": "GPU"}, md)
    storage.update_index(
        [
            {
                "page_id": 1,
                "title": "GPU",
                "url": "https://example.com/GPU",
                "category": "General",
                "last_modified": "2025-01-01T00:00:00Z",
                "file_path": fp,
                "slug": "GPU",
            }
        ]
    )

    search_index = SearchIndex(tmp_path / "idx")
    try:
        assert search_index.populate_from_storage(storage) == 1
        hits = search_index.search("sbatch")
        assert [h["slug"] for h in hits] == ["GPU"]
    finally:
        search_index.close()


def test_search_index_disabled_returns_unavailable(tmp_path):
    search_index = SearchIndex(tmp_path, enabled=False)
    with pytest.raises(SearchIndexUnavailable):
        search_index.search("anything")
