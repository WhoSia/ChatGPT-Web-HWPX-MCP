"""Form values carry the same text limits as edits."""
from __future__ import annotations

import pytest

from hwpx_mcp.forms.blanks import plan_fill

BLANKS = [{"key": "k", "kind": "cell", "table": "t", "target": "c"}]


@pytest.mark.parametrize("text", ["a\x00", "a\x0bb", "\ud800"])
def test_control_characters_are_refused_before_writing(text):
    with pytest.raises(ValueError, match="INVALID_TEXT"):
        plan_fill(BLANKS, {"k": text})


def test_newlines_and_tabs_stay_allowed():
    assert plan_fill(BLANKS, {"k": "a\n\tb"})[1][0]["text"] == "a\n\tb"
