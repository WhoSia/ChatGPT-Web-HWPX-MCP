"""One document page as PNG: rhwp (WASM, under Node) lays out, MuPDF rasterizes.

An approximation for review, never Hancom print authority. The Node process is
short-lived and uses --liftoff-only, which halves its peak memory (~157 MB).
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import pymupdf

RENDERER_DIR = Path(__file__).with_name("rhwp_wasm")


class PageRenderError(RuntimeError):
    pass


def renderer_available() -> bool:
    return bool(shutil.which("node")) and (RENDERER_DIR / "node_modules" / "@rhwp" / "core").is_dir()


def render_page_png(document: bytes, page: int = 1, *, dpi: int = 90,
                    timeout_seconds: int = 60) -> tuple[bytes, int]:
    """Return (png, total_pages) for a 1-based page number."""
    if type(page) is not int or page < 1:
        raise PageRenderError("PAGE_OUT_OF_RANGE")
    if not renderer_available():
        raise PageRenderError("RENDERER_NOT_INSTALLED")
    with tempfile.TemporaryDirectory(prefix="hwpx-page-") as tmp:
        source, svg = Path(tmp) / "in.hwpx", Path(tmp) / "page.svg"
        source.write_bytes(document)
        try:
            proc = subprocess.run(
                [shutil.which("node"), "--liftoff-only", str(RENDERER_DIR / "render.mjs"),
                 str(source), str(page - 1), str(svg)],
                capture_output=True, timeout=timeout_seconds, check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise PageRenderError("RENDER_TIMEOUT") from exc
        if proc.returncode != 0:
            raise PageRenderError("RENDER_FAILED")
        info = json.loads(proc.stdout.decode("utf-8").strip().splitlines()[-1])
        if info.get("error"):
            raise PageRenderError(f"{info['error']}: document has {info['pages']} page(s)")
        with pymupdf.open(stream=svg.read_bytes(), filetype="svg") as drawing:
            return drawing[0].get_pixmap(dpi=dpi).tobytes("png"), int(info["pages"])
