"""
preprocess_pdf.py
=================
Preprocesses a two-column exam paper PDF into ordered column images.

Pipeline per page:
  1. Render page to image at specified DPI
  2. Deskew  — detect and correct scan tilt (Hough line method)
  3. Detect gutter — find the column split x-coordinate using:
       Primary:  morphological vertical line detector (finds printed rule lines)
       Fallback: brightness-valley detector (works for open whitespace gutters)
  4. Split into left and right column images at the gutter
     (zero padding — we split exactly at the gutter with no inward crop)
  5. Save as:
       <out_dir>/<pdf_stem>/page_01_L.png
       <out_dir>/<pdf_stem>/page_01_R.png
       <out_dir>/<pdf_stem>/page_02_L.png  ...
  6. Produce <out_dir>/<pdf_stem>/column_arranged.pdf

Usage:
    python preprocess_pdf.py paper.pdf
    python preprocess_pdf.py paper.pdf --dpi 300 --output-dir ./processed
    python preprocess_pdf.py paper.pdf --no-deskew --debug

Dependencies:
    pip install pdf2image pillow opencv-python-headless numpy scipy img2pdf
    System: poppler-utils (pdftoppm) must be on PATH
"""

import argparse
import sys
from pathlib import Path

import cv2
import img2pdf
import numpy as np
from pdf2image import convert_from_path
from PIL import Image
from scipy.ndimage import uniform_filter1d
from scipy.signal import find_peaks


# ─────────────────────────────────────────────────────────────
# DESKEW
# ─────────────────────────────────────────────────────────────

def detect_skew_angle(gray: np.ndarray) -> float:
    """
    Detect page skew using Hough line detection on near-horizontal text lines.
    Returns correction angle in degrees (positive = clockwise tilt detected).
    Returns 0.0 if angle is negligible or detection is unreliable.
    """
    _, thresh = cv2.threshold(
        gray, 0, 255,
        cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU
    )
    edges = cv2.Canny(thresh, 50, 150, apertureSize=3)
    lines = cv2.HoughLines(edges, 1, np.pi / 180, threshold=150)

    if lines is None:
        return 0.0

    angles = []
    for line in lines:
        rho, theta = line[0]
        angle = np.degrees(theta) - 90   # convert to ±90° range
        if abs(angle) < 10:              # only near-horizontal text lines
            angles.append(angle)

    if len(angles) < 5:
        return 0.0

    median_angle = float(np.median(angles))
    return 0.0 if abs(median_angle) < 0.3 else median_angle


def deskew(img_rgb: np.ndarray, angle: float) -> np.ndarray:
    """
    Rotate image by -angle to correct skew. White background fill.
    Canvas is expanded so no content is clipped.
    """
    if angle == 0.0:
        return img_rgb

    h, w = img_rgb.shape[:2]
    centre = (w / 2, h / 2)
    M = cv2.getRotationMatrix2D(centre, angle, 1.0)

    cos_a = abs(M[0, 0])
    sin_a = abs(M[0, 1])
    new_w = int(h * sin_a + w * cos_a)
    new_h = int(h * cos_a + w * sin_a)
    M[0, 2] += (new_w - w) / 2
    M[1, 2] += (new_h - h) / 2

    return cv2.warpAffine(
        img_rgb, M, (new_w, new_h),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(255, 255, 255)
    )


# ─────────────────────────────────────────────────────────────
# GUTTER DETECTION
# ─────────────────────────────────────────────────────────────

