"""The served version identity, read from its one declaration in ``server_p2.py``.

The file is read as text so that nothing imports the legacy tool listing, and the
promotion gate keeps finding the declaration (and its git history) where it was.
"""
from __future__ import annotations

import re
from pathlib import Path

_SOURCE = (Path(__file__).resolve().parents[1] / "server_p2.py").read_text(encoding="utf-8")
PRODUCT = re.search(r'^P2_VERSION\s*=\s*"([^"]+)"', _SOURCE, re.M).group(1)
PHASE = re.search(r'^core\.PHASE\s*=\s*"([^"]+)"', _SOURCE, re.M).group(1)
