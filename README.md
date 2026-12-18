# Image to PDF Studio (Local Desktop Web App)

A lightweight, offline-first local web tool to combine multiple images into a single PDF **as-is** (no OCR / text analysis in v1).

## Features (v1)
- **100% Local & Private**: Runs entirely on your PC (`127.0.0.1`), with no cloud uploads or external CDN dependencies.
- **Drag-and-Drop Page Ordering**: Reorder image cards by dragging thumbnails, using the `←` / `→` buttons, or quick-sorting (A→Z, Z→A, Reverse).
- **Per-Image Controls**: Rotate individual images (90° increments), rotate all, click any thumbnail for a full-size preview, or remove pages.
- **Flexible Page Layouts**:
  - **Original (Fit to Image)** — keeps each page matched to the image's natural aspect ratio (true as-is conversion).
  - **A4 / US Letter / US Legal** — with Auto, Portrait, or Landscape orientation and optional margins.
- **Resolution Presets**: Original / High Quality, Balanced, or Compact for smaller PDFs.
- **EXIF Auto-Orientation & Transparency Handling**: Smartphone photos stay upright and transparent PNGs are flattened cleanly onto white pages.

## Quick Start (Windows)
1. Extract the ZIP folder anywhere on your PC.
2. Double-click **`run.bat`**.
3. On the first launch, it creates a local `.venv` and installs `fastapi`, `uvicorn`, `python-multipart`, and `Pillow`.
4. Your browser opens automatically at `http://127.0.0.1:8765`.

## Quick Start (macOS / Linux)
```bash
chmod +x run.sh
./run.sh
```

## Optional: iPhone HEIC Support
If you want to drop `.heic` / `.heif` images directly, activate `.venv` and run:
```bash
pip install pillow-heif
```
The app automatically detects `pillow-heif` on startup.

## Folder Structure
```text
img2pdf-web/
├── app.py              # FastAPI server & Pillow image-to-PDF engine
├── static/
│   └── index.html      # Self-contained offline frontend UI
├── requirements.txt    # Python dependencies
├── run.bat             # One-click Windows launcher
├── run.sh              # macOS / Linux launcher
└── README.md
```