def _detect_rule_line(gray: np.ndarray) -> int | None:
    """
    Detect a printed vertical rule line between columns using a morphological
    vertical line filter.

    A printed rule = a thin (~2-5px) near-continuous dark vertical line.
    We erode with a tall thin kernel — only structures dark for ≥ kernel_height
    survive. Multiple kernel heights are tried to handle varying line lengths.

    Returns absolute x coordinate if found, None otherwise.
    """
    h, w = gray.shape
    _, binary = cv2.threshold(
        gray, 0, 255,
        cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU
    )

    # Search in middle 40% only (avoid page margins)
    x1 = int(w * 0.30)
    x2 = int(w * 0.70)

    for pct in [0.08, 0.05, 0.12, 0.15]:
        kernel_h = int(h * pct)
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, kernel_h))
        vertical = cv2.erode(binary, kernel, iterations=1)

        mid_sum = vertical[:, x1:x2].sum(axis=0).astype(float)
        if mid_sum.max() == 0:
            continue

        peaks, _ = find_peaks(
            mid_sum,
            height=mid_sum.max() * 0.25,
            distance=20
        )
        if len(peaks) == 0:
            continue

        # Pick peak closest to horizontal centre of search region
        centre_rel = (x2 - x1) // 2
        best = peaks[np.argmin(np.abs(peaks - centre_rel))]
        return x1 + int(best)

    return None


def _detect_brightness_valley(gray: np.ndarray) -> int:
    """
    Detect the gutter as the brightest (least-dark) vertical strip in the
    centre third of the page.

    Works for open-gutter layouts where the two columns are separated by
    visible whitespace rather than a printed rule line.

    Returns absolute x coordinate.
    """
    h, w = gray.shape
    x1 = int(w * 0.30)
    x2 = int(w * 0.70)

    # Exclude top/bottom 10% to avoid headers, footers, page numbers
    roi = gray[int(h * 0.10): int(h * 0.90), x1:x2]

    dark = (roi < 128).astype(np.float32)
    col_density = dark.sum(axis=0)
    smoothed = uniform_filter1d(col_density, size=30)

    valley_rel = int(np.argmin(smoothed))
    return x1 + valley_rel


def detect_gutter(gray: np.ndarray, debug: bool = False) -> tuple[int, str]:
    """
    Detect the column gutter x-coordinate.

    Strategy:
      1. Try morphological vertical line detector (finds printed rule lines)
      2. Validate the result is within reasonable bounds (38%–62% of page width)
         — rules outside this range are diagram/table lines, not column gutters
      3. Fall back to brightness-valley detector (open whitespace gutters)

    Returns (gutter_x, method_name).
    """
    h, w = gray.shape

    # Tighter sanity bounds — column gutters are always close to centre
    x_lo = int(w * 0.42)
    x_hi = int(w * 0.56)

    rule_x = _detect_rule_line(gray)

    if rule_x is not None and x_lo <= rule_x <= x_hi:
        if debug:
            print(f"      gutter method: rule_line at x={rule_x}")
        return rule_x, "rule_line"
    elif rule_x is not None and debug:
        print(f"      rule_line x={rule_x} outside bounds [{x_lo},{x_hi}] — discarded")

    valley_x = _detect_brightness_valley(gray)
    if debug:
        print(f"      gutter method: brightness_valley at x={valley_x}")
    return valley_x, "brightness_valley"


# ─────────────────────────────────────────────────────────────
# COLUMN SPLIT
# ─────────────────────────────────────────────────────────────

def split_columns(img_rgb: np.ndarray, gutter_x: int) -> tuple[np.ndarray, np.ndarray]:
    """
    Split image into left and right column images at gutter_x.

    Split logic:
    - Left  col: columns 0 … gutter_x + OVERLAP
    - Right col: columns gutter_x - OVERLAP … end

    OVERLAP = 3px. A tiny overlap ensures neither side loses content when
    the gutter is a printed rule line (~3px wide). For open-gutter pages the
    3px overlap is harmless whitespace. The rule line itself on one or both
    sides does not affect OCR quality.
    """
    OVERLAP = 3
    h, w = img_rgb.shape[:2]

    left_end   = min(w, gutter_x + OVERLAP)
    right_start = max(0, gutter_x - OVERLAP)

    return img_rgb[:, :left_end, :], img_rgb[:, right_start:, :]


# ─────────────────────────────────────────────────────────────
# MAIN PIPELINE
# ─────────────────────────────────────────────────────────────

