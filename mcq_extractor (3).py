"""
MCQ Extractor Pipeline
======================
Step 1: Google Document AI (OCR)  — extracts raw text from scanned PDF
Step 2: Regex                      — extracts answer key directly (no Claude needed)
Step 3: Claude Haiku               — structures questions-only text into clean MCQ JSON

OCR QUIRKS THIS SCRIPT HANDLES:
- No double newlines — Document AI uses single \\n throughout
- Question numbers sometimes appear alone on their own line:
      "4."
      "Which of the following..."   <- number and text are separate lines
- Answer key format: "1.(a) 2.(a) 3.(b) ..."  — parseable with regex
- Hints & Solutions section after answer key — stripped before sending to Claude

SETUP:
    pip install google-cloud-documentai anthropic python-dotenv

    Create a .env file:
    --------------------------------------------------------
    GOOGLE_APPLICATION_CREDENTIALS=path/to/service_account.json
    GCP_PROJECT_ID=your-gcp-project-id
    GCP_LOCATION=us
    PROCESSOR_ID=your-processor-id
    ANTHROPIC_API_KEY=sk-ant-...
    PDF_PATH=input.pdf
    OUTPUT_JSON=mcqs_output.json
    --------------------------------------------------------
"""

import os
import re
import json
import time

from dotenv import load_dotenv
from google.api_core.client_options import ClientOptions
from google.cloud import documentai
import anthropic

load_dotenv()

# ─────────────────────────────────────────────
# CONFIGURATION
# ─────────────────────────────────────────────

GCP_PROJECT_ID    = os.getenv("GCP_PROJECT_ID")
GCP_LOCATION      = os.getenv("GCP_LOCATION", "us")
PROCESSOR_ID      = os.getenv("PROCESSOR_ID")
PDF_PATH          = os.getenv("PDF_PATH", "input.pdf")
OUTPUT_JSON       = os.getenv("OUTPUT_JSON", "mcqs_output.json")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")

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

def _block_text(document_text: str, block) -> str:
    """Extract the text for a Document AI block via its text anchor segments."""
    text = ""
    for seg in block.layout.text_anchor.text_segments:
        text += document_text[seg.start_index: seg.end_index]
    return text.strip()


def _block_top_left(block):
    """Return (top_y, left_x) of a block's bounding polygon (normalised 0–1)."""
    verts = block.layout.bounding_poly.normalized_vertices
    if not verts:
        return (0.0, 0.0)
    top_y  = min(v.y for v in verts)
    left_x = min(v.x for v in verts)
    return (top_y, left_x)


def _detect_column_split(left_xs: list) -> float:
    """
    Dynamically detect the x-coordinate boundary between left and right columns.

    Works by finding the largest gap between consecutive sorted left_x values
    across all blocks on a page. That gap is the column gutter — its midpoint
    is the split threshold.

    Handles skewed pages, off-centre gutters, and uneven margins correctly,
    unlike a hardcoded 0.5 split.

    Falls back to 0.5 if:
    - Fewer than 2 blocks exist (can't detect a gap)
    - The largest gap is < 0.1 (likely a single-column page or header area)
    """
    if len(left_xs) < 2:
        return 0.5

    sorted_xs = sorted(set(left_xs))  # deduplicate before gap search
    if len(sorted_xs) < 2:
        return 0.5

    gaps = [
        (sorted_xs[i + 1] - sorted_xs[i], sorted_xs[i], sorted_xs[i + 1])
        for i in range(len(sorted_xs) - 1)
    ]
    max_gap, gap_lo, gap_hi = max(gaps, key=lambda g: g[0])

    # If the gap is too small, treat as single-column and return 0.5
    if max_gap < 0.10:
        return 0.5

    split = (gap_lo + gap_hi) / 2
    return split


