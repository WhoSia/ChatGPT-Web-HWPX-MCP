"""Payload slimming keeps what the model needs to act."""
from __future__ import annotations

from hwpx_mcp.agentic.compact_views import compact_fields, form_map, sample_findings


def test_defaults_and_addresses_are_dropped_but_meaning_stays():
    (field,) = compact_fields([{"key": "성명", "field_type": "text", "required": True, "current_value": "",
                                "format": "일반 텍스트", "max_length": 200, "target": "cell_1", "start": None}])
    assert field == {"key": "성명", "field_type": "text", "required": True}


def test_repeats_are_sampled_and_errors_are_never_dropped():
    findings = [{"code": "SPACE", "severity": "info"}] * 40 + [{"code": "BROKEN", "severity": "error"}] * 7
    kept, omitted = sample_findings(findings)
    assert [f["code"] for f in kept].count("SPACE") == 5
    assert [f["code"] for f in kept].count("BROKEN") == 7
    assert omitted == 35


def test_map_groups_blank_keys_under_their_table_and_skips_layout_boxes():
    box = {"locator": "t0", "rows": 1, "cols": 1, "cells": [{"locator": "c0", "row": 0, "col": 0, "text": "제목"}]}
    data = {"locator": "t1", "rows": 2, "cols": 2, "cells": [
        {"locator": "c1", "row": 0, "col": 0, "text": "성명"}, {"locator": "c2", "row": 0, "col": 1, "text": ""}]}
    view = form_map({"title": "신청서", "outline": [{"id": "s1", "heading": "개요"}]}, [box, data],
                    [{"key": "성명", "target": "c2"}, {"key": "동의", "target": "p9"}])
    assert view["tables"] == [{"table": "t1", "size": "2x2", "first_row": "성명 | ", "blanks": ["성명"]}]
    assert view["layout_boxes_omitted"] == 1
    assert view["other_blanks"] == ["동의"]
    assert view["headings"] == ["s1 개요"]
