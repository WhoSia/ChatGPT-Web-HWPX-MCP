"""A negative row must be refused, not silently shift the rows that get written."""
from __future__ import annotations

import pytest

from hwpx_mcp.agentic.tables import analyse_totals, fill_from_markdown_operations

TABLE = {"locator": "t", "rows": 2, "cols": 1, "cells": [
    {"locator": f"c{r}", "row": r, "col": 0, "text": str(r), "row_span": 1, "col_span": 1}
    for r in range(2)]}
MARKDOWN = "| a |\n|---|\n| b |"


@pytest.mark.parametrize("start_row", [-1, -5])
def test_negative_start_row_writes_nothing(start_row):
    with pytest.raises(ValueError, match="START_ROW_OUT_OF_RANGE"):
        fill_from_markdown_operations(TABLE, MARKDOWN, start_row=start_row)


@pytest.mark.parametrize("header_rows", [-3, 3])
def test_totals_refuse_header_rows_outside_the_table(header_rows):
    with pytest.raises(ValueError, match="HEADER_ROWS_OUT_OF_RANGE"):
        analyse_totals(TABLE, header_rows=header_rows)