def extract_text_with_docai(pdf_path: str) -> str:
    """
    Send PDF to Google Document AI and return text reconstructed in
    correct reading order for multi-column layouts.

    The default document.text string is produced by reading the page
    row-by-row across both columns, interleaving content from column 1
    and column 2. This function instead:
      1. Iterates over document.pages[].blocks (each block is a paragraph)
      2. Sorts blocks by (page_number, top_y, left_x) of their bounding box
      3. Concatenates block text in that order

    This gives column-1-top → column-1-bottom → column-2-top → column-2-bottom
    reading order, which is correct for typical two-column exam papers.
    """
    print(f"[1/3] Sending '{pdf_path}' to Document AI OCR...")

    api_endpoint = (
        "documentai.googleapis.com"
        if GCP_LOCATION == "us"
        else f"{GCP_LOCATION}-documentai.googleapis.com"
    )
    client = documentai.DocumentProcessorServiceClient(
        client_options=ClientOptions(api_endpoint=api_endpoint)
    )
    processor_name = client.processor_path(GCP_PROJECT_ID, GCP_LOCATION, PROCESSOR_ID)

    with open(pdf_path, "rb") as f:
        pdf_bytes = f.read()

    result = client.process_document(request=documentai.ProcessRequest(
        name=processor_name,
        raw_document=documentai.RawDocument(content=pdf_bytes, mime_type="application/pdf")
    ))

    document = result.document

    # Collect all blocks across all pages with their sort key.
    # Sort key: (page_index, column_band, top_y)
    #
    # column_band is detected DYNAMICALLY per page rather than using a
    # hardcoded 0.5 split. Pages can be slightly skewed, have uneven margins,
    # or a gutter that isn't perfectly centred — a fixed split would
    # misclassify blocks in those cases.
    #
    # Detection method: collect all block left_x values for the page, sort them,
    # find the LARGEST GAP between consecutive values — that gap is the column
    # gutter. The midpoint of that gap is the column split threshold.
    # Falls back to 0.5 if the page appears to be single-column (gap < 0.1).

    all_blocks = []
    for page_idx, page in enumerate(document.pages):
        # Gather left_x for all blocks on this page
        left_xs = []
        page_blocks = []
        for block in page.blocks:
            top_y, left_x = _block_top_left(block)
            left_xs.append(left_x)
            page_blocks.append((top_y, left_x, block))

        # Detect column split dynamically
        col_split = _detect_column_split(left_xs)

        for top_y, left_x, block in page_blocks:
            col_band = 0 if left_x < col_split else 1
            all_blocks.append((page_idx, col_band, top_y, block))

    all_blocks.sort(key=lambda t: (t[0], t[1], t[2]))

    lines = []
    for _, _, _, block in all_blocks:
        block_text = _block_text(document.text, block)
        if block_text:
            lines.append(block_text)

    text = "\n".join(lines)
    print(f"    ✓ OCR complete. {len(text):,} chars, {len(lines):,} blocks reconstructed in column order.")
    print(f"    ℹ (Raw document.text was {len(document.text):,} chars — column-sorted text may differ in ordering)")
    return text


# ─────────────────────────────────────────────
# STEP 2 — Regex answer key extraction
# ─────────────────────────────────────────────

def extract_answer_key_regex(raw_text: str) -> dict:
    """
    Extract answer key with regex — no Claude call needed.

    Handles formats common in DSSSB / SSC / similar papers:
      1.(a)  1.(A)  1-a  1. a  22:(d)
    Looks only inside the ANSWERS section (between ANSWERS and HINTS & SOLUTIONS).
    """
    answers_match = re.search(r'\bANSWERS?\b', raw_text, re.IGNORECASE)
    hints_match   = re.search(r'\bHINTS?\s*[&AND]*\s*SOLUTIONS?\b', raw_text, re.IGNORECASE)

    if answers_match:
        start    = answers_match.start()
        end      = hints_match.start() if hints_match else len(raw_text)
        key_text = raw_text[start:end]
        print(f"    ✓ ANSWERS section found (chars {start:,}–{end:,}).")
    else:
        key_text = raw_text
        print("    ⚠ No ANSWERS section found — scanning full text.")

    # Match: 1.(a)  1.(A)  1-a  1. a  22:(d)
    pattern    = re.compile(r'(?<!\d)(\d{1,3})[.:\-]\(?([a-dA-D])\)?(?!\w)')
    answer_key = {}
    for m in pattern.finditer(key_text):
        q_no = int(m.group(1))
        if 1 <= q_no <= 500:
            answer_key[q_no] = m.group(2).lower()

    print(f"    ✓ Answer key: {len(answer_key)} answers extracted by regex.")
    return answer_key


