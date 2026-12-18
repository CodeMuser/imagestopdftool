# Image to PDF Studio v1.1 (Local Desktop Web App)

A lightweight, offline-first local web app to align, straighten, crop, reorder, and combine images (such as photographed book pages) into a single clean PDF **as-is** (no OCR).

## What's New in v1.1
- **4-Corner Perspective Correction ("Squarish Book Fix")**: Drag the 4 independent corner handles (`TL`, `TR`, `BR`, `BL`) or side bars onto angled book page edges. A live 2.6x zoom loupe appears while dragging so you can place corners accurately, and the backend warps the page into a flat, squarish rectangle.
- **Fine Angular Shift (Straighten)**: Smooth `-45°` to `+45°` tilt slider (`0.1°` precision) with `-2° / -0.5° / 0° / +0.5° / +2°` nudge buttons, 90° left/right rotation, and an alignment grid overlay.
- **Rectangle Crop Mode**: Switch seamlessly between 4-Corner Perspective and standard Rectangular Crop.
- **Fast Book Workflow**:
  - **Auto-Detect Page Edges** button for quick starting corners on contrasting backgrounds.
  - **Preview Squarish Result** button inside the editor to inspect the exact flattened output before saving.
  - **Prev / Next Page** navigation right inside the editor modal (auto-saves and updates card thumbnails).
  - **Apply to All Pages** for batches photographed from a fixed stand/tripod.
- **Uniform Width Page Size**: Aligns all cropped book pages to the same page width (210 mm) so left and right edges line up cleanly when scrolling through the PDF.

## Quick Start (Windows)
1. Extract the ZIP folder anywhere on your PC (or replace `app.py` and `static/index.html` in your existing folder — **no new Python packages are required**).
2. Double-click **`run.bat`**.
3. Your browser opens automatically at `http://127.0.0.1:8765`.

## Quick Start (macOS / Linux)
```bash
chmod +x run.sh
./run.sh
```
