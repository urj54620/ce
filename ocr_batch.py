"""
ocr_batch.py
============
Sends every column_arranged PDF in a folder to Google Document AI OCR
and saves the raw extracted text as a .txt file with the same stem.

Input folder:
    D:/CECMS/PYPs_pdfs/DSSSB_tgt/column_arranged_pdfs/
      DSSSB_TGT_Computer_Science_01Aug2021_2nd_shift_column_arranged.pdf
      DSSSB_TGT_Special_Education_24June2025_3rd_shift_column_arranged.pdf
      ...

Output folder (created automatically):
    D:/CECMS/PYPs_pdfs/DSSSB_tgt/ocr_raw_texts/
      DSSSB_TGT_Computer_Science_01Aug2021_2nd_shift_column_arranged.txt
      DSSSB_TGT_Special_Education_24June2025_3rd_shift_column_arranged.txt
      ...

The text files contain the raw OCR output exactly as returned by Document AI —
no cleaning, no structuring. They are the input for the next pipeline stage
(LLM question extraction).

SETUP:
    pip install google-cloud-documentai python-dotenv

    .env file (same folder as this script, or set env vars directly):
    ----------------------------------------------------------------
    GOOGLE_APPLICATION_CREDENTIALS=path/to/service_account.json
    GCP_PROJECT_ID=your-gcp-project-id
    GCP_LOCATION=us          # or eu, asia-southeast1, etc.
    PROCESSOR_ID=your-processor-id
    ----------------------------------------------------------------

Usage:
    python ocr_batch.py "D:/CECMS/PYPs_pdfs/DSSSB_tgt/column_arranged_pdfs"

    # Skip PDFs whose .txt already exists (resume after interruption):
    python ocr_batch.py "D:/CECMS/PYPs_pdfs/DSSSB_tgt/column_arranged_pdfs" --skip-existing

    # Preview without calling the API:
    python ocr_batch.py "D:/CECMS/PYPs_pdfs/DSSSB_tgt/column_arranged_pdfs" --dry-run

    # Custom output folder:
    python ocr_batch.py "D:/CECMS/PYPs_pdfs/DSSSB_tgt/column_arranged_pdfs" --output-dir "./my_texts"

Notes:
    - Document AI has a 20 MB per-request limit. Column-arranged PDFs at 300 DPI
      can exceed this for long papers. The script automatically splits oversized
      PDFs into chunks of up to MAX_PAGES_PER_CHUNK pages, OCRs each chunk
      separately and concatenates the text.
    - A short delay (DELAY_BETWEEN_REQUESTS seconds) is added between requests
      to stay within Document AI rate limits.
    - All errors are caught per-file; the batch continues and a summary is printed.
"""

import argparse
import os
import sys
import time
import traceback
from pathlib import Path

from dotenv import load_dotenv
from google.api_core.client_options import ClientOptions
from google.cloud import documentai

load_dotenv()

# ─────────────────────────────────────────────
# CONFIGURATION
# ─────────────────────────────────────────────

GCP_PROJECT_ID = os.getenv("GCP_PROJECT_ID")
GCP_LOCATION   = os.getenv("GCP_LOCATION", "us")
PROCESSOR_ID   = os.getenv("PROCESSOR_ID")

_required = {
    "GCP_PROJECT_ID":                GCP_PROJECT_ID,
    "PROCESSOR_ID":                  PROCESSOR_ID,
    "GOOGLE_APPLICATION_CREDENTIALS": os.getenv("GOOGLE_APPLICATION_CREDENTIALS"),
}
_missing = [k for k, v in _required.items() if not v]
if _missing:
    raise EnvironmentError(
        f"Missing required environment variables: {', '.join(_missing)}\n"
        f"Set them in a .env file or as system environment variables."
    )

MAX_BYTES_PER_REQUEST  = 19 * 1024 * 1024  # 19 MB safety margin (API limit is 20 MB)
MAX_PAGES_PER_CHUNK    = 14                 # hard limit is 15 — use 14 as safe margin
DELAY_BETWEEN_REQUESTS = 1.0               # seconds between API calls


# ─────────────────────────────────────────────
# DOCUMENT AI CLIENT
# ─────────────────────────────────────────────

def _make_client() -> tuple:
    """Return (client, processor_name)."""
    api_endpoint = (
        "documentai.googleapis.com"
        if GCP_LOCATION == "us"
        else f"{GCP_LOCATION}-documentai.googleapis.com"
    )
    client = documentai.DocumentProcessorServiceClient(
        client_options=ClientOptions(api_endpoint=api_endpoint)
    )
    processor_name = client.processor_path(
        GCP_PROJECT_ID, GCP_LOCATION, PROCESSOR_ID
    )
    return client, processor_name


