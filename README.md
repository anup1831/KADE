# KADE

Kiditors AI Development Environment.

Phase 1 is **Image Studio**: a lightweight macOS desktop workflow for Nikon D3400 RAW/JPEG batches, background replacement, review queues and multi-channel exports.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python run.py
```

Optional automatic background removal:

```bash
pip install "rembg[cpu]"
```

## Workflow

1. Launch `python run.py`.
2. Choose an input folder containing NEF/JPEG/PNG/TIFF/WebP files.
3. Choose a Kiditors background if desired.
4. Enable **Remove original background automatically** when `rembg` is installed.
5. Scan, then Process batch.
6. Review outputs in Processed / Review.
7. Copy approved images into `data/work/approved`.
8. Export Approved for website, Instagram, Facebook and marketplace.

Originals are never overwritten.
