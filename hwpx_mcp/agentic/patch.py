"""Transactional multi-kind patch over HWPX: preview (dry-run), atomic apply, verify.

``hwpx_edit`` accepts one kind of edit per call. This module combines text,
table, paragraph and memo edits into one all-or-nothing candidate: every phase
runs on a temporary copy of the current bytes, the final candidate is
validated, and only then is it committed as one new revision. Any failure
discards the candidate, so the original document is never partially edited.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path

from hwpx_mcp.agentic.maps import load_maps
from hwpx_mcp.agentic.outline import build_outline
from hwpx_mcp.document.p2_document import apply_edits_atomic
from hwpx_mcp.document.p24_inline import apply_inline_edits_atomic
from hwpx_mcp.document.p28_tables import apply_table_edits_atomic, build_table_map
from hwpx_mcp.document.p320_annotation_apparatus import apply_annotation_apparatus_atomic
from hwpx_mcp.document.p323_advanced_tables import apply_advanced_table_edits_atomic

MAX_PATCH_EDITS = 60
MAX_DIFF_ITEMS = 80


def classify_edits(edits: list[dict]) -> dict:
    """Split mixed edits into the four existing engines' operation buckets."""
    if not isinstance(edits, list) or not edits:
        raise ValueError("EDITS_REQUIRED: provide at least one edit")
    if len(edits) > MAX_PATCH_EDITS:
        raise ValueError(f"TOO_MANY_EDITS: at most {MAX_PATCH_EDITS} edits in one patch")
    buckets: dict[str, list[dict]] = {"text": [], "table": [], "paragraph": [], "memo": []}
    for edit in edits:
        if not isinstance(edit, dict):
            raise ValueError("Each edit must be an object")
        if "find" in edit:
            buckets["text"].append(edit)
        elif "table" in edit:
            buckets["table"].append(edit)
        elif "memo" in edit:
            buckets["memo"].append(edit)
        elif any(key in edit for key in ("at", "after", "delete")):
            buckets["paragraph"].append(edit)
        else:
            raise ValueError(f"UNKNOWN_EDIT_SHAPE: {sorted(edit)[:8]}")
    return buckets


def find_replace_operations(inline_paragraphs: list[dict], edits: list[dict]) -> list[dict]:
    """Resolve find/replace edits to guarded inline operations (all paragraphs)."""
    operations: list[dict] = []
    for edit in edits:
        find, replace = edit["find"], edit["replace"]
        if not find:
            raise ValueError("FIND_TEXT_REQUIRED")
        hits = []
        for paragraph in inline_paragraphs:
            text = paragraph.get("inline_text", "")
            start = text.find(find)
            while start >= 0:
                hits.append((paragraph["locator"], start))
                start = text.find(find, start + len(find))
        if not hits:
            raise ValueError(f"TEXT_NOT_FOUND: {find!r}")
        if len(hits) > 1 and not edit.get("all"):
            raise ValueError(
                f"TEXT_NOT_UNIQUE: {find!r} occurs {len(hits)} times; use a longer phrase or set all=true"
            )
        operations += [
            {
                "op": "replace_inline_text",
                "target": target,
                "start": start,
                "end": start + len(find),
                "text": replace,
                "expected_text": find,
            }
            for target, start in hits
        ]
    return operations


def paragraph_operation(edit: dict) -> dict:
    if "delete" in edit:
        return {"op": "delete_paragraph", "target": edit["delete"]}
    if "after" in edit:
        return {"op": "insert_paragraph_after", "target": edit["after"], "text": edit["insert"]}
    return {"op": "replace_paragraph_text", "target": edit["at"], "text": edit["text"]}


