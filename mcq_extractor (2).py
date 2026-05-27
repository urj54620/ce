"""
MCQ Extractor Pipeline
======================
Step 1: Google Document AI (OCR)  — extracts raw text from scanned PDF
Step 2: Claude Haiku               — structures text into clean MCQ JSON

SETUP:
    pip install google-cloud-documentai anthropic python-dotenv

    Create a .env file in the same directory as this script:
    --------------------------------------------------------
    GOOGLE_APPLICATION_CREDENTIALS=path/to/service_account.json
    GCP_PROJECT_ID=your-gcp-project-id
    GCP_LOCATION=us
    PROCESSOR_ID=your-processor-id
    ANTHROPIC_API_KEY=sk-ant-...
    PDF_PATH=DSSSB_TGT_Computer_Science_01Aug2021_2nd_shift.pdf
    OUTPUT_JSON=mcqs_output.json
    --------------------------------------------------------
"""

import os
import json
import time
from pathlib import Path

from dotenv import load_dotenv
from google.api_core.client_options import ClientOptions
from google.cloud import documentai
import anthropic

# Load .env file
load_dotenv()

# ─────────────────────────────────────────────
# CONFIGURATION — all values come from .env
# ─────────────────────────────────────────────

GCP_PROJECT_ID  = os.getenv("GCP_PROJECT_ID")
GCP_LOCATION    = os.getenv("GCP_LOCATION", "us")
PROCESSOR_ID    = os.getenv("PROCESSOR_ID")
PDF_PATH        = os.getenv("PDF_PATH", "input.pdf")
OUTPUT_JSON     = os.getenv("OUTPUT_JSON", "mcqs_output.json")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")

# Validate all required vars are present
_required = {
    "GCP_PROJECT_ID": GCP_PROJECT_ID,
    "PROCESSOR_ID": PROCESSOR_ID,
    "ANTHROPIC_API_KEY": ANTHROPIC_API_KEY,
    "GOOGLE_APPLICATION_CREDENTIALS": os.getenv("GOOGLE_APPLICATION_CREDENTIALS"),
}
_missing = [k for k, v in _required.items() if not v]
if _missing:
    raise EnvironmentError(f"Missing required .env variables: {', '.join(_missing)}")

# ─────────────────────────────────────────────
# STEP 1 — Document AI OCR
# ─────────────────────────────────────────────

def extract_text_with_docai(pdf_path: str) -> str:
    """Send PDF to Google Document AI and return extracted full text."""

    print(f"[1/2] Sending '{pdf_path}' to Document AI OCR...")

    # Regional endpoint — works for us, eu, asia-southeast1, etc.
    api_endpoint = (
        "documentai.googleapis.com"
        if GCP_LOCATION == "us"
        else f"{GCP_LOCATION}-documentai.googleapis.com"
    )
    client_options = ClientOptions(api_endpoint=api_endpoint)
    client = documentai.DocumentProcessorServiceClient(client_options=client_options)

    processor_name = client.processor_path(GCP_PROJECT_ID, GCP_LOCATION, PROCESSOR_ID)

    with open(pdf_path, "rb") as f:
        pdf_bytes = f.read()

    raw_document = documentai.RawDocument(
        content=pdf_bytes,
        mime_type="application/pdf"
    )

    request = documentai.ProcessRequest(
        name=processor_name,
        raw_document=raw_document
    )

    result = client.process_document(request=request)
    document = result.document

    print(f"    ✓ OCR complete. Extracted {len(document.text)} characters.")
    return document.text


# ─────────────────────────────────────────────
# STEP 2 — Claude Haiku: Structure into MCQ JSON
# ─────────────────────────────────────────────

SYSTEM_PROMPT = """You are an expert at parsing Indian competitive exam papers.
You will receive raw OCR text from a scanned exam paper (possibly mixed Hindi/English).
Extract ALL multiple choice questions and return ONLY a valid JSON array.

Each question object must follow this exact schema:
{
  "q_no": <int>,
  "section": <string>,        // e.g. "General Awareness", "Computer Science", etc.
  "question": <string>,
  "options": {
    "a": <string>,
    "b": <string>,
    "c": <string>,
    "d": <string>
  },
  "answer": <string|null>     // e.g. "a", "b", "c", "d" — null if not found
}

Rules:
- Preserve Hindi text exactly as-is.
- If OCR has garbled characters in Hindi, keep them — do not guess.
- If an answer key is present in the text, populate the "answer" field.
- Do NOT include explanations, hints, or solutions — questions only.
- Return ONLY the JSON array, no markdown fences, no preamble.
"""