# ─────────────────────────────────────────────
# STEP 3 — Claude Haiku: questions only
# ─────────────────────────────────────────────

SYSTEM_PROMPT = """You are an expert at parsing Indian competitive exam papers.
You receive raw OCR text — one item per line, no blank lines between items.

YOUR ONLY JOB: extract the original MCQ questions and return a valid JSON array.

CRITICAL OCR QUIRK — question numbers often appear ALONE on their own line:
    "4."
    "Which of the following regarding earthquake is correct?"
    "(a) Both I and II"
    "(b) Only II"
    "(c) Only I"
    "(d) Neither I nor II"
Treat the number line + following text as ONE question (q_no=4 here).

Each element of the JSON array must use this exact schema:
{
  "q_no": <int>,
  "section": <string>,   // The most recent ALL-CAPS section heading (e.g. GENERAL AWARENESS)
  "question": <string>,  // Full question text; join continuation lines with a space
  "options": {
    "a": <string>,
    "b": <string>,
    "c": <string>,
    "d": <string>
  },
  "answer": null         // Always null — answers are added from the key separately
}

STRICT RULES:
1. Only extract items that have a question number AND exactly four options (a/b/c/d).
2. STOP if you encounter "ANSWERS" or "HINTS & SOLUTIONS" — nothing after is a question.
3. Do NOT extract answer-key lines like "1.(a) 2.(b) 3.(c)" as questions.
4. Do NOT extract explanation or calculation lines.
5. Section = the most recent ALL-CAPS heading seen before this question.
6. Preserve Hindi / garbled OCR text exactly — do not guess or translate.
7. Return ONLY the JSON array. No markdown fences. No preamble.
"""


def _call_claude(client: anthropic.Anthropic, user: str, max_tokens: int = 8000) -> str:
    """Call Claude Haiku, strip markdown fences, return text."""
    msg  = client.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=max_tokens,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user}]
    )
    text = msg.content[0].text.strip()
    if msg.stop_reason == "max_tokens":
        print("    ⚠ Response hit max_tokens — output may be truncated.")
    if text.startswith("```"):
        text = text.split("```")[1]
        if text.startswith("json"):
            text = text[4:]
        text = text.rstrip("`").strip()
    return text


def _safe_parse_array(text: str, label: str) -> list:
    """Parse JSON array; trim to last complete object if truncated."""
    if not text.endswith("]"):
        last = text.rfind("}")
        if last != -1:
            text = text[:last + 1] + "\n]"
            print(f"    ⚠ {label}: truncated — auto-repaired.")
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        print(f"    ✗ {label}: JSON parse failed — {e}")
        with open(f"{label.replace(' ', '_')}_raw.txt", "w", encoding="utf-8") as f:
            f.write(text)
        return []


def strip_hints_and_solutions(raw_text: str) -> str:
    """Remove everything from HINTS & SOLUTIONS onwards before sending to Claude."""
    hints = re.search(r'\bHINTS?\s*[&AND]*\s*SOLUTIONS?\b', raw_text, re.IGNORECASE)
    if hints:
        trimmed = raw_text[:hints.start()]
        removed = len(raw_text) - len(trimmed)
        print(f"    ✓ Stripped Hints & Solutions ({removed:,} chars removed).")
        return trimmed
    return raw_text