def process_pdf(
    pdf_path: str,
    dpi: int = 300,
    do_deskew: bool = True,
    output_dir: str | None = None,
    column_arranged_path: str | None = None,
    debug: bool = False,
) -> None:

    pdf_path = Path(pdf_path)
    if not pdf_path.exists():
        print(f"ERROR: File not found: {pdf_path}")
        sys.exit(1)

    # Resolve output directory
    if output_dir:
        out_dir = Path(output_dir) / pdf_path.stem
    else:
        try:
            test = pdf_path.parent / ".write_test"
            test.touch()
            test.unlink()
            out_dir = pdf_path.parent / pdf_path.stem
        except OSError:
            out_dir = Path.cwd() / pdf_path.stem

    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"Output  : {out_dir}")
    print(f"DPI     : {dpi}")
    print(f"Deskew  : {'yes' if do_deskew else 'no'}")

    # ── Render ──────────────────────────────────────────────
    print(f"\nRendering PDF at {dpi} DPI ...")
    pages = convert_from_path(str(pdf_path), dpi=dpi)
    print(f"  {len(pages)} pages rendered.")

    column_image_paths: list[Path] = []

    for page_idx, pil_page in enumerate(pages):
        page_num = page_idx + 1
        img  = np.array(pil_page)
        gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)

        # ── Deskew ──────────────────────────────────────────
        if do_deskew:
            angle = detect_skew_angle(gray)
            if abs(angle) >= 0.3:
                print(f"  Page {page_num:2d}: deskew {angle:+.1f}°", end="")
                img  = deskew(img, angle)
                gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
            else:
                print(f"  Page {page_num:2d}: skew {angle:+.1f}° — skip", end="")
        else:
            print(f"  Page {page_num:2d}:", end="")

        # ── Detect gutter ───────────────────────────────────
        gutter_x, method = detect_gutter(gray, debug=debug)
        h, w = gray.shape
        print(f"  |  gutter x={gutter_x} ({gutter_x/w*100:.1f}%)  [{method}]")

        # ── Split ────────────────────────────────────────────
        left_img, right_img = split_columns(img, gutter_x)

        # ── Save ─────────────────────────────────────────────
        for side, col_img in [("L", left_img), ("R", right_img)]:
            out_path = out_dir / f"page_{page_num:02d}_{side}.png"
            Image.fromarray(col_img).save(str(out_path), dpi=(dpi, dpi))
            column_image_paths.append(out_path)
            if debug:
                print(f"    Saved {out_path.name}  "
                      f"({col_img.shape[1]}×{col_img.shape[0]}px)")

    # ── column_arranged.pdf ─────────────────────────────────
    # Use explicit output path if provided, otherwise default inside work dir
    if column_arranged_path:
        arranged_pdf = Path(column_arranged_path)
        arranged_pdf.parent.mkdir(parents=True, exist_ok=True)
    else:
        arranged_pdf = out_dir / "column_arranged.pdf"

    print(f"\nBuilding {arranged_pdf.name} ({len(column_image_paths)} images) ...")
    with open(str(arranged_pdf), "wb") as f:
        f.write(img2pdf.convert([str(p) for p in column_image_paths]))

    print(f"  Saved : {arranged_pdf}")
    print(f"\n✅  Done.  {len(column_image_paths)} column images  →  {arranged_pdf.name}")


# ─────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Preprocess a two-column exam PDF into ordered column images."
    )
    parser.add_argument("pdf", help="Path to the input PDF file")
    parser.add_argument(
        "--dpi", type=int, default=300,
        help="Render resolution in DPI (default: 300, recommended for OCR)"
    )
    parser.add_argument(
        "--output-dir", default=None,
        help="Parent directory for output folder (default: same directory as PDF)"
    )
    parser.add_argument(
        "--no-deskew", action="store_true",
        help="Skip deskew correction"
    )
    parser.add_argument(
        "--debug", action="store_true",
        help="Print extra detail and save debug images"
    )
    args = parser.parse_args()

    process_pdf(
        pdf_path=args.pdf,
        dpi=args.dpi,
        do_deskew=not args.no_deskew,
        output_dir=args.output_dir,
        debug=args.debug,
    )