def table_operations(tables: list[dict], edits: list[dict]) -> list[dict]:
    """Translate compact-surface table edits into engine table operations."""
    by_locator = {t["locator"]: t for t in tables}
    operations: list[dict] = []
    for edit in edits:
        table = by_locator.get(edit["table"])
        if table is None:
            raise ValueError("UNKNOWN_TABLE: use an address from hwpx_read")
        cells = {(c["row"], c["col"]): c for c in table["cells"]}

        def cell_at(row, col):
            cell = cells.get((row, col))
            if cell is None:
                raise ValueError(f"NO_CELL at row {row} col {col} (merged or out of range)")
            return cell["locator"]

        base = {"table": edit["table"]}
        if "add_row_after" in edit:
            operations.append({**base, "op": "insert_row_by_clone", "ref_row": edit["add_row_after"]})
        elif "delete_row" in edit:
            operations.append({**base, "op": "delete_row", "row": edit["delete_row"]})
        elif "delete_column" in edit:
            operations.append({**base, "op": "delete_column", "col": edit["delete_column"]})
        elif "add_column_after" in edit:
            col = edit["add_column_after"]
            anchor = next(
                (c for c in table["cells"] if c["col"] == col and c["row_span"] == 1 and c["col_span"] == 1),
                None,
            )
            if anchor is None:
                raise ValueError(f"NO_UNMERGED_CELL in column {col}")
            operations.append({**base, "op": "insert_column_native_bounded", "cell": anchor["locator"],
                               "direction": "RIGHT"})
        elif "merge" in edit:
            (top, left), (bottom, right) = edit["merge"]
            operations.append({**base, "op": "merge_cells", "start_cell": cell_at(top, left),
                               "end_cell": cell_at(bottom, right)})
        elif "split" in edit:
            operations.append({**base, "op": "split_merged_cell", "cell": cell_at(*edit["split"])})
        elif "shade" in edit:
            operations.append({**base, "op": "set_cell_shading", "cell": cell_at(edit["row"], edit["col"]),
                               "color": edit["shade"]})
        else:
            operations.append({**base, "op": "set_cell_text", "cell": cell_at(edit["row"], edit["col"]),
                               "text": edit["text"]})
    return operations


def summarize_diff(before_maps: dict, after_maps: dict) -> dict:
    """Paragraph/cell-level preview of what changed between two map snapshots."""
    before_paragraphs = {p["locator"]: p.get("text", "") for p in before_maps["document"]["paragraphs"]}
    after_paragraphs = {p["locator"]: p.get("text", "") for p in after_maps["document"]["paragraphs"]}
    paragraph_changes = []
    for locator, text in before_paragraphs.items():
        other = after_paragraphs.get(locator)
        if other is not None and other != text:
            paragraph_changes.append({"at": locator, "before": text[:200], "after": other[:200]})
    inserted = [{"at": loc, "text": after_paragraphs[loc][:200]}
                for loc in after_paragraphs if loc not in before_paragraphs]
    deleted = [{"at": loc, "text": before_paragraphs[loc][:200]}
               for loc in before_paragraphs if loc not in after_paragraphs]

    before_tables = {t["locator"]: t for t in before_maps["tables"].get("tables", [])}
    after_tables = {t["locator"]: t for t in after_maps["tables"].get("tables", [])}
    cell_changes = []
    table_notes = []
    for locator, table in after_tables.items():
        if locator not in before_tables:
            table_notes.append({"type": "table_added", "table": locator, "rows": table["rows"], "cols": table["cols"]})
            continue
        old = {(c["row"], c["col"]): c["text"] for c in before_tables[locator]["cells"]}
        new = {(c["row"], c["col"]): c["text"] for c in table["cells"]}
        if before_tables[locator]["rows"] != table["rows"] or before_tables[locator]["cols"] != table["cols"]:
            table_notes.append({"type": "table_resized", "table": locator,
                                "before": [before_tables[locator]["rows"], before_tables[locator]["cols"]],
                                "after": [table["rows"], table["cols"]]})
        for key in sorted(set(old) | set(new)):
            if old.get(key) != new.get(key):
                cell_changes.append({"table": locator, "row": key[0], "col": key[1],
                                     "before": str(old.get(key, ""))[:160], "after": str(new.get(key, ""))[:160]})
    for locator in before_tables:
        if locator not in after_tables:
            table_notes.append({"type": "table_removed", "table": locator})

    changed = bool(paragraph_changes or inserted or deleted or cell_changes or table_notes)
    return {
        "changed": changed,
        "paragraph_changes": paragraph_changes[:MAX_DIFF_ITEMS],
        "paragraphs_inserted": inserted[:MAX_DIFF_ITEMS],
        "paragraphs_deleted": deleted[:MAX_DIFF_ITEMS],
        "cell_changes": cell_changes[:MAX_DIFF_ITEMS],
        "table_notes": table_notes[:MAX_DIFF_ITEMS],
        "counts": {
            "paragraph_changed": len(paragraph_changes),
            "paragraph_added": len(inserted),
            "paragraph_removed": len(deleted),
            "cell_changed": len(cell_changes),
            "table_structure_events": len(table_notes),
        },
        "truncated": any(
            len(items) > MAX_DIFF_ITEMS
            for items in (paragraph_changes, inserted, deleted, cell_changes, table_notes)
        ),
    }


