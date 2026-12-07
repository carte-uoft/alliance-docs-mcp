"""Tests for documentation storage functionality."""

import gzip
import importlib.util
from pathlib import Path

from alliance_docs_mcp.storage import DocumentationStorage


class TestDocumentationStorage:
    def test_init(self, tmp_path):
        storage = DocumentationStorage(tmp_path)
        assert storage.docs_dir == tmp_path
        assert storage.pages_dir == tmp_path / "pages"
        assert storage.index_file == tmp_path / "index.json"

    def test_save_and_load_page(self, tmp_path):
        storage = DocumentationStorage(tmp_path)
        page_data = {
            "title": "Test Page",
            "url": "https://example.com/Test_Page",
            "pageid": 123,
            "lastmodified": "2025-01-01T00:00:00Z",
        }
        markdown_content = """---
title: "Test Page"
url: "https://example.com/Test_Page"
category: "General"
last_modified: "2025-01-01T00:00:00Z"
---

# Test Page

This is test content.
"""
        file_path = storage.save_page(page_data, markdown_content)
        assert Path(file_path).exists()

        loaded_page = storage.load_page(file_path)
        assert loaded_page is not None
        assert "Test Page" in loaded_page["content"]
        assert loaded_page["metadata"]["title"] == "Test Page"

    def test_load_page_resolves_docs_prefixed_relative_path(self, tmp_path):
        storage = DocumentationStorage(tmp_path)
        page_dir = tmp_path / "pages" / "General"
        page_dir.mkdir(parents=True, exist_ok=True)
        (page_dir / "Slurm.md").write_text("---\ntitle: Slurm\n---\n\nBody text", encoding="utf-8")

        loaded = storage.load_page("docs/pages/General/Slurm.md")
        assert loaded is not None
        assert loaded["metadata"]["title"] == "Slurm"
        assert "Body text" in loaded["content"]

    def test_update_load_and_cache_invalidation(self, tmp_path):
        storage = DocumentationStorage(tmp_path)
        pages = [
            {
                "page_id": 1,
                "title": "Page 1",
                "url": "https://example.com/Page_1",
                "category": "General",
                "last_modified": "2025-01-01T00:00:00Z",
                "file_path": "/path/to/page1.md",
                "slug": "page_1",
            },
            {
                "page_id": 2,
                "title": "Page 2",
                "url": "https://example.com/Page_2",
                "category": "Technical",
                "last_modified": "2025-01-02T00:00:00Z",
                "file_path": "/path/to/page2.md",
                "slug": "page_2",
            },
        ]
        storage.update_index(pages)

        index = storage.load_index()
        assert index["total_pages"] == 2
        assert storage.get_page_by_slug("page_2")["title"] == "Page 2"
        assert storage.get_page_by_title("page 1")["slug"] == "page_1"

        # Update index and ensure cache refreshes
        storage.update_index([pages[0]])
        assert storage.get_page_by_slug("page_2") is None
        assert len(storage.get_all_pages()) == 1

    def test_search_pages_respects_search_content_flag(self, tmp_path):
        storage = DocumentationStorage(tmp_path)
        fp = storage.save_page({"title": "Overview"}, "# Overview\nSecret keyword: xyzzy")
        storage.update_index(
            [
                {
                    "page_id": 1,
                    "title": "Overview",
                    "url": "https://example.com/Overview",
                    "category": "General",
                    "last_modified": "2025-01-01T00:00:00Z",
                    "file_path": fp,
                    "slug": "Overview",
                }
            ]
        )

        assert len(storage.search_pages("xyzzy", search_content=True)) == 1
        assert len(storage.search_pages("xyzzy", search_content=False)) == 0
        assert len(storage.search_pages("overview", search_content=False)) == 1

    def test_get_categories(self, tmp_path):
        storage = DocumentationStorage(tmp_path)
        storage.update_index(
            [
                {"title": "Page 1", "category": "General"},
                {"title": "Page 2", "category": "Technical"},
                {"title": "Page 3", "category": "General"},
                {"title": "Page 4", "category": "User Guide"},
            ]
        )
        assert storage.get_categories() == ["General", "Technical", "User Guide"]

    def test_title_to_filename(self, tmp_path):
        storage = DocumentationStorage(tmp_path)
        assert storage._title_to_filename("Simple Title") == "Simple_Title"
        assert storage._title_to_filename("Title/With/Slashes") == "Title_With_Slashes"
        assert storage._title_to_filename("Title:With:Colons") == "Title_With_Colons"
        assert storage._title_to_filename("Title*With*Stars") == "Title_With_Stars"
        assert storage._title_to_filename("ABINIT/en") == "ABINIT"

    def test_cleanup_old_files_keeps_indexed_relative_paths(self, tmp_path):
        storage = DocumentationStorage(tmp_path)
        active = storage.pages_dir / "General" / "Active.md"
        orphan = storage.pages_dir / "General" / "Orphan.md"
        active.parent.mkdir(parents=True, exist_ok=True)
        active.write_text("keep", encoding="utf-8")
        orphan.write_text("delete", encoding="utf-8")

        storage.update_index(
            [
                {
                    "page_id": 1,
                    "title": "Active",
                    "file_path": "docs/pages/General/Active.md",
                    "slug": "Active",
                }
            ]
        )
        storage.cleanup_old_files(keep_recent=0)
        assert active.exists()
        assert not orphan.exists()

    def test_build_llms_txt(self, tmp_path):
        storage = DocumentationStorage(tmp_path)
        storage.update_index(
            [
                {
                    "page_id": 1,
                    "title": "Getting Started",
                    "url": "https://example.com/Getting_Started",
                    "category": "General",
                    "last_modified": "2025-01-01T00:00:00Z",
                    "file_path": str(tmp_path / "pages/General/getting_started.md"),
                    "slug": "getting_started",
                },
                {
                    "page_id": 2,
                    "title": "Advanced Topics",
                    "url": "https://example.com/Advanced_Topics",
                    "category": "Technical",
                    "last_modified": "2025-01-02T00:00:00Z",
                    "file_path": str(tmp_path / "pages/Technical/advanced.md"),
                    "slug": "advanced_topics",
                },
            ]
        )
        llms_txt_path = storage.build_llms_txt()
        assert Path(llms_txt_path).exists()
        content = Path(llms_txt_path).read_text(encoding="utf-8")
        assert "Total pages: 2" in content
        assert content.index("Advanced Topics") < content.index("Getting Started")

    def test_build_llms_full_txt_uncompressed_and_compressed(self, tmp_path):
        storage = DocumentationStorage(tmp_path)
        fp = storage.save_page({"title": "Test Page"}, "---\ntitle: Test Page\n---\n\nBody.")
        storage.update_index(
            [
                {
                    "page_id": 1,
                    "title": "Test Page",
                    "url": "https://example.com/Test",
                    "category": "General",
                    "last_modified": "2025-01-01T00:00:00Z",
                    "file_path": fp,
                    "slug": "test_page",
                }
            ]
        )

        gz_path = storage.build_llms_full_txt(compress=True, compress_threshold_mb=0)
        assert gz_path.endswith(".txt.gz")
        with gzip.open(gz_path, "rt", encoding="utf-8") as fh:
            assert "PAGE: Test Page" in fh.read()

        # Rebuilding uncompressed below threshold removes stale .gz
        plain_path = storage.build_llms_full_txt(compress=True, compress_threshold_mb=50.0)
        assert plain_path.endswith("llms_full.txt")
        assert Path(plain_path).exists()
        assert not Path(gz_path).exists()


def test_sync_merge_pages_deduplicates_slugs_preferring_en():
    script_path = Path(__file__).parent.parent / "scripts" / "sync_docs.py"
    spec = importlib.util.spec_from_file_location("sync_docs", script_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    existing = [
        {"page_id": 1, "slug": "Abaqus", "title": "Abaqus", "url": "https://wiki/Abaqus"},
        {"page_id": 2, "slug": "Abaqus", "title": "Abaqus", "url": "https://wiki/Abaqus/en"},
    ]
    updated = [
        {"page_id": 1, "slug": "Abaqus", "title": "Abaqus", "url": "https://wiki/Abaqus"},
        {"page_id": 3, "slug": "Slurm", "title": "Slurm", "url": "https://wiki/Slurm/en"},
    ]
    merged = mod._merge_pages_by_slug(existing, updated)
    by_slug = {p["slug"]: p for p in merged}
    assert len(merged) == 2
    assert by_slug["Abaqus"]["url"] == "https://wiki/Abaqus/en"
    assert by_slug["Slurm"]["page_id"] == 3
