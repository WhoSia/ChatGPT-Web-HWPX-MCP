"""Content-level comparison of two HWPX documents (v1 vs v2, or two reports).

Paragraph text is compared with difflib over normalized section-body
paragraphs; tables are compared cell by cell at the same (row, col), with
added/removed tables reported by size. Also summarizes changed outline sections.
"""
from __future__ import annotations

import difflib
import hashlib
from pathlib import Path

from hwpx_mcp.agentic.maps import body_paragraphs, table_grid
from hwpx_mcp.agentic.outline import build_outline
from hwpx_mcp.agentic.maps import load_maps

MAX_CHANGES = 150


def _norm(text: str) -> str:
    return " ".join(str(text or "").split())


def _section_label(outline: list[dict], index: int) -> str | None:
    owner = None
    for entry in outline:
        if entry["start_paragraph"] <= index <= entry["end_paragraph"]:
            if owner is None or entry["level"] >= owner["level"]:
                owner = entry
    return None if owner is None else f"{owner['id']}: {owner['heading']}"


def _diff_paragraphs(left: list[str], right: list[str], left_outline: list[dict]) -> list[dict]:
    matcher = difflib.SequenceMatcher(a=left, b=right, autojunk=False)
    changes: list[dict] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if tag == "replace":
            # Pair genuinely similar paragraphs as "changed"; the rest is a removal plus an addition.
            left_items = list(range(i1, i2))
            right_items = list(range(j1, j2))
            pairs: list[tuple[int, int]] = []
            for left_index in left_items:
                best = None
                best_ratio = 0.55
                for right_index in right_items:
                    if any(right_index == paired for _, paired in pairs):
                        continue
                    ratio = difflib.SequenceMatcher(a=left[left_index], b=right[right_index], autojunk=False).ratio()
                    if ratio >= best_ratio:
                        best, best_ratio = right_index, ratio
                if best is not None:
                    pairs.append((left_index, best))
            paired_left = {l for l, _ in pairs}
            paired_right = {r for _, r in pairs}
            for left_index, right_index in pairs:
                changes.append(
                    {
                        "type": "changed",
                        "before_index": left_index,
                        "after_index": right_index,
                        "section": _section_label(left_outline, left_index),
                        "before": left[left_index][:300],
                        "after": right[right_index][:300],
                    }
                )
            for left_index in left_items:
                if left_index not in paired_left:
                    changes.append({"type": "removed", "before_index": left_index,
                                    "section": _section_label(left_outline, left_index),
                                    "before": left[left_index][:300]})
            for right_index in right_items:
                if right_index not in paired_right:
                    changes.append({"type": "added", "after_index": right_index, "after": right[right_index][:300]})
        elif tag == "delete":
            for index in range(i1, i2):
                changes.append({"type": "removed", "before_index": index,
                                "section": _section_label(left_outline, index), "before": left[index][:300]})
        elif tag == "insert":
            for index in range(j1, j2):
                changes.append({"type": "added", "after_index": index, "after": right[index][:300]})
    return changes


def compare_documents(left_path: Path, right_path: Path) -> dict:
    """Return a structured diff between two HWPX files."""
    left_maps = load_maps(left_path, formatting=True)
    right_maps = load_maps(right_path, formatting=True)
    left_body = [_norm(p.get("text", "")) for p in body_paragraphs(left_maps["document"]) if p.get("text", "").strip()]
    right_body = [_norm(p.get("text", "")) for p in body_paragraphs(right_maps["document"]) if p.get("text", "").strip()]
    left_outline = build_outline(left_maps)["outline"]
    right_outline = build_outline(right_maps)["outline"]

    paragraph_changes = _diff_paragraphs(left_body, right_body, left_outline)
    matcher = difflib.SequenceMatcher(a=left_body, b=right_body, autojunk=False)

    cell_changes: list[dict] = []
    table_notes: list[dict] = []
    left_tables = left_maps["tables"].get("tables", [])
    right_tables = right_maps["tables"].get("tables", [])
    for position in range(max(len(left_tables), len(right_tables))):
        if position >= len(left_tables):
            table = right_tables[position]
            table_notes.append({"type": "table_added", "position": position, "rows": table["rows"], "cols": table["cols"],
                                "sample": table_grid(table)[:4]})
            continue
        if position >= len(right_tables):
            table = left_tables[position]
            table_notes.append({"type": "table_removed", "position": position, "rows": table["rows"], "cols": table["cols"],
                                "sample": table_grid(table)[:4]})
            continue
        before, after = table_grid(left_tables[position]), table_grid(right_tables[position])
        if left_tables[position]["rows"] != right_tables[position]["rows"] or left_tables[position]["cols"] != right_tables[position]["cols"]:
            table_notes.append({
                "type": "table_resized", "position": position,
                "before": [left_tables[position]["rows"], left_tables[position]["cols"]],
                "after": [right_tables[position]["rows"], right_tables[position]["cols"]],
            })
        for row in range(min(len(before), len(after))):
            for col in range(min(len(before[row]), len(after[row]))):
                if _norm(before[row][col]) != _norm(after[row][col]):
                    cell_changes.append(
                        {
                            "type": "cell_changed",
                            "table_position": position,
                            "before_table": left_tables[position]["locator"],
                            "after_table": right_tables[position]["locator"],
                            "row": row,
                            "col": col,
                            "before": before[row][col][:200],
                            "after": after[row][col][:200],
                        }
                    )

    left_digest = hashlib.sha256(left_maps["document"]["text"].encode("utf-8")).hexdigest()
    right_digest = hashlib.sha256(right_maps["document"]["text"].encode("utf-8")).hexdigest()

    counts = {"changed": 0, "added": 0, "removed": 0}
    for change in paragraph_changes:
        counts[change["type"]] += 1
    total = len(paragraph_changes) + len(cell_changes) + len(table_notes)
    summary_parts = []
    if counts["changed"] or counts["added"] or counts["removed"]:
        summary_parts.append(f"문단 변경 {counts['changed']}·추가 {counts['added']}·삭제 {counts['removed']}")
    if cell_changes:
        summary_parts.append(f"표 셀 변경 {len(cell_changes)}")
    if table_notes:
        summary_parts.append(f"표 구조 변화 {len(table_notes)}")
    if not summary_parts:
        summary_parts.append("내용 차이 없음")

    out_changes = paragraph_changes[:MAX_CHANGES]
    out_cells = cell_changes[:MAX_CHANGES]
    return {
        "identical": left_digest == right_digest and not cell_changes and not table_notes,
        "summary": "; ".join(summary_parts),
        "similarity": round(matcher.ratio(), 4),
        "paragraph_counts": {"before": len(left_body), "after": len(right_body)},
        "paragraph_change_counts": counts,
        "changes": out_changes,
        "table_cell_changes": out_cells,
        "table_notes": table_notes[:50],
        "truncated": len(paragraph_changes) > MAX_CHANGES or len(cell_changes) > MAX_CHANGES,
        "change_total": total,
        "outline_before": [{"id": e["id"], "level": e["level"], "heading": e["heading"]} for e in left_outline],
        "outline_after": [{"id": e["id"], "level": e["level"], "heading": e["heading"]} for e in right_outline],
        "text_sha256": {"before": left_digest, "after": right_digest},
    }