def chunk_text(text: str, max_chars: int = 6000, overlap_chars: int = 600) -> list:
    """
    Split OCR text into overlapping chunks grouped by question.

    Groups lines into units — each unit starts at a question-number line
    (either a lone "4." line, or "4. Which of the..."). Overlap rewinds
    ~600 chars so questions split at a chunk boundary appear fully in
    the next chunk. Duplicates are removed afterwards by deduplicate_mcqs().
    """
    if len(text) <= max_chars:
        return [text]

    lines   = text.split("\n")
    q_start = re.compile(r'^\s*\d{1,3}\.\s*$|^\s*\d{1,3}\.\s+\S')

    # Group lines into question-units
    units: list = []
    current: list = []
    for line in lines:
        if q_start.match(line) and current:
            units.append("\n".join(current))
            current = [line]
        else:
            current.append(line)
    if current:
        units.append("\n".join(current))

    # Fallback: if grouping gave too few units, use individual lines
    if len(units) <= 3:
        units = [l for l in lines if l.strip()]

    # Pack units into max_chars chunks with overlap rewind
    chunks: list        = []
    current_units: list = []
    current_len         = 0
    i                   = 0

    while i < len(units):
        unit     = units[i]
        unit_len = len(unit) + 1

        if current_len + unit_len > max_chars and current_units:
            chunks.append("\n".join(current_units).strip())

            overlap_budget = overlap_chars
            keep: list     = []
            for u in reversed(current_units):
                overlap_budget -= len(u) + 1
                keep.insert(0, u)
                if overlap_budget <= 0:
                    break

            current_units = keep
            current_len   = sum(len(u) + 1 for u in current_units)
        else:
            current_units.append(unit)
            current_len += unit_len
            i += 1

    if current_units:
        chunks.append("\n".join(current_units).strip())

    return chunks


def structure_mcqs_with_claude(raw_text: str) -> list:
    """Strip noise, chunk, send to Claude, collect results."""
    print("[3/3] Structuring MCQs with Claude Haiku...")
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)

    q_text = strip_hints_and_solutions(raw_text)
    chunks = chunk_text(q_text, max_chars=6000)
    print(f"    ℹ Text split into {len(chunks)} chunk(s).")
    all_mcqs: list = []

    for i, chunk in enumerate(chunks):
        print(f"    Processing chunk {i+1}/{len(chunks)} ({len(chunk):,} chars)...")
        response = _call_claude(
            client,
            f"Extract all MCQs from this exam paper text:\n\n{chunk}"
        )
        mcqs = _safe_parse_array(response, f"chunk_{i+1}")
        all_mcqs.extend(mcqs)
        print(f"    ✓ Chunk {i+1}: {len(mcqs)} questions extracted.")
        if i < len(chunks) - 1:
            time.sleep(0.5)

    return all_mcqs


def deduplicate_mcqs(mcqs: list) -> list:
    """Remove duplicates from overlapping chunks. Key = (section, q_no)."""
    seen:   set  = set()
    unique: list = []
    for q in mcqs:
        q_no = q.get("q_no")
        key  = (q.get("section", ""), q_no) if q_no is not None else q.get("question", "")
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
    with open("ocr_raw_output.txt", "w", encoding="utf-8") as f:
        f.write(raw_text)
    print("    Raw OCR text saved to 'ocr_raw_output.txt'")

    # Step 2: Answer key via regex (fast, accurate)
    print("[2/3] Extracting answer key with regex...")
    answer_key = extract_answer_key_regex(raw_text)

    # Step 3: Questions via Claude
    mcqs_raw = structure_mcqs_with_claude(raw_text)

    # Deduplicate
    mcqs  = deduplicate_mcqs(mcqs_raw)
    dupes = len(mcqs_raw) - len(mcqs)
    if dupes:
        print(f"    ℹ Removed {dupes} duplicate(s) from overlapping chunks.")

    # Merge answer key (regex answers win)
    merged = 0
    for q in mcqs:
        q_no = q.get("q_no")
        if q_no and q_no in answer_key:
            q["answer"] = answer_key[q_no]
            merged += 1
    print(f"    ✓ Merged {merged}/{len(mcqs)} answers from answer key.")

    # Warn about unanswered questions
    no_answer = [q["q_no"] for q in mcqs if not q.get("answer")]
    if no_answer:
        print(f"    ⚠ {len(no_answer)} question(s) still have no answer: {no_answer}")

    # Save
    mcqs.sort(key=lambda q: q.get("q_no") or 0)
    with open(OUTPUT_JSON, "w", encoding="utf-8") as f:
        json.dump(mcqs, f, ensure_ascii=False, indent=2)

    print(f"\n✅ Done! {len(mcqs)} MCQs saved to '{OUTPUT_JSON}'")

    if mcqs:
        print("\n--- Preview: first question ---")
        print(json.dumps(mcqs[0], ensure_ascii=False, indent=2))
        print("\n--- Preview: last question ---")
        print(json.dumps(mcqs[-1], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
