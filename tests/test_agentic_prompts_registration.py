from __future__ import annotations

import asyncio
import inspect
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from hwpx_mcp.agentic.prompts import PROMPT_SPECS, register_prompts
from hwpx_mcp.interfaces import compact_agentic, compact_surface
from hwpx_mcp.interfaces.compact_agentic import register_agentic_prompts, register_agentic_tools

EXPECTED_TOOLS = {
    "hwpx_outline",
    "hwpx_find",
    "hwpx_form_schema",
    "hwpx_fill_form",
    "hwpx_patch",
    "hwpx_lint",
    "hwpx_compare",
    "hwpx_table",
    "hwpx_extract",
}
EXPECTED_PROMPTS = {
    "official_draft_to_form",
    "form_review_checklist",
    "report_version_diff",
    "meeting_notes_to_table",
    "long_document_digest",
    "safe_bulk_edit",
}


class _Core:
    def __init__(self):
        self.mcp = MCPServer("prompt-test")


class _App:
    def __init__(self):
        self.core = _Core()


def test_agentic_tools_and_prompts_register_on_an_mcp_server():
    app = _App()
    register_agentic_tools(app)
    register_agentic_prompts(app.core.mcp)
    tools = {tool.name: tool for tool in asyncio.run(app.core.mcp.list_tools())}
    assert EXPECTED_TOOLS <= set(tools)
    patch_schema = tools["hwpx_patch"].input_schema
    assert {"document_id", "revision", "edits"} <= set(patch_schema["properties"])
    assert patch_schema["properties"]["dry_run"]["default"] is True
    fill_schema = tools["hwpx_fill_form"].input_schema
    assert {"document_id", "revision", "values"} <= set(fill_schema["properties"])
    prompts = {prompt.name: prompt for prompt in asyncio.run(app.core.mcp.list_prompts())}
    assert EXPECTED_PROMPTS <= set(prompts)
    assert len(PROMPT_SPECS) == 6
    args = {arg.name: arg for arg in prompts["official_draft_to_form"].arguments}
    assert "topic" in args and args["topic"].required is False


def test_every_prompt_renders_and_names_the_tools_it_uses():
    mcp = MCPServer("prompt-render")
    register_prompts(mcp)
    expected_tool_mentions = {
        "official_draft_to_form": "hwpx_fill_form",
        "form_review_checklist": "hwpx_form_schema",
        "report_version_diff": "hwpx_compare",
        "meeting_notes_to_table": "hwpx_create",
        "long_document_digest": "hwpx_outline",
        "safe_bulk_edit": "hwpx_patch",
    }
    for name, mention in expected_tool_mentions.items():
        rendered = asyncio.run(mcp.get_prompt(name, {}))
        text = rendered.messages[0].content.text
        assert mention in text, name
        assert "document_id" in text
        assert len(text) > 200


def test_compact_surface_wires_agentic_tools_prompts_section_read_and_instructions():
    source = inspect.getsource(compact_surface)
    assert "register_agentic_tools(app)" in source
    assert "register_agentic_prompts(mcp)" in source
    assert 'section: str = ""' in source
    assert "read_outline_section(app, document_id, section" in source
    for tool_name in ("hwpx_outline", "hwpx_patch", "hwpx_lint", "hwpx_fill_form", "hwpx_table",
                      "hwpx_compare", "hwpx_extract", "hwpx_find"):
        assert tool_name in compact_surface.INSTRUCTIONS
    assert "approximation of Hancom's layout" in compact_surface.INSTRUCTIONS


def test_agentic_module_exports_are_importable():
    for module in ("maps", "outline", "lint", "form_schema", "tables", "diff", "extract", "patch", "prompts"):
        imported = __import__(f"hwpx_mcp.agentic.{module}", fromlist=["*"])
        assert imported is not None
    assert Path(compact_agentic.__file__).name == "compact_agentic.py"


def test_authoring_skill_routes_to_registered_compact_tools():
    import re

    root = Path(__file__).resolve().parents[1] / "skills" / "hwpx-authoring"
    skill = (root / "SKILL.md").read_text()
    route = skill.split("## Route by available tools", 1)[1].split("## Design constitution", 1)[0]
    app = _App()
    compact_surface.register_tools(app)
    register_agentic_tools(app)
    names = {tool.name for tool in asyncio.run(app.core.mcp.list_tools())}
    assert set(re.findall(r"\b(?:hwpx_[a-z_]+)\b", route)) == names
    legacy = root / "references" / "extended-authoring-routes.md"
    assert legacy.is_file()
    assert "create_rich_document_and_deliver" in legacy.read_text()
    assert "create_rich_document_and_deliver" not in route
    for match in re.findall(r"\]\(([^)]+\.md)\)", legacy.read_text()):
        assert (legacy.parent / match).is_file(), match
