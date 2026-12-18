"""
Image to PDF Studio — Local FastAPI Web Application
Converts multiple images to a single PDF as-is (no OCR) with client-side ordering,
rotation, page sizing, and margin controls. Runs 100% locally.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import socket
import threading
import time
import webbrowser
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps

# Optional HEIC/HEIF support if user installs pillow-heif
try:
    import pillow_heif  # type: ignore

    pillow_heif.register_heif_opener()
    HEIF_ENABLED = True
except ImportError:
    HEIF_ENABLED = False

APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"

ALLOWED_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".bmp",
    ".tif",
    ".tiff",
    ".gif",
}
if HEIF_ENABLED:
    ALLOWED_EXTENSIONS.update({".heic", ".heif"})

# Standard page sizes in millimeters (width, height in portrait)
PAGE_SIZES_MM = {
    "a4": (210.0, 297.0),
    "letter": (215.9, 279.4),
    "legal": (215.9, 355.6),
}

MARGINS_MM = {
    "none": 0.0,
    "small": 10.0,
    "medium": 20.0,
}

QUALITY_PRESETS = {
    "original": {"dpi": 200, "max_dim": None, "jpeg_quality": 95},
    "balanced": {"dpi": 150, "max_dim": 2200, "jpeg_quality": 88},
    "compact": {"dpi": 110, "max_dim": 1500, "jpeg_quality": 78},
}

app = FastAPI(title="Image to PDF Studio", version="1.0.0")
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", (name or "").strip())
    cleaned = cleaned.strip(". ")
    if not cleaned:
        cleaned = "images_combined"
    if not cleaned.lower().endswith(".pdf"):
        cleaned += ".pdf"
    return cleaned


def mm_to_px(mm: float, dpi: int) -> int:
    return max(0, int(round((mm / 25.4) * dpi)))


def prepare_rgb_image(raw_bytes: bytes, rotate_deg: int = 0) -> Image.Image:
    """Load an image from bytes, apply EXIF orientation + user rotation, and flatten alpha onto white."""
    with Image.open(io.BytesIO(raw_bytes)) as opened:
        img = ImageOps.exif_transpose(opened)

        # Normalize rotation to 0, 90, 180, 270 clockwise
        deg = int(rotate_deg or 0) % 360
        if deg in (90, 180, 270):
            # Pillow's rotate is counter-clockwise; negate for clockwise
            img = img.rotate(-deg, expand=True)

        # Composite transparent images cleanly on a white background
        has_alpha = (
            img.mode in ("RGBA", "LA")
            or (img.mode == "P" and "transparency" in img.info)
        )
        if has_alpha:
            rgba = img.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.split()[3])
            return background

        if img.mode != "RGB":
            return img.convert("RGB")

        return img.copy()


def build_page_image(
    img: Image.Image,
    page_size: str,
    orientation: str,
    margin: str,
    quality: str,
) -> tuple[Image.Image, float]:
    """Format a single RGB image according to page size, orientation, margin, and quality settings."""
    preset = QUALITY_PRESETS.get(quality, QUALITY_PRESETS["balanced"])
    dpi = preset["dpi"]
    max_dim = preset["max_dim"]

    if page_size == "original" or page_size not in PAGE_SIZES_MM:
        work = img
        if max_dim and max(work.width, work.height) > max_dim:
            work = work.copy()
            work.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)

        # Optional proportional margin in original mode
        margin_pct = {"none": 0.0, "small": 0.03, "medium": 0.06}.get(margin, 0.0)
        if margin_pct > 0:
            pad = max(8, int(round(min(work.width, work.height) * margin_pct)))
            canvas = Image.new("RGB", (work.width + 2 * pad, work.height + 2 * pad), (255, 255, 255))
            canvas.paste(work, (pad, pad))
            work = canvas

        # Use 150 DPI default resolution metadata so pages display at natural size in viewers
        return work, float(dpi)

    # Standard paper size (A4 / Letter / Legal)
    w_mm, h_mm = PAGE_SIZES_MM[page_size]
    if orientation == "landscape":
        page_w_mm, page_h_mm = h_mm, w_mm
    elif orientation == "portrait":
        page_w_mm, page_h_mm = w_mm, h_mm
    else:
        # Auto: match image aspect ratio
        if img.width > img.height:
            page_w_mm, page_h_mm = h_mm, w_mm
        else:
            page_w_mm, page_h_mm = w_mm, h_mm

    page_w_px = mm_to_px(page_w_mm, dpi)
    page_h_px = mm_to_px(page_h_mm, dpi)
    margin_px = mm_to_px(MARGINS_MM.get(margin, 0.0), dpi)

    avail_w = max(1, page_w_px - 2 * margin_px)
    avail_h = max(1, page_h_px - 2 * margin_px)

    scale = min(avail_w / img.width, avail_h / img.height)
    new_w = max(1, int(round(img.width * scale)))
    new_h = max(1, int(round(img.height * scale)))

    resized = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (page_w_px, page_h_px), (255, 255, 255))
    offset_x = (page_w_px - new_w) // 2
    offset_y = (page_h_px - new_h) // 2
    canvas.paste(resized, (offset_x, offset_y))

    return canvas, float(dpi)


def convert_images_to_pdf_bytes(
    image_items: List[tuple[bytes, int]],
    page_size: str = "original",
    orientation: str = "auto",
    margin: str = "none",
    quality: str = "original",
) -> bytes:
    """Convert ordered list of (raw_bytes, rotate_deg) into a multi-page PDF byte buffer."""
    if not image_items:
        raise ValueError("No images provided.")

    pages: List[Image.Image] = []
    target_dpi = 150.0

    for idx, (raw_bytes, rotate_deg) in enumerate(image_items):
        try:
            rgb_img = prepare_rgb_image(raw_bytes, rotate_deg=rotate_deg)
        except Exception as exc:
            raise ValueError(f"Could not read image #{idx + 1}: {exc}") from exc

        page_img, dpi = build_page_image(
            rgb_img,
            page_size=page_size,
            orientation=orientation,
            margin=margin,
            quality=quality,
        )
        target_dpi = dpi
        pages.append(page_img)

    out_buf = io.BytesIO()
    first_page, *rest_pages = pages
    first_page.save(
        out_buf,
        format="PDF",
        save_all=True,
        append_images=rest_pages,
        resolution=target_dpi,
    )
    return out_buf.getvalue()


@app.get("/", response_class=HTMLResponse)
async def index():
    index_file = STATIC_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=500, detail="index.html not found in static/")
    return FileResponse(index_file)


@app.get("/api/health")
async def health():
    return JSONResponse(
        {
            "status": "ok",
            "version": "1.0.0",
            "heif_enabled": HEIF_ENABLED,
            "supported_extensions": sorted(ALLOWED_EXTENSIONS),
        }
    )


@app.post("/api/convert")
async def api_convert(
    files: List[UploadFile] = File(...),
    metadata: str = Form("[]"),
    page_size: str = Form("original"),
    orientation: str = Form("auto"),
    margin: str = Form("none"),
    quality: str = Form("original"),
    filename: str = Form("images_combined.pdf"),
):
    if not files:
        raise HTTPException(status_code=400, detail="Please upload at least one image.")

    try:
        meta_list = json.loads(metadata) if metadata else []
        if not isinstance(meta_list, list):
            meta_list = []
    except json.JSONDecodeError:
        meta_list = []

    image_items: List[tuple[bytes, int]] = []
    for i, upload in enumerate(files):
        raw = await upload.read()
        if not raw:
            raise HTTPException(
                status_code=400,
                detail=f"File '{upload.filename or f'image_{i+1}'}' is empty.",
            )
        rotate_deg = 0
        if i < len(meta_list) and isinstance(meta_list[i], dict):
            rotate_deg = int(meta_list[i].get("rotate", 0) or 0)
        image_items.append((raw, rotate_deg))

    try:
        pdf_bytes = convert_images_to_pdf_bytes(
            image_items=image_items,
            page_size=page_size.lower(),
            orientation=orientation.lower(),
            margin=margin.lower(),
            quality=quality.lower(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Conversion failed: {exc}") from exc

    safe_name = sanitize_filename(filename)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{safe_name}"',
            "X-Page-Count": str(len(image_items)),
        },
    )


def find_free_port(preferred: int, host: str = "127.0.0.1") -> int:
    for port in range(preferred, preferred + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, port))
                return port
            except OSError:
                continue
    return preferred


def open_browser_later(url: str, delay: float = 1.2) -> None:
    def _worker():
        time.sleep(delay)
        try:
            webbrowser.open(url)
        except Exception:
            pass

    threading.Thread(target=_worker, daemon=True).start()


def main():
    import uvicorn

    parser = argparse.ArgumentParser(description="Run Image to PDF Studio locally.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("PORT", "8765")),
        help="Preferred port (default: 8765)",
    )
    parser.add_argument("--open", action="store_true", help="Open web browser automatically")
    args = parser.parse_args()

    port = find_free_port(args.port, args.host)
    url = f"http://{args.host}:{port}"
    print("=" * 56)
    print("  Image to PDF Studio — Local Web App")
    print(f"  Running at: {url}")
    print("  Press CTRL+C in this window to stop the server.")
    print("=" * 56)

    if args.open:
        open_browser_later(url)

    uvicorn.run(app, host=args.host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
