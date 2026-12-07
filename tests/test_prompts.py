"""Tests for MCP prompts."""

import pytest

from alliance_docs_mcp.server import mcp, related_content_discovery

EXPECTED_PROMPTS = {
    "documentation_search_guide": {"search", "documentation"},
    "technical_question_template": {"technical", "question", "documentation"},
    "category_exploration_guide": {"category", "exploration", "documentation"},
    "related_content_discovery": {"related", "discovery", "documentation"},
    "getting_started_helper": {"getting-started", "onboarding", "documentation"},
}


@pytest.mark.asyncio
async def test_all_prompts_registered_with_metadata():
    prompts = {p.name: p for p in await mcp.list_prompts()}

    for name, expected_tags in EXPECTED_PROMPTS.items():
        assert name in prompts, f"Missing prompt: {name}"
        prompt = prompts[name]
        assert prompt.description
        assert prompt.tags and expected_tags.intersection(prompt.tags)


def test_related_content_discovery_does_not_cite_cosine_thresholds():
    text = related_content_discovery("slurm")
    assert "0.7" not in text
    assert "closer to 1.0" not in text
    assert "find_related_pages" in text
