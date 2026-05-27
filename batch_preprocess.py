"""
batch_preprocess.py
===================
Batch-runs preprocess_pdf.py on every PDF in a folder.

For each PDF found:
  - Processes it through the full pipeline (deskew → split → column images)
  - Saves the column_arranged.pdf into a dedicated output folder with
    the original filename suffixed by '_column_arranged.pdf'

Example:
    Input folder:  D:/CECMS/PYPs_pdfs/DSSSB_tgt/
    Output folder: D:/CECMS/PYPs_pdfs/DSSSB_tgt/column_arranged_pdfs/

    DSSSB_TGT_Computer_Science_01Aug2021_2nd_shift.pdf
      → column_arranged_pdfs/DSSSB_TGT_Computer_Science_01Aug2021_2nd_shift_column_arranged.pdf

    DSSSB_TGT_Special_Education_24June2025_3rd_shift.pdf
      → column_arranged_pdfs/DSSSB_TGT_Special_Education_24June2025_3rd_shift_column_arranged.pdf

Usage:
    # Process all PDFs in a folder (default DPI 300):
    python batch_preprocess.py D:/CECMS/PYPs_pdfs/DSSSB_tgt

    # Custom DPI:
    python batch_preprocess.py D:/CECMS/PYPs_pdfs/DSSSB_tgt --dpi 200

    # Skip already-processed PDFs (column_arranged already exists):
    python batch_preprocess.py D:/CECMS/PYPs_pdfs/DSSSB_tgt --skip-existing

    # Preview what would be processed without running:
    python batch_preprocess.py D:/CECMS/PYPs_pdfs/DSSSB_tgt --dry-run

Notes:
  - Intermediate column PNG images are saved to a temp subfolder inside
    the system temp directory and cleaned up after each PDF is processed.
    This avoids cluttering the source folder with hundreds of PNG files.
  - If a PDF fails, the error is logged and the batch continues with the
    next PDF — a failure summary is printed at the end.
  - preprocess_pdf.py must be in the same directory as this script.
"""

import argparse
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

# ── Import the pipeline function from preprocess_pdf.py ──────
# Both scripts must be in the same directory.
_here = Path(__file__).parent
sys.path.insert(0, str(_here))

try:
    from preprocess_pdf import process_pdf
except ImportError as e:
    print(f"ERROR: Could not import preprocess_pdf.py from {_here}")
    print(f"Make sure preprocess_pdf.py is in the same folder as this script.")
    print(f"Detail: {e}")
    sys.exit(1)


# ─────────────────────────────────────────────────────────────
# BATCH RUNNER
# ─────────────────────────────────────────────────────────────

def batch_process(
    folder: str,
    dpi: int = 300,
    do_deskew: bool = True,
    skip_existing: bool = False,
    dry_run: bool = False,
    debug: bool = False,
) -> None:

    folder_path = Path(folder)
    if not folder_path.exists():
        print(f"ERROR: Folder not found: {folder_path}")
        sys.exit(1)

    # All PDFs in the folder (non-recursive, sorted)
    pdfs = sorted(folder_path.glob("*.pdf"))

    if not pdfs:
        print(f"No PDF files found in: {folder_path}")
        sys.exit(0)

    # Output folder: <source_folder>/column_arranged_pdfs/
    out_folder = folder_path / "column_arranged_pdfs"

    print(f"{'[DRY RUN] ' if dry_run else ''}"
          f"Batch preprocessing {len(pdfs)} PDF(s)")
    print(f"  Source : {folder_path}")
    print(f"  Output : {out_folder}")
    print(f"  DPI    : {dpi}")
    print(f"  Deskew : {'yes' if do_deskew else 'no'}")
    print()

    if not dry_run:
        out_folder.mkdir(parents=True, exist_ok=True)

    # ── Process each PDF ──────────────────────────────────────
    results: list[dict] = []

    for idx, pdf_path in enumerate(pdfs, start=1):

        # Destination: <out_folder>/<stem>_column_arranged.pdf
        dest_pdf = out_folder / f"{pdf_path.stem}_column_arranged.pdf"

        print(f"[{idx:2d}/{len(pdfs)}] {pdf_path.name}")

        # Skip if already done
        if skip_existing and dest_pdf.exists():
            print(f"         → SKIPPED (already exists: {dest_pdf.name})")
            results.append({"pdf": pdf_path.name, "status": "skipped"})
            print()
            continue

        if dry_run:
            print(f"         → would write: {dest_pdf.name}")
            results.append({"pdf": pdf_path.name, "status": "dry_run"})
            print()
            continue

        # Use a temp directory for intermediate PNG column images
        # This keeps the source folder clean
        with tempfile.TemporaryDirectory(prefix="preprocess_") as tmp_dir:
            t_start = time.time()
            try:
                process_pdf(
                    pdf_path=str(pdf_path),
                    dpi=dpi,
                    do_deskew=do_deskew,
                    output_dir=tmp_dir,          # PNGs go here (auto-cleaned)
                    column_arranged_path=str(dest_pdf),  # final PDF goes here
                    debug=debug,
                )
                elapsed = time.time() - t_start
                size_mb = dest_pdf.stat().st_size / 1_048_576
                print(f"         → {dest_pdf.name}  "
                      f"({size_mb:.1f} MB, {elapsed:.0f}s)")
                results.append({
                    "pdf":     pdf_path.name,
                    "status":  "ok",
                    "output":  dest_pdf.name,
                    "size_mb": round(size_mb, 1),
                    "seconds": round(elapsed),
                })

            except Exception as exc:
                elapsed = time.time() - t_start
                print(f"         → FAILED after {elapsed:.0f}s: {exc}")
                if debug:
                    traceback.print_exc()
                results.append({
                    "pdf":    pdf_path.name,
                    "status": "failed",
                    "error":  str(exc),
                })

        print()

    # ── Summary ───────────────────────────────────────────────
    ok      = [r for r in results if r["status"] == "ok"]
    failed  = [r for r in results if r["status"] == "failed"]
    skipped = [r for r in results if r["status"] == "skipped"]

    print("─" * 60)
    print(f"BATCH COMPLETE")
    print(f"  ✅  Processed : {len(ok)}")
    if skipped:
        print(f"  ⏭   Skipped   : {len(skipped)}")
    if failed:
        print(f"  ❌  Failed    : {len(failed)}")
        for r in failed:
            print(f"       {r['pdf']}: {r.get('error', '')}")
    print(f"  Output folder: {out_folder}")
    print("─" * 60)

    if failed:
        sys.exit(1)


# ─────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=(
            "Batch-preprocess all PDFs in a folder into column-arranged PDFs."
        )
    )
    parser.add_argument(
        "folder",
        help="Path to folder containing PDF files"
    )
    parser.add_argument(
        "--dpi", type=int, default=300,
        help="Render resolution in DPI (default: 300)"
    )
    parser.add_argument(
        "--no-deskew", action="store_true",
        help="Skip deskew correction"
    )
    parser.add_argument(
        "--skip-existing", action="store_true",
        help="Skip PDFs whose column_arranged output already exists"
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Show what would be processed without actually running"
    )
    parser.add_argument(
        "--debug", action="store_true",
        help="Print verbose detail for each page"
    )
    args = parser.parse_args()

    batch_process(
        folder=args.folder,
        dpi=args.dpi,
        do_deskew=not args.no_deskew,
        skip_existing=args.skip_existing,
        dry_run=args.dry_run,
        debug=args.debug,
    )
