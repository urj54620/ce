"""
preprocess_3col_pdf.py
======================
Preprocesses a three-column exam paper PDF (e.g. DSSSB Stenographer,
Kiran solved papers) into ordered column images and produces a
column_arranged.pdf readable by Document AI.

Pipeline per page:
  1. Render page to image at specified DPI
  2. Deskew  — detect and correct scan tilt (Hough line method)
  3. Detect header/footer — auto-detect or use fixed crop percentages
  4. Detect TWO gutters — find left (~33%) and right (~67%) column boundaries:
       Primary:  morphological vertical rule line detector
       Fallback: brightness-valley detector (per half of page)
  5. Split into LEFT / MIDDLE / RIGHT column images
  6. Save as:
       <out_dir>/page_01_L.png, page_01_M.png, page_01_R.png
       <out_dir>/page_02_L.png, ...
  7. Produce <out_dir>/column_arranged.pdf

The output PDF contains pages in the order:
  page1_L → page1_M → page1_R → page2_L → page2_M → page2_R → ...
so that Document AI reads them as a continuous left-to-right flow.

Usage:
    python preprocess_3col_pdf.py paper.pdf
    python preprocess_3col_pdf.py paper.pdf --dpi 300 --output-dir ./processed
    python preprocess_3col_pdf.py paper.pdf --no-deskew
    python preprocess_3col_pdf.py paper.pdf --header-crop 5 --footer-crop 3
    python preprocess_3col_pdf.py paper.pdf --debug

Batch (all PDFs in a folder):
    python preprocess_3col_pdf.py --batch "D:/folder/with/pdfs"
    python preprocess_3col_pdf.py --batch "D:/folder" --skip-existing

Dependencies:
    pip install pdf2image pillow opencv-python-headless numpy scipy img2pdf pypdf
    System: poppler-utils must be on PATH
"""