def structure_mcqs_with_claude(raw_text: str) -> list[dict]:
    """Send OCR text to Claude Haiku and get structured MCQ JSON back."""

    print("[2/2] Structuring MCQs with Claude Haiku...")

    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)

    # Split into chunks if text is very long (>15k chars per call is safe)
    chunks = chunk_text(raw_text, max_chars=6000)
    print(f"    ℹ Text split into {len(chunks)} chunk(s).")
    all_mcqs = []

    for i, chunk in enumerate(chunks):
        print(f"    Processing chunk {i+1}/{len(chunks)}...")

        message = client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=8000,
            system=SYSTEM_PROMPT,
            messages=[
                {
                    "role": "user",
                    "content": f"Extract all MCQs from this exam paper text:\n\n{chunk}"
                }
            ]
        )

        response_text = message.content[0].text.strip()

        # Warn if response was cut off mid-generation
        if message.stop_reason == "max_tokens":
            print(f"    ⚠ Chunk {i+1}: response hit max_tokens limit — output may be truncated.")

        # Strip accidental markdown fences if present
        if response_text.startswith("```"):
            response_text = response_text.split("```")[1]
            if response_text.startswith("json"):
                response_text = response_text[4:]
            response_text = response_text.rstrip("`").strip()

        # Attempt to repair truncated JSON arrays (e.g. cut off mid-object)
        if not response_text.endswith("]"):
            last_brace = response_text.rfind("}")
            if last_brace != -1:
                response_text = response_text[:last_brace + 1] + "\n]"
                print(f"    ⚠ Chunk {i+1}: truncated JSON — auto-repaired by trimming to last complete object.")

        try:
            mcqs = json.loads(response_text)
            all_mcqs.extend(mcqs)
            print(f"    ✓ Chunk {i+1}: extracted {len(mcqs)} questions.")
        except json.JSONDecodeError as e:
            print(f"    ✗ Chunk {i+1}: JSON parse failed — {e}")
            print(f"    Raw response saved to chunk_{i+1}_raw.txt for inspection.")
            with open(f"chunk_{i+1}_raw.txt", "w", encoding="utf-8") as f:
                f.write(response_text)

        # Small delay to avoid rate limits
        if i < len(chunks) - 1:
            time.sleep(0.5)

    return all_mcqs


def chunk_text(text: str, max_chars: int = 6000, overlap_chars: int = 600) -> list[str]:
    """
    Split OCR text into overlapping chunks, split on question boundaries.

    OCR output rarely has double newlines. Instead we split on lines that
    look like the start of a new question (e.g. "42." or "Q42" or "42)"),
    falling back to single newlines if no such markers are found.
    Overlap rewinds ~overlap_chars so questions straddling a boundary
    appear fully in the next chunk. Duplicates removed by deduplicate_mcqs().
    """
    import re

    if len(text) <= max_chars:
        return [text]

    # Try to split on question-number boundaries first (most reliable for MCQ papers)
    q_boundary = re.compile(r'(?=(?:^|\n)\s*(?:Q\.?\s*)?\d{1,3}[.)\s])', re.MULTILINE)
    units = [u for u in q_boundary.split(text) if u.strip()]

    # Fall back to single-newline paragraphs if no question markers found
    if len(units) <= 1:
        units = [u for u in text.split("\n") if u.strip()]

    # Fall back further to double-newline paragraphs
    if len(units) <= 1:
        units = [u for u in text.split("\n\n") if u.strip()]

    chunks: list[str] = []
    current_units: list[str] = []
    current_len = 0
    i = 0

    while i < len(units):
        unit = units[i]
        unit_len = len(unit) + 1

        if current_len + unit_len > max_chars and current_units:
            chunks.append("\n".join(current_units).strip())

            # Rewind overlap
            overlap_budget = overlap_chars
            keep: list[str] = []
            for u in reversed(current_units):
                overlap_budget -= len(u) + 1
                keep.insert(0, u)
                if overlap_budget <= 0:
                    break

            current_units = keep
            current_len = sum(len(u) + 1 for u in current_units)
        else:
            current_units.append(unit)
            current_len += unit_len
            i += 1

    if current_units:
        chunks.append("\n".join(current_units).strip())

    return chunks


def deduplicate_mcqs(mcqs: list[dict]) -> list[dict]:
    """
    Remove duplicate questions produced by overlapping chunks.
    Primary dedup key: (section, q_no).
    Fallback key: question text (handles missing or non-unique q_no).
    First occurrence wins.
    """
    seen: set = set()
    unique: list[dict] = []
    for q in mcqs:
        q_no = q.get("q_no")
        section = q.get("section", "")
        if q_no is not None:
            key = (section, q_no)
        else:
            key = q.get("question", "")
        if key not in seen:
            seen.add(key)
            unique.append(q)
    return unique


# ─────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────

def main():
    # Step 1: OCR
    raw_text = extract_text_with_docai(PDF_PATH)

    # Optional: save raw OCR text for inspection
    with open("ocr_raw_output.txt", "w", encoding="utf-8") as f:
        f.write(raw_text)
    print("    Raw OCR text saved to 'ocr_raw_output.txt'")

    # Step 2: Structure
    mcqs_raw = structure_mcqs_with_claude(raw_text)

    # Step 3: Deduplicate (overlapping chunks can yield the same question twice)
    mcqs = deduplicate_mcqs(mcqs_raw)
    dupes = len(mcqs_raw) - len(mcqs)
    if dupes:
        print(f"    ℹ Removed {dupes} duplicate question(s) from overlapping chunks.")

    # Save final output
    with open(OUTPUT_JSON, "w", encoding="utf-8") as f:
        json.dump(mcqs, f, ensure_ascii=False, indent=2)

    print(f"\n✅ Done! {len(mcqs)} MCQs saved to '{OUTPUT_JSON}'")
    # Quick preview
    if mcqs:
        print("\n--- Preview of first question ---")
        print(json.dumps(mcqs[0], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()