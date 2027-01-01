"""Values an LLM client actually sends: null, "false", nested objects."""
from __future__ import annotations

import pytest

from hwpx_mcp.forms.blanks import plan_fill

BLANKS = [
    {"key": "성명", "kind": "line", "target": "p1", "start": 3, "end": 3, "old": ""},
    {"key": "동의", "kind": "checkbox", "target": "p2", "start": 4, "end": 5, "old": "□"},
    {"key": "연락처", "kind": "cell", "table": "t1", "target": "c1"},
]


def test_null_leaves_the_blank_alone_instead_of_writing_none():
    assert plan_fill(BLANKS, {"성명": None, "연락처": None, "동의": None}) == ([], [])


@pytest.mark.parametrize("value", [False, "false", "False", "no", "아니오", "0", 0, ""])
def test_negative_words_never_tick_a_box(value):
    assert plan_fill(BLANKS, {"동의": value}) == ([], [])


@pytest.mark.parametrize("value", [True, "true", "예", "■"])
def test_affirmative_words_tick_the_box(value):
    inline, _ = plan_fill(BLANKS, {"동의": value})
    assert [op["text"] for op in inline] == ["■"]


@pytest.mark.parametrize("key,value", [("동의", "maybe"), ("성명", {"a": 1}), ("연락처", ["x"])])
def test_unusable_values_are_refused(key, value):
    with pytest.raises(ValueError, match="INVALID_VALUE"):
        plan_fill(BLANKS, {key: value})