def patch_plan_sha256(edits: list[dict], revision: int) -> str:
    seed = json.dumps({"revision": int(revision), "edits": edits}, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()


def apply_patch_to_candidate(candidate: Path, edits: list[dict], *, validator=None) -> dict:
    """Run every edit phase on a candidate copy and verify the final package.

    The candidate file is modified in place; the caller decides whether to
    commit it. An exception leaves the caller's original untouched.
    """
    buckets = classify_edits(edits)
    phases: list[str] = []
    transcripts: dict[str, dict] = {}
    before_maps = load_maps(candidate)

    if buckets["text"]:
        operations = find_replace_operations(before_maps["inline"]["paragraphs"], buckets["text"])
        transcripts["text"] = apply_inline_edits_atomic(
            candidate, operations, expected_revision=1, current_revision=1, validator=None
        )
        phases.append("text")
    if buckets["table"]:
        tables = build_table_map(candidate)["tables"]
        operations = table_operations(tables, buckets["table"])
        if any(op["op"] == "insert_column_native_bounded" for op in operations):
            if len(operations) != 1:
                raise ValueError("ADD_COLUMN_ALONE: send add_column_after as the only edit")
            transcripts["table"] = apply_advanced_table_edits_atomic(
                candidate, operations, expected_revision=1, current_revision=1, validator=None
            )
        else:
            transcripts["table"] = apply_table_edits_atomic(
                candidate, operations, expected_revision=1, current_revision=1, validator=None
            )
        phases.append("table")
    if buckets["paragraph"]:
        operations = [paragraph_operation(edit) for edit in buckets["paragraph"]]
        transcripts["paragraph"] = apply_edits_atomic(
            candidate, operations, expected_revision=1, current_revision=1, validator=None
        )
        phases.append("paragraph")
    if buckets["memo"]:
        operations = [
            {"op": "add_memo", "paragraph": edit["at"], "text": edit["memo"]}
            for edit in buckets["memo"]
        ]
        transcripts["memo"] = apply_annotation_apparatus_atomic(
            candidate, operations, expected_revision=1, current_revision=1, validator=None
        )
        phases.append("memo")

    validation = validator(candidate) if validator is not None else None
    after_maps = load_maps(candidate)
    diff = summarize_diff(before_maps, after_maps)
    structure_changed = before_maps["document"]["structure_sha256"] != after_maps["document"]["structure_sha256"]
    semantic_changed = before_maps["document"]["semantic_sha256"] != after_maps["document"]["semantic_sha256"]
    verification = {
        "phases_run": phases,
        "phase_count": len(phases),
        "semantic_changed": semantic_changed,
        "structure_changed": structure_changed,
        "changed": diff["changed"],
        "no_op": not diff["changed"],
        "validation_ok": None if validation is None else bool(validation.get("valid", True)),
        "semantic_sha256": {"before": before_maps["document"]["semantic_sha256"],
                            "after": after_maps["document"]["semantic_sha256"]},
        "structure_sha256": {"before": before_maps["document"]["structure_sha256"],
                             "after": after_maps["document"]["structure_sha256"]},
    }
    return {
        "edits_planned": len(edits),
        "phases": phases,
        "transcripts": transcripts,
        "diff": diff,
        "verification": verification,
        "validation": validation,
    }


def preview_patch(path: Path, edits: list[dict], *, validator=None) -> dict:
    """Dry-run: apply edits to a throwaway copy and report the diff only."""
    fd, name = tempfile.mkstemp(prefix=path.stem + ".agentic-preview-", suffix=".hwpx", dir=str(path.parent))
    os.close(fd)
    candidate = Path(name)
    try:
        shutil.copyfile(path, candidate)
        return apply_patch_to_candidate(candidate, edits, validator=validator)
    finally:
        try:
            candidate.unlink()
        except FileNotFoundError:
            pass


def outline_headings(path: Path) -> list[dict]:
    """Small helper for wrapping tools that report heading context after a patch."""
    maps = load_maps(path, formatting=True)
    return [{"id": e["id"], "level": e["level"], "heading": e["heading"]} for e in build_outline(maps)["outline"]]
