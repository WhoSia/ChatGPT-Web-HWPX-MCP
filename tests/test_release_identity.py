from pathlib import Path

import server_p2
from hwpx_mcp import release
from hwpx_mcp.orchestration import p418_product

ROOT = Path(__file__).resolve().parents[1]


def test_runtime_modules_share_the_declared_identity():
    assert release.PRODUCT == server_p2.P2_VERSION == p418_product.PRODUCT
    assert release.PHASE == server_p2.core.PHASE


def test_runtime_files_do_not_repeat_the_product_string():
    for name in ("Dockerfile", "hwpx_mcp/interfaces/compact_server.py",
                 "hwpx_mcp/orchestration/p418_product.py", "scripts/p418_release_smoke.py",
                 "scripts/verify_production_boundary.py"):
        assert release.PRODUCT not in (ROOT / name).read_text(encoding="utf-8"), name
