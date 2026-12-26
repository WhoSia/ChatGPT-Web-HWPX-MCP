---
name: hwpx-authoring
description: "Use for professional Korean HWPX document creation, redesign, template filling, or design review with ChatGPT Web HWPX MCP."
---

# HWPX Authoring Skill

## Goal

Produce an editable native HWPX that is not merely valid, but readable, professionally structured, and aligned with the user's intended document archetype.

## Route by available tools

The deployed ChatGPT/Claude surface normally exposes 18 `hwpx_*` tools. Inspect the available tools before choosing a route; a cached connector may lack new arguments. Never invent a missing tool or silently treat an unexecuted operation as completed.

| Task | Compact route |
|---|---|
| New document | `hwpx_create` (Markdown), then `hwpx_preview` and `hwpx_download`. |
| Existing document | `hwpx_upload_link` → user supplies document ID → `hwpx_outline` or `hwpx_read`. |
| Long document | `hwpx_outline` → `hwpx_find` → `hwpx_read(section=...)`; continue only against the inspected revision. |
| Template fill | `hwpx_form_schema` → `hwpx_fill_form`; use `hwpx_form` / `hwpx_fill` for simpler blanks. |
| Bounded edit | `hwpx_patch(dry_run=true)` → inspect diff → commit identical edits with the same revision; `hwpx_edit` for one edit kind. |
| Check and deliver | `hwpx_lint`, targeted `hwpx_preview`, `hwpx_compare` when comparing documents; `hwpx_download` for the committed revision, `hwpx_restore` for undo. |
| Table / extraction | `hwpx_table` for one table; `hwpx_extract` for several documents. |

If the explicitly available server exposes extended native authoring tools, use [extended authoring routes](references/extended-authoring-routes.md). Those are not callable on the compact production surface. Do not expose all historical tools to work around a missing compact feature.

## Design constitution

- Semantic importance must have visual consequence; long prose follows reading geometry, not centered symmetry.
- Dense blocks need width/padding/whitespace budget; hierarchy uses size, weight, whitespace, rule/background and placement.
- Executive summary may appear early; formal conclusion belongs after the main development.
- Color, boxes and icons encode meaning, not default decoration. Professional reports avoid emoji/icon ornament unless explicitly appropriate.
- The agent chooses archetype and semantic intent; the compiler chooses most raw formatting values.
- Prefer minimal evidence-bound repair over global restyling.

## Visual acceptance and tool economy

- Before authoring, choose the document archetype, narrative hierarchy, tables and intended reader; review the actual content, not a generic template or decorative color.
- Prefer one meaningful creation or bounded patch. For pages with wide/dense tables or equations, review the affected page and adjacent page where available; for long reports inspect first, middle and last page. Watch for clipped text, weak header contrast, and near-empty trailing pages. Repair only the relevant scope; if the compact surface lacks a layout repair, disclose it.
- A generated file is not automatically a polished report. Verify text and table changes by reading the committed revision, and use a fresh download link. A preview digest, when exposed, must refer to the same revision.
- On an existing document avoid global restyling: use minimal locator-bound edits and keep original table structure and paragraph styles.

## Important boundary

A static preview PASS means native/layout mechanics look safe. It does **not** mean the document is visually excellent. Rendered pages or human review are stronger evidence for visual judgments. Use [evidence authority](references/evidence-authority.md) when a claim depends on render or human evidence.