import argparse
import sys
import time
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
    _, thresh = cv2.threshold(
        gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    edges = cv2.Canny(thresh, 50, 150, apertureSize=3)
    lines = cv2.HoughLines(edges, 1, np.pi / 180, threshold=150)
    if lines is None:
        return 0.0
    angles = []
    for line in lines:
        rho, theta = line[0]
        angle = np.degrees(theta) - 90
        if abs(angle) < 10:
            angles.append(angle)
    if len(angles) < 5:
        return 0.0
    m = float(np.median(angles))
    return 0.0 if abs(m) < 0.3 else m


def deskew(img_rgb: np.ndarray, angle: float) -> np.ndarray:
    if angle == 0.0:
        return img_rgb
    h, w = img_rgb.shape[:2]
    M = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    cos_a, sin_a = abs(M[0, 0]), abs(M[0, 1])
    nw = int(h * sin_a + w * cos_a)
    nh = int(h * cos_a + w * sin_a)
    M[0, 2] += (nw - w) / 2
    M[1, 2] += (nh - h) / 2
    return cv2.warpAffine(img_rgb, M, (nw, nh),
                          flags=cv2.INTER_LINEAR,
                          borderMode=cv2.BORDER_CONSTANT,
                          borderValue=(255, 255, 255))


# ─────────────────────────────────────────────────────────────
# HEADER / FOOTER CROP
# ─────────────────────────────────────────────────────────────

def crop_header_footer(img_rgb: np.ndarray,
                       header_pct: float,
                       footer_pct: float) -> np.ndarray:
    """Crop top (header) and bottom (footer) by percentage of page height."""
    if header_pct <= 0 and footer_pct <= 0:
        return img_rgb
    h = img_rgb.shape[0]
    top    = int(h * header_pct / 100.0)
    bottom = int(h * (1.0 - footer_pct / 100.0))
    return img_rgb[top:bottom, :, :]


# ─────────────────────────────────────────────────────────────
# 3-COLUMN GUTTER DETECTION
# ─────────────────────────────────────────────────────────────

def _detect_rule_lines_3col(gray: np.ndarray) -> tuple[int | None, int | None]:
    """
    Detect two printed vertical rule lines for a 3-column layout.

    Robustness approach:
    - Wide search window: left gutter 18%–48%, right gutter 52%–82%
      This handles scans where gutters drift up to ±10% from ideal thirds
    - Multiple kernel heights tried (5%–20% of page height)
    - Vertical band sampling: measure gutter in 3 horizontal bands and
      take the median x position — handles tilted/warped scans where the
      rule line is not perfectly vertical
    - Minimum column width check: each column must be at least 20% of
      page width, gutters must be at least 15% apart

    Returns (left_x, right_x) or (None, None) if not confidently found.
    """
    h, w = gray.shape
    _, binary = cv2.threshold(
        gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)

    # Wide search bounds — handles significant page-to-page variation
    L_LO, L_HI = 0.18, 0.48   # left gutter can be anywhere in 18–48%
    R_LO, R_HI = 0.52, 0.82   # right gutter can be anywhere in 52–82%

    for pct in [0.08, 0.05, 0.10, 0.12, 0.15, 0.20]:
        kh = int(h * pct)
        kernel   = cv2.getStructuringElement(cv2.MORPH_RECT, (2, kh))
        vertical = cv2.erode(binary, kernel, iterations=1)
        col_sum  = vertical.sum(axis=0).astype(float)

        # Zero out page borders
        col_sum[:int(w * 0.08)] = 0
        col_sum[int(w * 0.92):] = 0

        if col_sum.max() == 0:
            continue

        peaks, _ = find_peaks(
            col_sum,
            height=col_sum.max() * 0.15,   # lower threshold for faint lines
            distance=int(w * 0.12)          # minimum 12% apart
        )

        # Separate into left-side and right-side candidates
        left_candidates  = [p for p in peaks
                            if int(w * L_LO) <= p <= int(w * L_HI)]
        right_candidates = [p for p in peaks
                            if int(w * R_LO) <= p <= int(w * R_HI)]

        if not left_candidates or not right_candidates:
            continue

        # Pick strongest peak in each zone (most continuous rule line)
        left_x  = max(left_candidates,  key=lambda p: col_sum[p])
        right_x = max(right_candidates, key=lambda p: col_sum[p])

        # Sanity: columns must each be at least 20% of page width
        col1_w = left_x
        col2_w = right_x - left_x
        col3_w = w - right_x
        if (col1_w < w * 0.20 or col2_w < w * 0.15 or col3_w < w * 0.20):
            continue

        # Vertical band sampling: re-measure x in 3 horizontal bands
        # to get a stable position even on tilted scans
        band_lxs, band_rxs = [], []
        for band_start_pct in [0.10, 0.35, 0.60]:
            y1 = int(h * band_start_pct)
            y2 = int(h * (band_start_pct + 0.25))
            band_sum = vertical[y1:y2, :].sum(axis=0).astype(float)
            band_sum[:int(w * 0.08)] = 0
            band_sum[int(w * 0.92):] = 0
            if band_sum.max() == 0:
                continue
            bpeaks, _ = find_peaks(band_sum,
                                   height=band_sum.max() * 0.15,
                                   distance=int(w * 0.12))
            blc = [p for p in bpeaks if int(w*L_LO) <= p <= int(w*L_HI)]
            brc = [p for p in bpeaks if int(w*R_LO) <= p <= int(w*R_HI)]
            if blc: band_lxs.append(max(blc, key=lambda p: band_sum[p]))
            if brc: band_rxs.append(max(brc, key=lambda p: band_sum[p]))

        # Use median of band measurements if we got enough
        if len(band_lxs) >= 2:
            left_x  = int(np.median(band_lxs))
        if len(band_rxs) >= 2:
            right_x = int(np.median(band_rxs))

        return left_x, right_x

    return None, None


def _detect_brightness_valleys_3col(gray: np.ndarray) -> tuple[int, int]:
    """
    Fallback: find column gutters as brightness valleys (least-dense vertical
    strips) in the left and right halves of the page.

    Uses a wide search window (18%–48% for left, 52%–82% for right) and
    multi-scale smoothing to find the whitespace gutter robustly even when
    gutters drift from ideal 33%/67% positions.
    """
    h, w = gray.shape
    # Use middle 80% of page height to avoid headers/footers
    roi  = gray[int(h * 0.10): int(h * 0.90), :]
    dark = (roi < 128).astype(np.float32)
    col_density = dark.sum(axis=0)

    # Two smoothing passes: coarse to find approximate zone, fine to refine
    coarse   = uniform_filter1d(col_density, size=int(w * 0.04))
    smoothed = uniform_filter1d(col_density, size=int(w * 0.015))

    # Left gutter: global minimum in 18–48%
    lx1, lx2 = int(w * 0.18), int(w * 0.48)
    left_x    = lx1 + int(np.argmin(coarse[lx1:lx2]))
    # Refine within ±3% using fine smoothing
    rl1 = max(lx1, left_x  - int(w * 0.03))
    rl2 = min(lx2, left_x  + int(w * 0.03))
    left_x = rl1 + int(np.argmin(smoothed[rl1:rl2]))

    # Right gutter: global minimum in 52–82%
    rx1, rx2 = int(w * 0.52), int(w * 0.82)
    right_x   = rx1 + int(np.argmin(coarse[rx1:rx2]))
    rr1 = max(rx1, right_x - int(w * 0.03))
    rr2 = min(rx2, right_x + int(w * 0.03))
    right_x = rr1 + int(np.argmin(smoothed[rr1:rr2]))

    return left_x, right_x


def detect_gutters_3col(gray: np.ndarray,
                        debug: bool = False) -> tuple[int, int, str]:
    """
    Detect both column gutters for a 3-column page.

    Strategy:
      1. Morphological rule line detector with wide search window (18–48%
         and 52–82%) and vertical band sampling for tilt robustness.
      2. Fallback: brightness valley with two-scale smoothing.

    Returns (left_gutter_x, right_gutter_x, method_name).
    """
    h, w = gray.shape

    left_x, right_x = _detect_rule_lines_3col(gray)

    if left_x is not None and right_x is not None:
        if debug:
            print(f"      gutters: rule_line  "
                  f"L={left_x}({left_x/w*100:.1f}%)  "
                  f"R={right_x}({right_x/w*100:.1f}%)")
        return left_x, right_x, "rule_line"

    if debug:
        print("      rule_line failed — fallback to brightness_valley")

    left_x, right_x = _detect_brightness_valleys_3col(gray)
    if debug:
        print(f"      gutters: brightness_valley  "
              f"L={left_x}({left_x/w*100:.1f}%)  "
              f"R={right_x}({right_x/w*100:.1f}%)")
    return left_x, right_x, "brightness_valley"


# ─────────────────────────────────────────────────────────────
# COLUMN SPLIT
# ─────────────────────────────────────────────────────────────

def split_3col(img_rgb: np.ndarray,
               left_x: int,
               right_x: int,
               overlap: int = 3) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Split image into three column images at the two gutter positions.

    A 3-pixel overlap on each side of the gutter ensures no content
    is lost at the rule line itself.

    Returns (left_col, mid_col, right_col).
    """
    h, w = img_rgb.shape[:2]

    l_end   = min(w, left_x  + overlap)
    m_start = max(0, left_x  - overlap)
    m_end   = min(w, right_x + overlap)
    r_start = max(0, right_x - overlap)

    left_col  = img_rgb[:, :l_end,          :]
    mid_col   = img_rgb[:, m_start:m_end,   :]
    right_col = img_rgb[:, r_start:,        :]

    return left_col, mid_col, right_col


# ─────────────────────────────────────────────────────────────
# MAIN PIPELINE — single PDF
# ─────────────────────────────────────────────────────────────

def process_pdf(
    pdf_path: str,
    dpi: int = 300,
    do_deskew: bool = True,
    output_dir: str | None = None,
    column_arranged_path: str | None = None,
    header_crop_pct: float = 0.0,
    footer_crop_pct: float = 0.0,
    debug: bool = False,
    log=print,
) -> Path:
    """
    Process a single 3-column PDF.
    Returns the path to the output column_arranged.pdf.
    """
    pdf_path = Path(pdf_path)
    if not pdf_path.exists():
        raise FileNotFoundError(f"File not found: {pdf_path}")

    # Resolve work directory for intermediate PNGs
    if output_dir:
        work_dir = Path(output_dir) / pdf_path.stem
    else:
        work_dir = pdf_path.parent / pdf_path.stem
    work_dir.mkdir(parents=True, exist_ok=True)

    # Resolve final output PDF path
    if column_arranged_path:
        arranged_pdf = Path(column_arranged_path)
        arranged_pdf.parent.mkdir(parents=True, exist_ok=True)
    else:
        arranged_pdf = work_dir / "column_arranged.pdf"

    log(f"PDF     : {pdf_path.name}")
    log(f"Work dir: {work_dir}")
    log(f"Output  : {arranged_pdf.name}")
    log(f"DPI     : {dpi}  |  Deskew: {'yes' if do_deskew else 'no'}  |  "
        f"Header crop: {header_crop_pct:.1f}%  |  Footer crop: {footer_crop_pct:.1f}%")
    log("")

    log(f"Rendering PDF at {dpi} DPI …")
    pages = convert_from_path(str(pdf_path), dpi=dpi)
    log(f"  {len(pages)} pages rendered.")
    log("")

    column_image_paths: list[Path] = []

    for page_idx, pil_page in enumerate(pages):
        page_num = page_idx + 1
        img      = np.array(pil_page)
        gray     = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)

        # ── Deskew ──────────────────────────────────────────
        if do_deskew:
            angle = detect_skew_angle(gray)
            if abs(angle) >= 0.3:
                log(f"  Page {page_num:2d}: deskew {angle:+.1f}°", end="")
                img  = deskew(img, angle)
                gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
            else:
                log(f"  Page {page_num:2d}: skew {angle:+.1f}° — skip", end="")
        else:
            log(f"  Page {page_num:2d}:", end="")

        # ── Header / footer crop ─────────────────────────────
        if header_crop_pct > 0 or footer_crop_pct > 0:
            img  = crop_header_footer(img, header_crop_pct, footer_crop_pct)
            gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)

        # ── Detect gutters ───────────────────────────────────
        left_x, right_x, method = detect_gutters_3col(gray, debug=debug)
        h, w = gray.shape
        log(f"  |  L={left_x}({left_x/w*100:.1f}%)  "
            f"R={right_x}({right_x/w*100:.1f}%)  [{method}]")

        # ── Split into 3 columns ─────────────────────────────
        left_col, mid_col, right_col = split_3col(img, left_x, right_x)

        # ── Save ─────────────────────────────────────────────
        for label, col_img in [("L", left_col), ("M", mid_col), ("R", right_col)]:
            out_path = work_dir / f"page_{page_num:02d}_{label}.png"
            Image.fromarray(col_img).save(str(out_path), dpi=(dpi, dpi))
            column_image_paths.append(out_path)
            if debug:
                log(f"    {out_path.name}  ({col_img.shape[1]}×{col_img.shape[0]}px)")

    # ── Build column_arranged.pdf ────────────────────────────
    total = len(column_image_paths)
    log(f"\nBuilding {arranged_pdf.name} ({total} images) …")
    with open(str(arranged_pdf), "wb") as f:
        f.write(img2pdf.convert([str(p) for p in column_image_paths]))
    log(f"  Saved : {arranged_pdf}")
    log(f"\n✅  Done.  {total} column images ({len(pages)} pages × 3 cols)  →  "
        f"{arranged_pdf.name}")

    return arranged_pdf


# ─────────────────────────────────────────────────────────────
# BATCH RUNNER
# ─────────────────────────────────────────────────────────────

def batch_process(
    folder: str,
    dpi: int = 300,
    do_deskew: bool = True,
    header_crop_pct: float = 0.0,
    footer_crop_pct: float = 0.0,
    skip_existing: bool = False,
    dry_run: bool = False,
    debug: bool = False,
) -> None:
    folder_path = Path(folder)
    if not folder_path.exists():
        print(f"ERROR: Folder not found: {folder_path}")
        sys.exit(1)

    pdfs = sorted(folder_path.glob("*.pdf"))
    if not pdfs:
        print(f"No PDFs found in: {folder_path}")
        sys.exit(0)

    out_folder = folder_path / "column_arranged_pdfs"
    print(f"{'[DRY RUN] ' if dry_run else ''}"
          f"Batch processing {len(pdfs)} PDF(s)")
    print(f"  Source : {folder_path}")
    print(f"  Output : {out_folder}")
    print(f"  DPI={dpi}  deskew={'on' if do_deskew else 'off'}  "
          f"header={header_crop_pct:.1f}%  footer={footer_crop_pct:.1f}%")
    print()

    if not dry_run:
        out_folder.mkdir(parents=True, exist_ok=True)

    results = []

    for idx, pdf in enumerate(pdfs, 1):
        dest = out_folder / f"{pdf.stem}_column_arranged.pdf"
        print(f"[{idx:2d}/{len(pdfs)}] {pdf.name}")

        if skip_existing and dest.exists():
            print(f"         → SKIPPED (already exists)")
            results.append({"file": pdf.name, "status": "skipped"})
            print()
            continue

        if dry_run:
            print(f"         → would write: {dest.name}")
            results.append({"file": pdf.name, "status": "dry_run"})
            print()
            continue

        import tempfile
        t_start = time.time()
        try:
            with tempfile.TemporaryDirectory(prefix="3col_") as tmp:
                process_pdf(
                    pdf_path=str(pdf),
                    dpi=dpi,
                    do_deskew=do_deskew,
                    output_dir=tmp,
                    column_arranged_path=str(dest),
                    header_crop_pct=header_crop_pct,
                    footer_crop_pct=footer_crop_pct,
                    debug=debug,
                )
            elapsed = time.time() - t_start
            size_mb = dest.stat().st_size / 1_048_576
            print(f"         → {dest.name}  ({size_mb:.1f} MB, {elapsed:.0f}s)")
            results.append({"file": pdf.name, "status": "ok",
                            "size_mb": round(size_mb, 1), "seconds": round(elapsed)})
        except Exception as exc:
            elapsed = time.time() - t_start
            print(f"         → FAILED: {exc}")
            results.append({"file": pdf.name, "status": "failed", "error": str(exc)})
        print()

    ok      = [r for r in results if r["status"] == "ok"]
    failed  = [r for r in results if r["status"] == "failed"]
    skipped = [r for r in results if r["status"] == "skipped"]

    print("─" * 60)
    print("BATCH COMPLETE")
    print(f"  ✅  Processed : {len(ok)}")
    if skipped: print(f"  ⏭   Skipped   : {len(skipped)}")
    if failed:
        print(f"  ❌  Failed    : {len(failed)}")
        for r in failed:
            print(f"       {r['file']}: {r.get('error', '')}")
    print(f"  Output: {out_folder}")
    print("─" * 60)


# ─────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Preprocess a 3-column exam PDF into ordered column images."
    )

    # Mutually exclusive: single file OR batch folder
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("pdf", nargs="?",
                      help="Path to a single PDF file")
    mode.add_argument("--batch",
                      help="Folder containing multiple PDFs to process")

    parser.add_argument("--dpi", type=int, default=300,
                        help="Render DPI (default: 300)")
    parser.add_argument("--output-dir", default=None,
                        help="Output folder (default: same folder as PDF)")
    parser.add_argument("--no-deskew", action="store_true",
                        help="Skip deskew correction")
    parser.add_argument("--header-crop", type=float, default=0.0,
                        metavar="PCT",
                        help="Crop this %% from top of each page (default: 0)")
    parser.add_argument("--footer-crop", type=float, default=0.0,
                        metavar="PCT",
                        help="Crop this %% from bottom of each page (default: 0)")
    parser.add_argument("--skip-existing", action="store_true",
                        help="Skip PDFs whose output already exists (batch mode)")
    parser.add_argument("--dry-run", action="store_true",
                        help="Show what would be processed without running")
    parser.add_argument("--debug", action="store_true",
                        help="Print verbose per-page detail")
    args = parser.parse_args()

    kwargs = dict(
        dpi            = args.dpi,
        do_deskew      = not args.no_deskew,
        header_crop_pct = args.header_crop,
        footer_crop_pct = args.footer_crop,
        debug          = args.debug,
    )

    if args.batch:
        batch_process(
            folder       = args.batch,
            skip_existing = args.skip_existing,
            dry_run      = args.dry_run,
            **kwargs,
        )
    else:
        process_pdf(
            pdf_path   = args.pdf,
            output_dir = args.output_dir,
            **kwargs,
        )
