"""Tests for WikiText to Markdown conversion."""

import yaml

from alliance_docs_mcp.converter import WikiTextConverter


class TestWikiTextConverter:
    def test_init(self):
        converter = WikiTextConverter("https://example.com/wiki/")
        assert converter.base_url == "https://example.com/wiki/"

    def test_basic_wikitext_to_markdown(self):
        converter = WikiTextConverter()
        wikitext = """= Header 1 =
== Header 2 ==
=== Header 3 ===

This is '''bold''' and ''italic'' text.

[[Internal Link|Link Text]]
[https://example.org External Link Text]

* List item 1
* List item 2

# Numbered item 1
# Numbered item 2

<pre>
Code block
</pre>

<code>inline code</code>
"""
        markdown = converter._basic_wikitext_to_markdown(wikitext)

        assert "# Header 1" in markdown
        assert "## Header 2" in markdown
        assert "### Header 3" in markdown
        assert "**bold**" in markdown
        assert "*italic*" in markdown
        assert "[Link Text](Internal Link)" in markdown
        assert "[External Link Text](https://example.org)" in markdown
        assert "- List item 1" in markdown
        assert "1. Numbered item 1" in markdown
        assert "```" in markdown
        assert "`inline code`" in markdown

    def test_clean_wikitext_strips_categories_and_nested_templates(self):
        converter = WikiTextConverter()
        wikitext = """Content here

[[Category:Test Category]]

{{Outer|{{Inner|arg}}}}

More content


Multiple newlines
"""
        cleaned = converter._clean_wikitext(wikitext)

        assert "[[Category:Test Category]]" not in cleaned
        assert "{{" not in cleaned
        assert "}}" not in cleaned
        assert "\n\n\n" not in cleaned
        assert "Content here" in cleaned
        assert "More content" in cleaned

    def test_process_links_preserves_wiki_base_path(self):
        converter = WikiTextConverter("https://example.com/wiki/")
        markdown = """[Link Text](Page_Name)
[External Link](https://external.com)
[Relative Link](/subpage)
[Anchor](#section)
[Email](mailto:test@example.com)
"""
        processed = converter._process_links(markdown)

        assert "[Link Text](https://example.com/wiki/Page_Name)" in processed
        assert "[External Link](https://external.com)" in processed
        assert "[Relative Link](https://example.com/wiki/subpage)" in processed
        assert "[Anchor](#section)" in processed
        assert "[Email](mailto:test@example.com)" in processed

    def test_create_frontmatter_escapes_special_yaml_chars(self):
        converter = WikiTextConverter()
        metadata = {
            "title": 'Test "Quoted" \\ Page',
            "url": "https://example.com/Test_Page",
            "lastmodified": "2025-01-01T00:00:00Z",
            "pageid": 123,
            "displaytitle": "Line1\nLine2",
        }
        frontmatter = converter._create_frontmatter(metadata)
        assert frontmatter.startswith("---\n")
        assert frontmatter.endswith("\n---")

        parsed = yaml.safe_load(frontmatter.strip("-\n"))
        assert parsed["title"] == 'Test "Quoted" \\ Page'
        assert parsed["url"] == "https://example.com/Test_Page"
        assert parsed["page_id"] == 123
        assert parsed["display_title"] == "Line1\nLine2"

    def test_extract_category(self):
        converter = WikiTextConverter()

        assert converter._extract_category("Category:Test") == "Category"
        assert converter._extract_category("Help:Getting Started") == "Help"
        assert converter._extract_category("Getting Started Guide") == "Getting Started"
        assert converter._extract_category("User Guide Tutorial") == "User Guide"
        assert converter._extract_category("API Reference") == "Technical Reference"
        assert converter._extract_category("Troubleshooting Issues") == "Troubleshooting"
        assert converter._extract_category("Random Page") == "General"

    def test_extract_links_does_not_double_match_internal_links(self):
        converter = WikiTextConverter("https://example.com/wiki/")
        wikitext = """[[Internal Page]]
[[Internal Page|Link Text]]
[https://example.org External Text]
[https://docs.example.org Docs Link]
"""
        links = converter.extract_links(wikitext)
        assert len(links) == 4

        internal_links = [link for link in links if link["type"] == "internal"]
        external_links = [link for link in links if link["type"] == "external"]
        assert len(internal_links) == 2
        assert len(external_links) == 2
        assert any(
            link["page"] == "Internal Page" and link["text"] == "Internal Page"
            for link in internal_links
        )
        assert any(
            link["page"] == "Internal Page" and link["text"] == "Link Text"
            for link in internal_links
        )
        assert external_links[0]["url"] == "https://example.org"

    def test_strip_html_removes_tags(self):
        converter = WikiTextConverter()
        markdown = converter._strip_html("<div>Alpha <b>Beta</b><br/>Gamma</div>")
        assert "<" not in markdown
        assert "Alpha" in markdown
        assert "Beta" in markdown
        assert "Gamma" in markdown

    def test_convert_to_markdown_respects_strip_flag(self, monkeypatch):
        converter = WikiTextConverter()
        monkeypatch.setattr(converter, "_wikitext_to_markdown", lambda wt: "<p>HTML Body</p>")
        metadata = {"title": "Sample"}

        with_html = converter.convert_to_markdown("ignored", metadata, strip_html=False)
        assert "<p>HTML Body</p>" in with_html

        stripped = converter.convert_to_markdown("ignored", metadata, strip_html=True)
        assert "<p>HTML Body</p>" not in stripped
