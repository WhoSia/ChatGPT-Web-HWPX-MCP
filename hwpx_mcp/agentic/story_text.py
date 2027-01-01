"""Text that is on the page but not in the body flow: headers, footers, notes, text boxes."""
from __future__ import annotations

import zipfile
from pathlib import Path
from xml.etree import ElementTree

from hwpx_mcp.document.p2_document import _local, _paragraph_nodes

STORIES = {"header": "header", "footer": "footer", "footNote": "footnote",
           "endNote": "endnote", "drawText": "textbox"}
MAX_STORIES = 60


def outside_body(path: Path, document_map: dict, *, query: str = "") -> list[dict]:
    """``{"in", "at", "text"}`` per non-empty paragraph; ``at`` works with hwpx_edit."""
    found: list[dict] = []
    with zipfile.ZipFile(path) as archive:
        for section in document_map["sections"]:
            root = ElementTree.fromstring(archive.read(section["section"]))
            parents = {child: parent for parent in root.iter() for child in parent}
            for node, locator in zip(_paragraph_nodes(root), section["paragraph_locators"]):
                story, above = None, parents.get(node)
                while above is not None and story is None:
                    story, above = STORIES.get(_local(above.tag)), parents.get(above)
                if story:
                    found.append({"in": story, "at": locator})
    texts = {p["locator"]: p["text"] for p in document_map["paragraphs"]}
    return [{**item, "text": texts[item["at"]]} for item in found
            if texts[item["at"]].strip() and query in texts[item["at"]]][:MAX_STORIES]
