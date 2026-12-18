"""
Image to PDF Studio — Local FastAPI Web Application (v1.1)
Converts multiple images to a single PDF as-is (no OCR) with interactive:
  - Drag-and-drop page ordering
  - 4-corner perspective correction (makes angled book photos squarish)
  - Fine angular shift / straightening (-45° to +45°) & 90° rotation
  - Rectangular cropping & uniform book-page width alignment
Runs 100% locally with zero external dependencies beyond FastAPI/Uvicorn/Pillow.
"""

from __future__ import annotations

import argparse
import io
import json
import math
import os
import re
import socket
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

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

app = FastAPI(title="Image to PDF Studio", version="1.1.0")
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


def clamp01(val: float) -> float:
    return max(0.0, min(1.0, float(val)))


def solve_linear_system_8x8(matrix: List[List[float]], rhs: List[float]) -> List[float]:
    """Pure-Python Gaussian elimination with partial pivoting for an 8x8 linear system."""
    n = len(rhs)
    aug = [row[:] + [rhs[i]] for i, row in enumerate(matrix)]

    for col in range(n):
        pivot_row = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[pivot_row][col]) < 1e-12:
            raise ValueError("Perspective corners are degenerate (collinear or overlapping).")
        if pivot_row != col:
            aug[col], aug[pivot_row] = aug[pivot_row], aug[col]

        pivot = aug[col][col]
        for j in range(col, n + 1):
            aug[col][j] /= pivot

        for r in range(n):
            if r != col:
                factor = aug[r][col]
                if factor != 0.0:
                    for j in range(col, n + 1):
                        aug[r][j] -= factor * aug[col][j]

    return [aug[i][n] for i in range(n)]


def find_perspective_coeffs(
    dst_pts: Sequence[Tuple[float, float]],
    src_pts: Sequence[Tuple[float, float]],
) -> Tuple[float, ...]:
    """
    Compute 8 perspective transform coefficients for Pillow's Image.Transform.PERSPECTIVE.
    Maps each destination pixel (x, y) to its source coordinate (X, Y).
    """
    matrix: List[List[float]] = []
    rhs: List[float] = []
    for (x, y), (X, Y) in zip(dst_pts, src_pts):
        matrix.append([x, y, 1.0, 0.0, 0.0, 0.0, -x * X, -y * X])
        rhs.append(X)
        matrix.append([0.0, 0.0, 0.0, x, y, 1.0, -x * Y, -y * Y])
        rhs.append(Y)
    return tuple(solve_linear_system_8x8(matrix, rhs))


def is_convex_quad(pts: Sequence[Tuple[float, float]]) -> bool:
    """Return True iff the 4 ordered points form a strictly convex non-degenerate quad."""
    if len(pts) != 4:
        return False

    def cross(o: Tuple[float, float], a: Tuple[float, float], b: Tuple[float, float]) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    signs = []
    for i in range(4):
        c = cross(pts[i], pts[(i + 1) % 4], pts[(i + 2) % 4])
        if abs(c) < 1e-2:
            return False
        signs.append(c > 0)
    return len(set(signs)) == 1


def is_full_quad(quad: Sequence[Sequence[float]], tol: float = 0.002) -> bool:
    if len(quad) != 4:
        return True
    defaults = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
    return all(
        abs(float(p[0]) - d[0]) <= tol and abs(float(p[1]) - d[1]) <= tol
        for p, d in zip(quad, defaults)
    )


def apply_perspective_warp(img: Image.Image, quad_norm: Sequence[Sequence[float]]) -> Image.Image:
    """Warp a quadrilateral region [TL, TR, BR, BL] (normalized 0..1) into a squarish rectangle."""
    if len(quad_norm) != 4 or is_full_quad(quad_norm):
        return img

    w, h = img.size
    src_pts = [(clamp01(p[0]) * w, clamp01(p[1]) * h) for p in quad_norm]

    if not is_convex_quad(src_pts):
        raise ValueError(
            "The 4 perspective corners cannot cross each other. Please drag them onto the 4 page corners."
        )

    tl, tr, br, bl = src_pts
    top_w = math.hypot(tr[0] - tl[0], tr[1] - tl[1])
    bot_w = math.hypot(br[0] - bl[0], br[1] - bl[1])
    left_h = math.hypot(bl[0] - tl[0], bl[1] - tl[1])
    right_h = math.hypot(br[0] - tr[0], br[1] - tr[1])

    out_w = max(24, int(round(max(top_w, bot_w))))
    out_h = max(24, int(round(max(left_h, right_h))))

    dst_pts = [
        (0.0, 0.0),
        (float(out_w), 0.0),
        (float(out_w), float(out_h)),
        (0.0, float(out_h)),
    ]
    coeffs = find_perspective_coeffs(dst_pts, src_pts)
    return img.transform(
        (out_w, out_h),
        Image.Transform.PERSPECTIVE,
        coeffs,
        resample=Image.Resampling.BICUBIC,
        fillcolor=(255, 255, 255),
    )


