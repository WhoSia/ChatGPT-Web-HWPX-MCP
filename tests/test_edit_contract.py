"""Malformed edits get one predictable error code that names the edit."""
from __future__ import annotations

import pytest

from hwpx_mcp.interfaces.edit_contract import check_edits

GOOD = [{"find": "a", "replace": ""}, {"at": "p", "text": "t\n"}, {"after": "p", "insert": "x"},
        {"delete": "p"}, {"at": "p", "memo": "m"}, {"table": "t", "row": 0, "col": 0, "text": ""},
        {"table": "t", "row": 0, "col": 0, "shade": "#FFF000"}, {"table": "t", "delete_row": 1},
        {"table": "t", "merge": [[0, 0], [0, 1]]}, {"table": "t", "split": [0, 0]}]


def test_every_documented_shape_passes():
    check_edits(GOOD)


@pytest.mark.parametrize("edit", [
    {"foo": 1}, {"at": "p"}, {"find": 5, "replace": "a"}, {"find": "a"}, {"find": "a", "replace": None},
    {"table": "t", "row": 0}, {"table": "t", "row": "0", "col": 0, "text": "a"},
    {"table": "t", "row": -1, "col": 0, "text": "a"}, {"table": "t", "merge": 5},
    {"table": "t", "merge": [[0, 0]]}, {"table": "t", "split": [0]}, {"table": "t", "delete_row": True},
])
def test_wrong_shapes_are_invalid_edits(edit):
    with pytest.raises(ValueError, match=r"INVALID_EDIT: edit 1\b"):
        check_edits([GOOD[0], edit])


@pytest.mark.parametrize("text", ["a\x00b", "a\x0bb", "a\ud800b", "a\ufffeb"])
def test_characters_xml_cannot_hold_are_refused_before_writing(text):
    with pytest.raises(ValueError, match="INVALID_TEXT: edit 0"):
        check_edits([{"find": "a", "replace": text}])
