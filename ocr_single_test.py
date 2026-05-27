"""
ocr_single_test.py
==================
Tests Google Document AI OCR on a single PDF without any column splitting.
Sends the raw PDF directly and saves the extracted text.

Usage:
    python ocr_single_test.py "D:/CECMS/DSSSB ALL EXAM SOLVED PAPERS 30 SETS/_DSSSB_JUNIOR_STENOGRAPHER_EXAM_19_4_21.pdf"
    python ocr_single_test.py <pdf_path> --output-dir <dir>

The script:
  1. Reads the PDF
  2. Splits into chunks of <=14 pages (Document AI hard limit)
  3. Sends each chunk to Document AI
  4. Saves raw text as <pdf_stem>_raw_ocr.txt alongside the PDF
     (or in --output-dir if specified)

Credentials are read from .env in the same folder as this script.
Required .env keys: GCP_PROJECT_ID, PROCESSOR_ID, GCP_LOCATION,
                    GOOGLE_APPLICATION_CREDENTIALS
"""

import argparse
import io
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
load_dotenv()

GCP_PROJECT_ID = os.getenv("GCP_PROJECT_ID")
GCP_LOCATION   = os.getenv("GCP_LOCATION", "us")
PROCESSOR_ID   = os.getenv("PROCESSOR_ID")

_missing = [k for k, v in {
    "GCP_PROJECT_ID": GCP_PROJECT_ID,
    "PROCESSOR_ID":   PROCESSOR_ID,
    "GOOGLE_APPLICATION_CREDENTIALS": os.getenv("GOOGLE_APPLICATION_CREDENTIALS"),
}.items() if not v]
if _missing:
    print(f"ERROR: Missing .env variables: {', '.join(_missing)}")
    sys.exit(1)

MAX_PAGES_PER_CHUNK = 14   # Document AI hard limit is 15 — use 14 as safe margin


# ─────────────────────────────────────────────
# Document AI client
# ─────────────────────────────────────────────

def _make_client():
    from google.api_core.client_options import ClientOptions
    from google.cloud import documentai

    endpoint = (
        "documentai.googleapis.com"
        if GCP_LOCATION == "us"
        else f"{GCP_LOCATION}-documentai.googleapis.com"
    )
    client = documentai.DocumentProcessorServiceClient(
        client_options=ClientOptions(api_endpoint=endpoint)
    )
    name = client.processor_path(GCP_PROJECT_ID, GCP_LOCATION, PROCESSOR_ID)
    return client, name


def _ocr_bytes(client, name: str, pdf_bytes: bytes) -> str:
    from google.cloud import documentai
    result = client.process_document(
        request=documentai.ProcessRequest(
            name=name,
            raw_document=documentai.RawDocument(
                content=pdf_bytes,
                mime_type="application/pdf",
            ),
        )
    )
    return result.document.text


# ─────────────────────────────────────────────
# PDF splitting
# ─────────────────────────────────────────────

MAX_BYTES_PER_CHUNK = 19 * 1024 * 1024   # 19 MB — stay under 20 MB API limit


def split_pdf_by_pages(pdf_bytes: bytes, max_pages: int = MAX_PAGES_PER_CHUNK) -> list[bytes]:
    """
    Split PDF into chunks that satisfy BOTH limits:
      - At most max_pages pages per chunk  (Document AI page limit = 15)
      - At most MAX_BYTES_PER_CHUNK bytes  (Document AI size limit = 20 MB)
    Whichever limit is hit first triggers a new chunk.
    """
    from pypdf import PdfReader, PdfWriter

    reader     = PdfReader(io.BytesIO(pdf_bytes))
    total      = len(reader.pages)
    bytes_per_page = len(pdf_bytes) / total   # rough estimate

    # Calculate how many pages fit within the size limit
    max_pages_by_size = max(1, int(MAX_BYTES_PER_CHUNK / bytes_per_page))
    effective_max     = min(max_pages, max_pages_by_size)

    print(f"  Split: {total} pages, ~{len(pdf_bytes)/1_048_576:.1f} MB total")
    print(f"         ~{bytes_per_page/1_048_576:.2f} MB/page → "
          f"max {effective_max} pages/chunk "
          f"(page limit={max_pages}, size limit={max_pages_by_size})")

    if total <= effective_max:
        # Still need to check total size
        if len(pdf_bytes) <= MAX_BYTES_PER_CHUNK:
            return [pdf_bytes]

    chunks = []
    i = 0
    while i < total:
        writer = PdfWriter()
        for j in range(i, min(i + effective_max, total)):
            writer.add_page(reader.pages[j])
        buf = io.BytesIO()
        writer.write(buf)
        chunks.append(buf.getvalue())
        i += len(writer.pages)

    return chunks


def page_count(pdf_bytes: bytes) -> int:
    from pypdf import PdfReader
    return len(PdfReader(io.BytesIO(pdf_bytes)).pages)


# ─────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────

def ocr_pdf(pdf_path: str, output_dir: str | None = None) -> Path:
    pdf_path = Path(pdf_path)
    if not pdf_path.exists():
        print(f"ERROR: File not found: {pdf_path}")
        sys.exit(1)

    out_dir = Path(output_dir) if output_dir else pdf_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"{pdf_path.stem}_raw_ocr.txt"

    pdf_bytes = pdf_path.read_bytes()
    total_pages = page_count(pdf_bytes)
    file_mb = len(pdf_bytes) / 1_048_576

    print(f"File    : {pdf_path.name}")
    print(f"Size    : {file_mb:.2f} MB")
    print(f"Pages   : {total_pages}")

    chunks = split_pdf_by_pages(pdf_bytes)
    print(f"Chunks  : {len(chunks)} (≤{MAX_PAGES_PER_CHUNK} pages each)")
    print()

    print("Connecting to Document AI …")
    client, processor_name = _make_client()
    print(f"Processor: {processor_name}")
    print()

    texts = []
    for ci, chunk in enumerate(chunks):
        cp = page_count(chunk)
        mb = len(chunk) / 1_048_576
        print(f"  Chunk {ci+1}/{len(chunks)}: {cp} pages, {mb:.1f} MB … ", end="", flush=True)

        t = time.time()
        text = _ocr_bytes(client, processor_name, chunk)
        elapsed = time.time() - t

        lines = text.count("\n") + 1
        chars = len(text)
        print(f"{chars:,} chars, {lines:,} lines  ({elapsed:.1f}s)")
        texts.append(text)

        if ci < len(chunks) - 1:
            time.sleep(1.0)  # brief pause between requests

    full_text = "\n".join(texts)

    # Save
    out_file.write_text(full_text, encoding="utf-8")
    print()
    print(f"Saved   : {out_file}")
    print(f"Total   : {len(full_text):,} chars, {full_text.count(chr(10))+1:,} lines")

    # Quick quality preview
    print()
    print("─" * 60)
    print("FIRST 60 LINES:")
    print("─" * 60)
    for i, line in enumerate(full_text.split("\n")[:60], 1):
        print(f"  {i:3d}: {repr(line)}")

    return out_file


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="OCR a single PDF with Document AI (no column splitting)."
    )
    parser.add_argument("pdf", help="Path to the input PDF file")
    parser.add_argument(
        "--output-dir", default=None,
        help="Folder to save the .txt file (default: same folder as PDF)"
    )
    args = parser.parse_args()

    ocr_pdf(args.pdf, args.output_dir)
