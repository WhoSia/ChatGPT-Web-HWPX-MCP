"""Page images, PDF and .hwp conversion: rhwp (WASM, under Node), resvg rasterizes.

An approximation for review, never Hancom print authority. The Node process is
short-lived and uses --liftoff-only, which halves its peak memory.
"""
from __future__ import annotations

import io
import json
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from PIL import Image

RENDERER_DIR = Path(__file__).with_name("rhwp_wasm")
# One renderer at a time: each uses a few hundred MB and the host has 512 MB.
_RENDERER = threading.Lock()
PDF_MAX_PAGES = 60
_PDF_CHUNK = 4


class PageRenderError(RuntimeError):
    pass


def renderer_available() -> bool:
    modules = RENDERER_DIR / "node_modules"
    return bool(shutil.which("node")) and all(
        (modules / package).is_dir() for package in ("@rhwp/core", "@resvg/resvg-js"))


def _run(script: str, *args: str, timeout_seconds: int = 60) -> dict:
    if not renderer_available():
        raise PageRenderError("RENDERER_NOT_INSTALLED")
    try:
        with _RENDERER:
            proc = subprocess.run(
                [shutil.which("node"), "--liftoff-only", str(RENDERER_DIR / script), *args],
                capture_output=True, timeout=timeout_seconds, check=False,
            )
    except subprocess.TimeoutExpired as exc:
        raise PageRenderError("RENDER_TIMEOUT") from exc
    if proc.returncode != 0:
        raise PageRenderError("RENDER_FAILED")
    info = json.loads(proc.stdout.decode("utf-8").strip().splitlines()[-1])
    if info.get("error"):
        raise PageRenderError(f"{info['error']}: document has {info['pages']} page(s)")
    return info


def render_page_png(document: bytes, page: int = 1, *, dpi: int = 90,
                    timeout_seconds: int = 120) -> tuple[bytes, int]:
    """Return (png, total_pages) for a 1-based page number."""
    if type(page) is not int or page < 1:
        raise PageRenderError("PAGE_OUT_OF_RANGE")
    with tempfile.TemporaryDirectory(prefix="hwpx-page-") as tmp:
        source, png = Path(tmp) / "in.hwpx", Path(tmp) / "page.png"
        source.write_bytes(document)
        info = _run("render.mjs", str(source), str(page - 1), str(png), str(dpi),
                    timeout_seconds=timeout_seconds)
        return png.read_bytes(), int(info["pages"])


def render_page_review(document: bytes, page: int = 1, *, candidate_offset: int = 0,
                       dpi: int = 90, timeout_seconds: int = 120) -> tuple[bytes, int, dict]:
    """Render once and match source paragraphs from the same immutable bytes."""
    from hwpx_mcp.document.p2_document import build_document_map
    from hwpx_mcp.render.p431_page_context import page_paragraph_candidates

    if type(page) is not int or page < 1:
        raise PageRenderError("PAGE_OUT_OF_RANGE")
    if type(candidate_offset) is not int or candidate_offset < 0:
        raise ValueError("CANDIDATE_OFFSET_INVALID")
    with tempfile.TemporaryDirectory(prefix="hwpx-page-review-") as tmp:
        source, png, svg = (Path(tmp) / name for name in ("in.hwpx", "page.png", "page.svg"))
        source.write_bytes(document)
        info = _run("render.mjs", str(source), str(page - 1), str(png), str(dpi), str(svg),
                    timeout_seconds=timeout_seconds)
        candidates = page_paragraph_candidates(svg.read_bytes(), build_document_map(source)["paragraphs"],
                                                offset=candidate_offset)
        return png.read_bytes(), int(info["pages"]), candidates


def render_pdf(document: bytes, *, dpi: int = 96, timeout_seconds: int = 180) -> tuple[bytes, int]:
    """Return (pdf, total_pages). Pages are images, so the text is not selectable.

    timeout_seconds applies to each group of pages.
    """
    with tempfile.TemporaryDirectory(prefix="hwpx-pdf-") as tmp:
        source, png = Path(tmp) / "in.hwpx", Path(tmp) / "page.png"
        source.write_bytes(document)
        jpegs: list[tuple[bytes, int, int]] = []
        start, total = 0, 1
        while start < total:
            info = _run("render.mjs", str(source), f"{start}-{start + _PDF_CHUNK - 1}",
                        str(png), str(dpi), timeout_seconds=timeout_seconds)
            total = int(info["pages"])
            if total > PDF_MAX_PAGES:
                raise PageRenderError(f"TOO_MANY_PAGES: {total} (limit {PDF_MAX_PAGES})")
            for index in range(start, min(start + _PDF_CHUNK, total)):
                path = Path(f"{png}.{index}")
                with Image.open(path) as image:
                    buffer = io.BytesIO()
                    image.convert("RGB").save(buffer, "JPEG", quality=85)
                    jpegs.append((buffer.getvalue(), *image.size))
                path.unlink()
            start += _PDF_CHUNK
        return _image_pdf(jpegs, dpi), total


def _image_pdf(pages: list[tuple[bytes, int, int]], dpi: int) -> bytes:
    """A minimal PDF with one JPEG per page, without decoding them again."""
    objects: list[bytes] = [b"<< /Type /Catalog /Pages 2 0 R >>", b""]
    kids = []
    for jpeg, width, height in pages:
        w, h = width * 72 / dpi, height * 72 / dpi
        number = len(objects) + 1  # page, then its content stream, then its image
        kids.append(f"{number} 0 R")
        draw = f"q {w:.2f} 0 0 {h:.2f} 0 0 cm /I Do Q".encode()
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {w:.2f} {h:.2f}] "
                       f"/Resources << /XObject << /I {number + 2} 0 R >> >> "
                       f"/Contents {number + 1} 0 R >>".encode())
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(draw), draw))
        objects.append(f"<< /Type /XObject /Subtype /Image /Width {width} /Height {height} "
                       f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode "
                       f"/Length {len(jpeg)} >>\nstream\n".encode() + jpeg + b"\nendstream")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>".encode()
    output, offsets = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(output))
        output += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(output)
    output += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    output += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    output += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(output)


def hwp_to_hwpx(document: bytes, *, timeout_seconds: int = 60) -> bytes:
    """Convert a binary .hwp to HWPX. Layout can shift; check a preview."""
    with tempfile.TemporaryDirectory(prefix="hwp-convert-") as tmp:
        source, target = Path(tmp) / "in.hwp", Path(tmp) / "out.hwpx"
        source.write_bytes(document)
        _run("convert.mjs", str(source), str(target), timeout_seconds=timeout_seconds)
        return target.read_bytes()