# ─────────────────────────────────────────────
# OCR — single PDF bytes → text
# ─────────────────────────────────────────────

def _ocr_bytes(client, processor_name: str, pdf_bytes: bytes) -> str:
    """Send raw PDF bytes to Document AI and return the extracted text."""
    result = client.process_document(
        request=documentai.ProcessRequest(
            name=processor_name,
            raw_document=documentai.RawDocument(
                content=pdf_bytes,
                mime_type="application/pdf",
            ),
        )
    )
    return result.document.text


# ─────────────────────────────────────────────
# PDF CHUNKING  (handles >20 MB files)
# ─────────────────────────────────────────────

def _split_pdf_bytes(pdf_bytes: bytes) -> list[bytes]:
    """
    Split a PDF into chunks suitable for Document AI's synchronous API.

    Document AI process_document limits:
      - Max 15 pages per request (non-imageless mode)
      - Max 20 MB per request

    We split by PAGE COUNT first (hard limit), then also check file size.
    Every PDF with more than MAX_PAGES_PER_CHUNK pages is split regardless
    of file size — this is the fix for the PAGE_LIMIT_EXCEEDED errors.

    Requires pypdf: pip install pypdf
    """
    try:
        import io
        from pypdf import PdfReader, PdfWriter

        reader = PdfReader(io.BytesIO(pdf_bytes))
        total  = len(reader.pages)

        # If within page limit AND size limit, send as-is
        if total <= MAX_PAGES_PER_CHUNK and len(pdf_bytes) <= MAX_BYTES_PER_REQUEST:
            return [pdf_bytes]

        chunks = []
        i = 0
        while i < total:
            writer     = PdfWriter()
            chunk_size = 0
            pages_added = 0

            for j in range(i, total):
                # Estimate size of this page (proportional share of total)
                page_size = len(pdf_bytes) // total
                if pages_added >= MAX_PAGES_PER_CHUNK:
                    break
                if chunk_size + page_size > MAX_BYTES_PER_REQUEST and pages_added > 0:
                    break
                writer.add_page(reader.pages[j])
                chunk_size  += page_size
                pages_added += 1

            buf = io.BytesIO()
            writer.write(buf)
            chunks.append(buf.getvalue())
            i += pages_added

        return chunks

    except ImportError:
        print("    ❌  pypdf is not installed — cannot split PDF by page count.")
        print("    Run: pip install pypdf")
        raise RuntimeError(
            "pypdf required for page-count splitting. Install with: pip install pypdf"
        )


# ─────────────────────────────────────────────
# OCR — single PDF file → text
# ─────────────────────────────────────────────

def _pdf_page_count(pdf_bytes: bytes) -> int:
    """Return the number of pages in a PDF without full parsing."""
    try:
        import io
        from pypdf import PdfReader
        return len(PdfReader(io.BytesIO(pdf_bytes)).pages)
    except Exception:
        return -1


def ocr_pdf(pdf_path: Path, client, processor_name: str) -> str:
    """
    OCR a single PDF file. Handles chunking automatically.

    Splits by page count (hard limit: 14 pages per request) AND file size
    (limit: 19 MB per request). Returns full concatenated raw text.
    """
    pdf_bytes  = pdf_path.read_bytes()
    file_mb    = len(pdf_bytes) / 1_048_576
    page_count = _pdf_page_count(pdf_bytes)

    chunks = _split_pdf_bytes(pdf_bytes)

    if len(chunks) > 1:
        print(f"    {page_count} pages, {file_mb:.1f} MB "
              f"— split into {len(chunks)} chunks of ≤{MAX_PAGES_PER_CHUNK} pages.")

    texts = []
    for ci, chunk in enumerate(chunks):
        chunk_pages = _pdf_page_count(chunk)
        if len(chunks) > 1:
            print(f"    OCR chunk {ci + 1}/{len(chunks)} "
                  f"({chunk_pages} pages, {len(chunk)/1_048_576:.1f} MB) ...",
                  end=" ", flush=True)
        else:
            print(f"    OCR ({page_count} pages, {file_mb:.1f} MB) ...",
                  end=" ", flush=True)

        text = _ocr_bytes(client, processor_name, chunk)
        texts.append(text)
        print(f"{len(text):,} chars")

        if ci < len(chunks) - 1:
            time.sleep(DELAY_BETWEEN_REQUESTS)

    return "\n".join(texts)