def apply_rect_crop(img: Image.Image, crop: Dict[str, Any]) -> Image.Image:
    """Crop an RGB image using normalized rectangle {x, y, w, h} in [0..1]."""
    w, h = img.size
    x = clamp01(crop.get("x", 0.0))
    y = clamp01(crop.get("y", 0.0))
    cw = clamp01(crop.get("w", 1.0))
    ch = clamp01(crop.get("h", 1.0))

    if x <= 0.002 and y <= 0.002 and cw >= 0.996 and ch >= 0.996:
        return img

    left = int(round(x * w))
    top = int(round(y * h))
    right = int(round(min(1.0, x + cw) * w))
    bottom = int(round(min(1.0, y + ch) * h))

    if right - left < 16 or bottom - top < 16:
        raise ValueError("Crop area is too small. Please drag a larger crop region.")

    return img.crop((left, top, right, bottom))


def prepare_rgb_image(
    raw_bytes: bytes,
    rotate_deg: int = 0,
    angle: float = 0.0,
    crop_mode: str = "none",
    quad: Optional[Sequence[Sequence[float]]] = None,
    crop: Optional[Dict[str, Any]] = None,
    pre_max_dim: Optional[int] = None,
) -> Image.Image:
    """
    Load image bytes and apply the deterministic edit pipeline:
      1. EXIF orientation transpose + flatten alpha to white RGB
      2. Optional pre-downscale (used only for fast interactive preview)
      3. 90° clockwise step rotation
      4. Fine angular tilt (-45° to +45° clockwise, white background fill)
      5. 4-corner perspective warp OR rectangular crop
    """
    with Image.open(io.BytesIO(raw_bytes)) as opened:
        img = ImageOps.exif_transpose(opened)

        has_alpha = (
            img.mode in ("RGBA", "LA")
            or (img.mode == "P" and "transparency" in img.info)
        )
        if has_alpha:
            rgba = img.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[3])
            work = bg
        elif img.mode != "RGB":
            work = img.convert("RGB")
        else:
            work = img.copy()

    if pre_max_dim and max(work.width, work.height) > pre_max_dim:
        work.thumbnail((pre_max_dim, pre_max_dim), Image.Resampling.LANCZOS)

    # Base 90-degree clockwise rotation
    deg90 = int(rotate_deg or 0) % 360
    if deg90 in (90, 180, 270):
        work = work.rotate(-deg90, expand=True)

    # Fine angular shift (positive = clockwise, matching canvas preview)
    fine_angle = max(-45.0, min(45.0, float(angle or 0.0)))
    if abs(fine_angle) >= 0.05:
        work = work.rotate(
            -fine_angle,
            resample=Image.Resampling.BICUBIC,
            expand=True,
            fillcolor=(255, 255, 255),
        )

    # Perspective warp or rectangular crop
    mode = (crop_mode or "none").lower()
    if mode == "perspective" and quad:
        work = apply_perspective_warp(work, quad)
    elif mode == "rect" and isinstance(crop, dict):
        work = apply_rect_crop(work, crop)

    return work


