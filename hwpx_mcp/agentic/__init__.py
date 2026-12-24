"""Agentic document workflows on top of the existing HWPX maps and atomic engines.

These modules are read-mostly pure functions over an HWPX path (or maps built
from it) plus a small orchestration layer that the compact MCP surface calls.
They do not introduce a second XML engine: every edit is still performed by the
revision-guarded ``hwpx_mcp.document`` atomic functions and committed through the
same metadata/revision pipeline as every other tool.
"""
from __future__ import annotations

__all__ = [
    "maps",
    "outline",
    "lint",
    "form_schema",
    "tables",
    "diff",
    "extract",
    "patch",
    "prompts",
]
