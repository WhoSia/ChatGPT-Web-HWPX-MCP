"""Find and mask personal identifiers in an HWPX package.

The rules live in ``contracts/pii_scan.ts``; this module only moves text between
the package and that scanner. A mask is as long as the value it replaces, so the
XML is edited character for character and run formatting is untouched.
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import zipfile
from pathlib import Path

from lxml import etree
from PIL import Image

_ROOT = Path(__file__).resolve().parents[2]
_TEXT_SUFFIXES = (".xml", ".hpf", ".txt", ".rdf")


def _runtime() -> str:
    configured = os.environ.get("PII_TS_RUNTIME")
    if configured:
        return configured
    compiled = _ROOT / "runtime" / "contracts" / "pii_scan.js"
    return str(compiled if compiled.is_file() else _ROOT / "contracts" / "pii_scan.ts")


def _scan(items: list[dict]) -> list[dict]:
    try:
        run = subprocess.run(
            ["node", _runtime()], input=json.dumps({"texts": items}).encode(),
            capture_output=True, timeout=60, check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("PII_SCANNER_UNAVAILABLE") from exc
    return json.loads(run.stdout)["findings"]


def _local(node) -> str:
    tag = node.tag
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _fragments(paragraph) -> list[tuple]:
    """(node, "text"|"tail", value) pieces of one paragraph, excluding nested paragraphs.

    Tabs and line breaks appear as separators so numbers never join across them.
    """
    pieces: list[tuple] = []
    for run in paragraph:
        if _local(run) != "run":
            continue
        for t in run:
            if _local(t) != "t":
                continue
            if t.text:
                pieces.append((t, "text", t.text))
            for child in t:
                if _local(child) in ("tab", "lineBreak"):
                    pieces.append((None, "", "\n"))
                if child.tail:
                    pieces.append((child, "tail", child.tail))
    return pieces


def _cell_label(paragraph) -> str:
    """Text of the cell to the left and of the column's first cell."""
    cell = next((a for a in paragraph.iterancestors() if _local(a) == "tc"), None)
    if cell is None:
        return ""
    row = cell.getparent()
    cells = [c for c in row if _local(c) == "tc"]
    index = cells.index(cell)
    first_row = next(r for r in row.getparent() if _local(r) == "tr")
    heads = [c for c in first_row if _local(c) == "tc"]
    labels = cells[index - 1:index] + (heads[index:index + 1] if row is not first_row else [])
    return " ".join(
        "".join(t.itertext()) for c in labels for t in c.iter() if _local(t) == "t"
    )[:80]


def _read_paragraphs(entries: dict[str, bytes]) -> tuple[dict, list[tuple], list[dict]]:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False)
    trees, paragraphs, items = {}, [], []
    for name in sorted(entries):
        if not (name.startswith("Contents/") and name.endswith(".xml")):
            continue
        root = etree.fromstring(entries[name], parser)
        trees[name] = root
        for node in root.iter():
            if _local(node) != "p":
                continue
            pieces = _fragments(node)
            text = "".join(p[2] for p in pieces)
            if text.strip():
                items.append({"id": len(paragraphs), "text": text, "context": _cell_label(node)})
                paragraphs.append((name, node, pieces, text))
    return trees, paragraphs, items


def _entries(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as package:
        return {info.filename: package.read(info) for info in package.infolist()}


def scan_pii(path: Path) -> dict:
    """Report identifiers with their values already masked."""
    _trees, paragraphs, items = _read_paragraphs(_entries(path))
    found = _scan(items)
    findings = []
    for hit in found:
        name, node, _pieces, _text = paragraphs[hit["id"]]
        findings.append({
            "kind": hit["kind"],
            "masked": hit["masked"],
            "part": name.removeprefix("Contents/"),
            "in_table": any(_local(a) == "tc" for a in node.iterancestors()),
        })
    by_kind: dict[str, int] = {}
    for finding in findings:
        by_kind[finding["kind"]] = by_kind.get(finding["kind"], 0) + 1
    return {"total": len(findings), "by_kind": by_kind, "findings": findings[:200]}


def _blank_png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (1, 1), "white").save(out, "PNG")
    return out.getvalue()


def mask_pii(path: Path, target: Path) -> dict:
    """Write a masked copy of ``path`` to ``target`` and report what remains."""
    entries = _entries(path)
    trees, paragraphs, items = _read_paragraphs(entries)
    found = _scan(items)
    replacements: dict[str, str] = {}
    by_paragraph: dict[int, list[dict]] = {}
    for hit in found:
        by_paragraph.setdefault(hit["id"], []).append(hit)

    changed: set[str] = set()
    for index, hits in by_paragraph.items():
        name, node, pieces, text = paragraphs[index]
        chars = list(text)
        for hit in hits:
            replacements[text[hit["start"]:hit["end"]]] = hit["masked"]
            chars[hit["start"]:hit["end"]] = hit["masked"]
        offset = 0
        for owner, slot, value in pieces:
            if owner is not None:
                setattr(owner, slot, "".join(chars[offset:offset + len(value)]))
            offset += len(value)
        # The cached line layout no longer matches the text; Hancom rebuilds it.
        for child in [c for c in node if _local(c) == "linesegarray"]:
            node.remove(child)
        changed.add(name)

    for name in changed:
        entries[name] = etree.tostring(trees[name], xml_declaration=True, encoding="UTF-8", standalone=True)

    # Copies outside paragraph text: field parameters, metadata, the text preview.
    for name, payload in entries.items():
        if not name.endswith(_TEXT_SUFFIXES):
            continue
        updated = payload
        for raw, masked in sorted(replacements.items(), key=lambda r: -len(r[0])):
            updated = updated.replace(raw.encode(), masked.encode())
        entries[name] = updated
    if found:
        # The thumbnail is a picture of the unmasked page.
        for name in list(entries):
            if name.startswith("Preview/PrvImage"):
                entries[name] = _blank_png()

    with zipfile.ZipFile(path) as source, zipfile.ZipFile(target, "w") as out:
        for info in source.infolist():
            out.writestr(info, entries[info.filename], compress_type=info.compress_type)

    remaining = [
        name for name, payload in entries.items()
        if name.endswith(_TEXT_SUFFIXES) and any(raw.encode() in payload for raw in replacements)
    ]
    return {
        "masked": len(found),
        "rescan_total": scan_pii(target)["total"],
        "residual_parts": remaining,
    }
