"""WikiText to Markdown converter with YAML frontmatter support."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urljoin

import wikitextparser as wtp
from bs4 import BeautifulSoup

from .storage import extract_category

_CATEGORY_LINK_RE = re.compile(r"\[\[Category:[^\]]+\]\]")
_TEMPLATE_RE = re.compile(r"\{\{[^{}]*\}\}")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_TRAILING_WS_RE = re.compile(r"[ \t]+\n")

_HEADER_PATTERNS = (
    (re.compile(r"^= (.+) =$", re.MULTILINE), r"# \1"),
    (re.compile(r"^== (.+) ==$", re.MULTILINE), r"## \1"),
    (re.compile(r"^=== (.+) ===$", re.MULTILINE), r"### \1"),
    (re.compile(r"^==== (.+) ====$", re.MULTILINE), r"#### \1"),
)
_BOLD_RE = re.compile(r"'''(.*?)'''")
_ITALIC_RE = re.compile(r"''(.*?)''")
_INTERNAL_PIPE_LINK_RE = re.compile(r"\[\[([^|\]]+)\|([^\]]+)\]\]")
_INTERNAL_LINK_RE = re.compile(r"\[\[([^\]]+)\]\]")
_INTERNAL_EXTRACT_RE = re.compile(r"\[\[([^|\]]+)(?:\|([^\]]+))?\]\]")
_EXTERNAL_LINK_RE = re.compile(r"(?<!\[)\[([^\s\[\]]+) ([^\]]+)\]")
_BULLET_LIST_RE = re.compile(r"^\* ", re.MULTILINE)
_NUMBERED_LIST_RE = re.compile(r"^# ", re.MULTILINE)
_PRE_TAG_RE = re.compile(r"<pre>(.*?)</pre>", re.DOTALL)
_CODE_TAG_RE = re.compile(r"<code>(.*?)</code>")
_MARKDOWN_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")

_BLOCK_TAGS = {"p", "div", "section", "article", "header", "footer", "blockquote"}
_SURROUND_NEWLINE_TAGS = {"ul", "ol", "table", "thead", "tbody", "tr", "td", "th"}


class WikiTextConverter:
    """Converts MediaWiki WikiText to Markdown with YAML frontmatter."""

    def __init__(self, base_url: str = "https://docs.alliancecan.ca/wiki/") -> None:
        self.base_url = base_url if base_url.endswith("/") else f"{base_url}/"

    def convert_to_markdown(
        self,
        wikitext: str,
        metadata: dict[str, Any],
        strip_html: bool = True,
    ) -> str:
        """Convert WikiText to Markdown with frontmatter."""
        cleaned = self._clean_wikitext(wikitext)
        markdown = self._wikitext_to_markdown(cleaned)
        if strip_html:
            markdown = self._strip_html(markdown)
        markdown = self._process_links(markdown)
        frontmatter = self._create_frontmatter(metadata)
        return f"{frontmatter}\n\n{markdown}"

    def _clean_wikitext(self, wikitext: str) -> str:
        """Remove category tags, templates (including nested), and excess blank lines."""
        wikitext = _CATEGORY_LINK_RE.sub("", wikitext)
        # Peel nested templates from innermost outward.
        while True:
            updated = _TEMPLATE_RE.sub("", wikitext)
            if updated == wikitext:
                break
            wikitext = updated
        return _MULTI_NEWLINE_RE.sub("\n\n", wikitext).strip()

    def _wikitext_to_markdown(self, wikitext: str) -> str:
        """Strip WikiText markup via wikitextparser, falling back to regex conversion."""
        try:
            parsed = wtp.parse(wikitext)
            plain = parsed.plain_text()
            if plain and plain.strip():
                return plain.strip()
        except Exception:
            pass
        return self._basic_wikitext_to_markdown(wikitext)

    def _basic_wikitext_to_markdown(self, wikitext: str) -> str:
        """Fallback regex-based WikiText to Markdown conversion."""
        # Convert lists before headers so `# Header 1` isn't turned into `1. Header 1`.
        wikitext = _BULLET_LIST_RE.sub("- ", wikitext)
        wikitext = _NUMBERED_LIST_RE.sub("1. ", wikitext)

        for pattern, replacement in _HEADER_PATTERNS:
            wikitext = pattern.sub(replacement, wikitext)

        wikitext = _BOLD_RE.sub(r"**\1**", wikitext)
        wikitext = _ITALIC_RE.sub(r"*\1*", wikitext)
        # Convert external links before internal links so Markdown `[Link Text](url)` isn't re-matched.
        wikitext = _EXTERNAL_LINK_RE.sub(r"[\2](\1)", wikitext)
        wikitext = _INTERNAL_PIPE_LINK_RE.sub(r"[\2](\1)", wikitext)
        wikitext = _INTERNAL_LINK_RE.sub(r"[\1](\1)", wikitext)
        wikitext = _PRE_TAG_RE.sub(r"```\n\1\n```", wikitext)
        wikitext = _CODE_TAG_RE.sub(r"`\1`", wikitext)
        return wikitext

    def _strip_html(self, markdown: str) -> str:
        """Remove HTML tags while preserving readable text layout."""
        soup = BeautifulSoup(markdown, "html.parser")

        for tag in soup(["script", "style"]):
            tag.decompose()
        for br in soup.find_all("br"):
            br.replace_with("\n")

        for tag in list(soup.find_all(True)):
            if tag.name in _BLOCK_TAGS:
                tag.insert_after("\n")
            elif tag.name == "li":
                prefix = "- " if tag.find_parent("ul") else "1. "
                tag.insert_before("\n" + prefix)
            elif tag.name in _SURROUND_NEWLINE_TAGS:
                tag.insert_before("\n")
                tag.insert_after("\n")
            elif tag.name == "pre":
                tag.insert_before("\n```\n")
                tag.insert_after("\n```\n")
            elif tag.name == "code":
                tag.insert_before("`")
                tag.insert_after("`")
            tag.unwrap()

        text = soup.get_text()
        text = _TRAILING_WS_RE.sub("\n", text)
        return _MULTI_NEWLINE_RE.sub("\n\n", text).strip()

    def _process_links(self, markdown: str) -> str:
        """Resolve relative wiki links against base_url."""

        def _resolve(match: re.Match[str]) -> str:
            link_text, link_url = match.group(1), match.group(2)
            if link_url.startswith(("http://", "https://", "mailto:", "#")):
                return match.group(0)
            target = link_url.lstrip("/")
            return f"[{link_text}]({urljoin(self.base_url, target)})"

        return _MARKDOWN_LINK_RE.sub(_resolve, markdown)

    def _create_frontmatter(self, metadata: dict[str, Any]) -> str:
        """Create valid YAML frontmatter for the page."""
        title = metadata.get("title", "")
        fields = {
            "title": title,
            "url": metadata.get("url", ""),
            "category": extract_category(title),
            "last_modified": metadata.get("lastmodified", ""),
            "page_id": metadata.get("pageid", ""),
            "display_title": metadata.get("displaytitle", ""),
        }
        lines = ["---"]
        for key, value in fields.items():
            if not value:
                continue
            if isinstance(value, str):
                # JSON double-quoted strings are valid YAML 1.2 scalars and escape
                # quotes, backslashes, and control characters safely.
                lines.append(f"{key}: {json.dumps(value, ensure_ascii=False)}")
            else:
                lines.append(f"{key}: {value}")
        lines.append("---")
        return "\n".join(lines)

    def extract_links(self, wikitext: str) -> list[dict[str, str]]:
        """Extract internal and external links from WikiText."""
        links: list[dict[str, str]] = [
            {
                "type": "internal",
                "page": page,
                "text": text or page,
                "url": urljoin(self.base_url, page.replace(" ", "_")),
            }
            for page, text in _INTERNAL_EXTRACT_RE.findall(wikitext)
        ]
        links.extend(
            {"type": "external", "url": url, "text": text}
            for url, text in _EXTERNAL_LINK_RE.findall(wikitext)
        )
        return links

    _extract_category = staticmethod(extract_category)