# ─────────────────────────────────────────────
# BATCH RUNNER
# ─────────────────────────────────────────────

def batch_ocr(
    input_folder: str,
    output_dir:   str | None = None,
    skip_existing: bool = False,
    dry_run:       bool = False,
) -> None:

    input_path = Path(input_folder)
    if not input_path.exists():
        print(f"ERROR: Input folder not found: {input_path}")
        sys.exit(1)

    # Collect all PDFs, sorted
    pdfs = sorted(input_path.glob("*.pdf"))
    if not pdfs:
        print(f"No PDF files found in: {input_path}")
        sys.exit(0)

    # Output folder: sibling of input folder named 'ocr_raw_texts',
    # or explicit --output-dir
    if output_dir:
        out_path = Path(output_dir)
    else:
        out_path = input_path.parent / "ocr_raw_texts"

    print(f"{'[DRY RUN] ' if dry_run else ''}"
          f"OCR batch — {len(pdfs)} PDF(s)")
    print(f"  Input  : {input_path}")
    print(f"  Output : {out_path}")
    print()

    if not dry_run:
        out_path.mkdir(parents=True, exist_ok=True)
        client, processor_name = _make_client()

    results: list[dict] = []

    for idx, pdf in enumerate(pdfs, start=1):
        txt_path = out_path / f"{pdf.stem}.txt"

        print(f"[{idx:2d}/{len(pdfs)}] {pdf.name}")

        # Skip if already done
        if skip_existing and txt_path.exists():
            print(f"         → SKIPPED ({txt_path.name} already exists)")
            results.append({"pdf": pdf.name, "status": "skipped"})
            print()
            continue

        if dry_run:
            print(f"         → would write: {txt_path.name}")
            results.append({"pdf": pdf.name, "status": "dry_run"})
            print()
            continue

        t_start = time.time()
        try:
            raw_text = ocr_pdf(pdf, client, processor_name)

            # Save raw text — UTF-8, preserve all characters including Hindi
            txt_path.write_text(raw_text, encoding="utf-8")

            elapsed  = time.time() - t_start
            lines    = raw_text.count("\n") + 1
            chars    = len(raw_text)
            print(f"         → {txt_path.name}  "
                  f"({chars:,} chars, {lines:,} lines, {elapsed:.0f}s)")

            results.append({
                "pdf":     pdf.name,
                "status":  "ok",
                "output":  txt_path.name,
                "chars":   chars,
                "seconds": round(elapsed),
            })

        except Exception as exc:
            elapsed = time.time() - t_start
            print(f"         → FAILED after {elapsed:.0f}s: {exc}")
            traceback.print_exc()
            results.append({
                "pdf":    pdf.name,
                "status": "failed",
                "error":  str(exc),
            })

        # Rate-limit delay between requests
        if idx < len(pdfs):
            time.sleep(DELAY_BETWEEN_REQUESTS)

        print()

    # ── Summary ───────────────────────────────────────────────
    ok      = [r for r in results if r["status"] == "ok"]
    failed  = [r for r in results if r["status"] == "failed"]
    skipped = [r for r in results if r["status"] == "skipped"]

    print("─" * 60)
    print("BATCH COMPLETE")
    print(f"  ✅  Processed : {len(ok)}")
    if skipped:
        print(f"  ⏭   Skipped   : {len(skipped)}")
    if failed:
        print(f"  ❌  Failed    : {len(failed)}")
        for r in failed:
            print(f"       {r['pdf']}: {r.get('error', '')}")
    if ok:
        total_chars = sum(r["chars"] for r in ok)
        total_secs  = sum(r["seconds"] for r in ok)
        print(f"  Total chars  : {total_chars:,}")
        print(f"  Total time   : {total_secs}s")
    print(f"  Output folder: {out_path}")
    print("─" * 60)

    if failed:
        sys.exit(1)


# ─────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Batch OCR: send column_arranged PDFs to Document AI, save raw text."
    )
    parser.add_argument(
        "input_folder",
        help="Folder containing column_arranged PDF files"
    )
    parser.add_argument(
        "--output-dir", default=None,
        help="Folder to write .txt files into "
             "(default: <input_folder>/../ocr_raw_texts/)"
    )
    parser.add_argument(
        "--skip-existing", action="store_true",
        help="Skip PDFs whose .txt output already exists (safe resume)"
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Show what would be processed without calling the API"
    )
    args = parser.parse_args()

    batch_ocr(
        input_folder=args.input_folder,
        output_dir=args.output_dir,
        skip_existing=args.skip_existing,
        dry_run=args.dry_run,
    )