def build_page_image(
    img: Image.Image,
    page_size: str,
    orientation: str,
    margin: str,
    quality: str,
) -> Tuple[Image.Image, float]:
    """Format a single RGB image according to page size, orientation, margin, and quality settings."""
    preset = QUALITY_PRESETS.get(quality, QUALITY_PRESETS["balanced"])
    dpi = preset["dpi"]
    max_dim = preset["max_dim"]

    if page_size == "uniform":
        # Uniform page width (210 mm = A4 width) while keeping each page's natural aspect ratio.
        # Great for cropped book pages so left/right edges align cleanly across all pages!
        target_w_px = mm_to_px(210.0, dpi)
        margin_px = mm_to_px(MARGINS_MM.get(margin, 0.0), dpi)
        avail_w = max(64, target_w_px - 2 * margin_px)

        scale = avail_w / img.width
        new_w = avail_w
        new_h = max(32, int(round(img.height * scale)))

        if max_dim and max(new_w, new_h) > max_dim:
            down = max_dim / max(new_w, new_h)
            new_w = max(32, int(round(new_w * down)))
            new_h = max(32, int(round(new_h * down)))
            margin_px = int(round(margin_px * down))

        resized = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
        if margin_px > 0:
            canvas = Image.new(
                "RGB",
                (new_w + 2 * margin_px, new_h + 2 * margin_px),
                (255, 255, 255),
            )
            canvas.paste(resized, (margin_px, margin_px))
            return canvas, float(dpi)
        return resized, float(dpi)

    if page_size == "original" or page_size not in PAGE_SIZES_MM:
        work = img
        if max_dim and max(work.width, work.height) > max_dim:
            work = work.copy()
            work.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)

        margin_pct = {"none": 0.0, "small": 0.03, "medium": 0.06}.get(margin, 0.0)
        if margin_pct > 0:
            pad = max(8, int(round(min(work.width, work.height) * margin_pct)))
            canvas = Image.new(
                "RGB",
                (work.width + 2 * pad, work.height + 2 * pad),
                (255, 255, 255),
            )
            canvas.paste(work, (pad, pad))
            work = canvas

        return work, float(dpi)

    # Standard paper size (A4 / Letter / Legal)
    w_mm, h_mm = PAGE_SIZES_MM[page_size]
    if orientation == "landscape":
        page_w_mm, page_h_mm = h_mm, w_mm
    elif orientation == "portrait":
        page_w_mm, page_h_mm = w_mm, h_mm
    else:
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
    image_items: List[Tuple[bytes, Dict[str, Any]]],
    page_size: str = "original",
    orientation: str = "auto",
    margin: str = "none",
    quality: str = "original",
) -> bytes:
    """Convert ordered list of (raw_bytes, edit_dict) into a multi-page PDF byte buffer."""
    if not image_items:
        raise ValueError("No images provided.")

    pages: List[Image.Image] = []
    target_dpi = 150.0

    for idx, (raw_bytes, edits) in enumerate(image_items):
        meta = edits if isinstance(edits, dict) else {}
        try:
            rgb_img = prepare_rgb_image(
                raw_bytes,
                rotate_deg=int(meta.get("rotate", 0) or 0),
                angle=float(meta.get("angle", 0.0) or 0.0),
                crop_mode=str(meta.get("crop_mode", "none") or "none"),
                quad=meta.get("quad"),
                crop=meta.get("crop"),
            )
        except Exception as exc:
            raise ValueError(f"Page #{idx + 1}: {exc}") from exc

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
            "version": "1.1.0",
            "heif_enabled": HEIF_ENABLED,
            "supported_extensions": sorted(ALLOWED_EXTENSIONS),
        }
    )


@app.post("/api/preview")
async def api_preview(
    file: UploadFile = File(...),
    edits: str = Form("{}"),
    max_dim: int = Form(1100),
):
    """Render a fast preview JPEG of the aligned/cropped/perspective-warped page."""
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Empty image uploaded.")

    try:
        meta = json.loads(edits) if edits else {}
        if not isinstance(meta, dict):
            meta = {}
    except json.JSONDecodeError:
        meta = {}

    clamped_max = max(240, min(2000, int(max_dim or 1100)))
    try:
        rendered = prepare_rgb_image(
            raw,
            rotate_deg=int(meta.get("rotate", 0) or 0),
            angle=float(meta.get("angle", 0.0) or 0.0),
            crop_mode=str(meta.get("crop_mode", "none") or "none"),
            quad=meta.get("quad"),
            crop=meta.get("crop"),
            pre_max_dim=min(1800, max(clamped_max, 1400)),
        )
        if max(rendered.width, rendered.height) > clamped_max:
            rendered.thumbnail((clamped_max, clamped_max), Image.Resampling.LANCZOS)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Preview failed: {exc}") from exc

    buf = io.BytesIO()
    rendered.save(buf, format="JPEG", quality=86)
    return Response(
        content=buf.getvalue(),
        media_type="image/jpeg",
        headers={
            "X-Preview-Width": str(rendered.width),
            "X-Preview-Height": str(rendered.height),
        },
    )


@app.post("/api/convert")
async def api_convert(
    files: List[UploadFile] = File(...),
    metadata: str = Form("[]"),
    page_size: str = Form("uniform"),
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

    image_items: List[Tuple[bytes, Dict[str, Any]]] = []
    for i, upload in enumerate(files):
        raw = await upload.read()
        if not raw:
            raise HTTPException(
                status_code=400,
                detail=f"File '{upload.filename or f'image_{i+1}'}' is empty.",
            )
        edits = meta_list[i] if (i < len(meta_list) and isinstance(meta_list[i], dict)) else {}
        image_items.append((raw, edits))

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
    print("  Image to PDF Studio v1.1 — Local Web App")
    print(f"  Running at: {url}")
    print("  Press CTRL+C in this window to stop the server.")
    print("=" * 56)

    if args.open:
        open_browser_later(url)

    uvicorn.run(app, host=args.host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
