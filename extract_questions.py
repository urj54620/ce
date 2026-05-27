"""
extract_questions.py
====================
Sends cleaned OCR text files to Claude and extracts structured MCQ questions.

Input  : D:/CECMS/PYPs_pdfs/DSSSB_tgt/ocr_cleaned_texts/   (or ocr_raw_texts/)
Output : D:/CECMS/PYPs_pdfs/DSSSB_tgt/extracted_questions/
           <stem>.json   — array of question objects per paper
           extraction_log.json — run summary

Each question object:
{
  "q_no":           int,
  "passage":        str | null,   // full shared passage/table/direction text
  "question_stem":  str,          // question text, lists, sub-statements preserved
  "option_a":       str | null,
  "option_b":       str | null,
  "option_c":       str | null,
  "option_d":       str | null,
  "correct_option": "a"|"b"|"c"|"d"|null,
  "has_image":      bool,         // true if question needs an image to be answerable
  "has_passage":    bool,         // true if passage field is non-null
  "subject_name":   str,          // section: GENERAL ABILITY, ARITHMETIC ABILITY, etc.
  "topic_name":     str | null    // LLM best-guess topic (Time & Work, Syllogism, etc.)
}

PAPER LAYOUT (all DSSSB TGT Tier-I papers follow this structure):
  Q1–20    : GENERAL ABILITY        (Reasoning / General Intelligence)
  Q21–40   : GENERAL ABILITY cont.  (same section)
  Q41–60   : ARITHMETIC ABILITY
  Q61–80   : GENERAL HINDI          (or TEST OF HINDI LANGUAGE...)
  Q81–100  : GENERAL ENGLISH        (or TEST OF ENGLISH LANGUAGE...)

  NOTE: Some papers have a subject-specific section replacing one block
  (e.g. NATURAL SCIENCE, SPECIAL EDUCATION). The LLM infers this from
  the section heading visible in the OCR text.

USAGE:
    # Process all files:
    python extract_questions.py "D:/CECMS/PYPs_pdfs/DSSSB_tgt/ocr_cleaned_texts"

    # Skip already-extracted files:
    python extract_questions.py <folder> --skip-existing

    # Single file:
    python extract_questions.py <folder> --file "filename.txt"

    # Dry run (show what would be processed):
    python extract_questions.py <folder> --dry-run

SETUP:
    .env file:
        ANTHROPIC_API_KEY=sk-ant-...
"""

import argparse
import json
import os
import re
import sys
import time
import traceback
from pathlib import Path

import anthropic
from dotenv import load_dotenv

load_dotenv()

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
if not ANTHROPIC_API_KEY:
    raise EnvironmentError("ANTHROPIC_API_KEY not set in environment or .env file")

# ─────────────────────────────────────────────
# CONSTANTS
# ─────────────────────────────────────────────

MODEL             = "claude-haiku-4-5-20251001"
MAX_TOKENS        = 16000
CHUNK_CHAR_LIMIT  = 12000   # ~3000 tokens input, ~50 questions per chunk
DELAY_BETWEEN     = 1.0     # seconds between API calls

# Section keywords used to recognise ALL-CAPS section headings in OCR text
_SECTION_KEYWORDS = re.compile(
    r'\b(GENERAL|ARITHMETIC|ARITHMETICAL|NUMERICAL|HINDI|ENGLISH|ABILITY|'
    r'AWARENESS|INTELLIGENCE|REASONING|SCIENCE|EDUCATION|COMPREHENSION|'
    r'LANGUAGE|TEST)\b', re.IGNORECASE
)

# Known OCR noise strings that look like headings but aren't section names
_HEADING_NOISE = {
    'DISCOVEREY', 'BAGI S', 'DISCOURTEOUS', 'TRACTABLE', 'CORRALLED',
    'MASAWA', 'CORO9', 'MATEROY HO', 'BOMBR', 'TIBA OMI', 'PARR',
    'TEA JARR', 'YATIRIA', 'IL S-P', 'QTM ORK MPI KNG ILF GJC',
    'TURAL SCIENCE', 'URAL SCIENCE', 'DSSSB TG', 'TITUT', 'GT HINDI',
    'DSSSB TGT SPECIAL EDI', 'DSSSB TGT NAT',
}


def detect_section_ranges(text: str) -> list[tuple[int, int, str]]:
    """
    Dynamically detect section ranges from OCR text.

    Scans for ALL-CAPS section headings (joining consecutive heading lines
    for multi-line headings like "GENERAL INTELLIGENCE AND / REASONING ABILITY"),
    then finds the first question number after each heading. Builds non-overlapping
    ranges: each section runs from its first q_no to the q_no before the next
    section starts (or 100 for the last section).

    Returns [(start_qno, end_qno, section_name), ...] sorted by start_qno.
    Falls back to empty list if no headings detected.
    """
    # Strip answers/hints so we only scan question text
    h = re.search(r'(?m)^[ \t]*HINTS?\s*[&AND]*\s*SOLUTIONS?[ \t]*$', text, re.IGNORECASE)
    a = re.search(r'(?m)^[ \t]*(?:ANSWERS?|ANSWER\s+SHEET)[ \t]*$', text, re.IGNORECASE)
    q_text = text[:h.start()].rstrip() if h else text
    q_text = q_text[:a.start()].rstrip() if a else q_text
    lines  = q_text.split('\n')

    def _is_heading(s: str) -> bool:
        return (bool(re.match(r'^[A-Z][A-Z\s\-&/]{3,}$', s))
                and not re.match(r'^\d', s)
                and len(s) >= 5
                and s not in _HEADING_NOISE
                and bool(_SECTION_KEYWORDS.search(s)))

    # Collect headings (joining consecutive ALL-CAPS lines)
    heading_positions: list[tuple[int, str]] = []
    i = 0
    while i < len(lines):
        s = lines[i].strip()
        if _is_heading(s):
            parts = [s]
            j = i + 1
            while j < len(lines) and _is_heading(lines[j].strip()):
                parts.append(lines[j].strip())
                j += 1
            heading_positions.append((i, ' '.join(parts)))
            i = j
        else:
            i += 1

    if not heading_positions:
        return []

    # For each heading, find first q_no that appears strictly after it
    # and before the next heading
    section_starts: list[tuple[int, str]] = []
    for hi, (h_line, h_name) in enumerate(heading_positions):
        next_h_line = heading_positions[hi + 1][0] if hi + 1 < len(heading_positions) else len(lines)
        for li in range(h_line + 1, next_h_line):
            m = re.match(r'^\s*(\d{1,3})\.\s*$|^\s*(\d{1,3})\.\s+\S', lines[li])
            if m:
                q_no = int(m.group(1) or m.group(2))
                if 1 <= q_no <= 100:
                    section_starts.append((q_no, h_name))
                    break

    if not section_starts:
        return []

    section_starts.sort(key=lambda x: x[0])

    # Build (start, end, name) triples
    ranges = []
    for i, (start, name) in enumerate(section_starts):
        end = section_starts[i + 1][0] - 1 if i + 1 < len(section_starts) else 100
        ranges.append((start, end, name))

    return ranges


def section_for_qno(q_no: int, ranges: list[tuple[int, int, str]]) -> str:
    """Return section name for a given q_no from a detected ranges list."""
    for start, end, name in ranges:
        if start <= q_no <= end:
            return name
    return ""


# ─────────────────────────────────────────────
# PRE-PROCESSING: Answer key + strip hints
# ─────────────────────────────────────────────

def extract_answer_key(text: str) -> dict:
    """
    Extract answer key from OCR text using regex.
    Handles formats: 1.(a)  1.(A)  1-a  22:(d)
    Scans from ANSWERS/ANSWER SHEET section to HINTS & SOLUTIONS.
    Returns {q_no: letter} for q_no 1-100.
    """
    answers_match = re.search(
        r'(?m)^[ \t]*(?:ANSWERS?|ANSWER\s+SHEET)[ \t]*$', text, re.IGNORECASE
    )
    hints_match = re.search(
        r'(?m)^[ \t]*HINTS?\s*[&AND]*\s*SOLUTIONS?[ \t]*$', text, re.IGNORECASE
    )

    if answers_match:
        start    = answers_match.start()
        end      = hints_match.start() if hints_match else len(text)
        key_text = text[start:end]
    else:
        key_text = text

    pattern    = re.compile(r'(?<!\d)(\d{1,3})[.:\-]\(?([a-dA-D])\)?(?!\w)')
    answer_key = {}
    for m in pattern.finditer(key_text):
        q_no = int(m.group(1))
        if 1 <= q_no <= 100:
            answer_key[q_no] = m.group(2).lower()

    return answer_key


def strip_hints_solutions(text: str) -> str:
    """Remove HINTS & SOLUTIONS section — not needed for extraction."""
    hints = re.search(
        r'(?m)^[ \t]*HINTS?\s*[&AND]*\s*SOLUTIONS?[ \t]*$', text, re.IGNORECASE
    )
    return text[:hints.start()].rstrip() if hints else text


def strip_answer_key_section(text: str) -> str:
    """Remove the ANSWERS block from the text sent to the LLM."""
    answers = re.search(
        r'(?m)^[ \t]*(?:ANSWERS?|ANSWER\s+SHEET)[ \t]*$', text, re.IGNORECASE
    )
    return text[:answers.start()].rstrip() if answers else text


# ─────────────────────────────────────────────
# CHUNKING
# ─────────────────────────────────────────────

def split_into_chunks(text: str, max_chars: int = CHUNK_CHAR_LIMIT) -> list[str]:
    """
    Split OCR text into chunks at question-number boundaries.
    Each chunk starts just before a question number line so the LLM
    always sees complete questions.
    Includes an overlap of ~1200 chars so that even long passage blocks
    at boundaries travel intact into the next chunk.
    """
    if len(text) <= max_chars:
        return [text]

    lines     = text.split("\n")
    q_start   = re.compile(r'^\s*\d{1,3}\.\s*$|^\s*\d{1,3}\.\s+\S')
    units: list[str] = []
    current:  list[str] = []

    for line in lines:
        if q_start.match(line) and current:
            units.append("\n".join(current))
            current = [line]
        else:
            current.append(line)
    if current:
        units.append("\n".join(current))

    if len(units) <= 3:
        units = [l for l in lines if l.strip()]

    chunks: list[str] = []
    current_units: list[str] = []
    current_len = 0
    overlap = 1200  # enough to cover long passage blocks at boundaries
    i = 0

    while i < len(units):
        unit     = units[i]
        unit_len = len(unit) + 1
        if current_len + unit_len > max_chars and current_units:
            chunks.append("\n".join(current_units).strip())
            budget = overlap
            keep: list[str] = []
            for u in reversed(current_units):
                budget -= len(u) + 1
                keep.insert(0, u)
                if budget <= 0:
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


# ─────────────────────────────────────────────
# LLM PROMPT
# ─────────────────────────────────────────────

SYSTEM_PROMPT = """\
You are an expert at parsing Indian competitive exam papers (DSSSB TGT Tier-I).
You receive raw OCR text from a scanned exam paper and must extract every
multiple-choice question into a structured JSON array.

PAPER STRUCTURE (standard DSSSB TGT):
  Q1-20   : GENERAL ABILITY (Reasoning / Intelligence)
  Q21-40  : GENERAL ABILITY (continued)
  Q41-60  : ARITHMETIC ABILITY
  Q61-80  : GENERAL HINDI  (or subject-specific e.g. NATURAL SCIENCE, SPECIAL EDUCATION)
  Q81-100 : GENERAL ENGLISH (or subject-specific continued)
  The ALL-CAPS heading in the text confirms the section. Use it.

OUTPUT FORMAT — return ONLY a valid JSON array, no preamble, no markdown fences:
[
  {
    "q_no": <int>,
    "passage": <string|null>,
    "question_stem": <string>,
    "option_a": <string|null>,
    "option_b": <string|null>,
    "option_c": <string|null>,
    "option_d": <string|null>,
    "correct_option": null,
    "has_image": <bool>,
    "has_passage": <bool>,
    "subject_name": <string>,
    "topic_name": <string|null>
  },
  ...
]

FIELD RULES:

q_no: The question number as an integer.

passage:
  - Include the FULL text of any shared passage, table, direction block, or
    stem that applies to a GROUP of questions (e.g. "Direction (58-60): The
    following table gives the savings...").
  - Copy the passage text verbatim, joining continuation lines with spaces.
  - For TABLE data: reconstruct as plain text preserving structure, e.g.:
      "Month | March | April | May\\nA    |  140  |  120  | 100\\nB    |  180  |  140  | 140"
  - Repeat the same passage text for EVERY question in that group.
  - null if the question stands alone.

question_stem:
  - The full question text. Join continuation lines with a space.
  - Preserve ALL formatting structure:
    * Roman numeral statements: keep "I. ... II. ... III. ..."
    * Labelled statements (P: Q: R: S:): keep as-is
    * Conclusions block: keep "Conclusions:\\nI. ...\\nII. ..."
    * Fill-in-blank with underline: preserve "____" or "........."
    * Math expressions: preserve as-is, e.g. "15 × 15 × 15 + 64 + 3 × 60 × 19"
  - Hindi text: copy Devanagari exactly as-is. Do NOT translate.
  - Do NOT include the passage text here if it belongs in passage field.
  - Do NOT include option lines here.

option_a / option_b / option_c / option_d:
  - Text after (a) / (b) / (c) / (d) — strip the (x) prefix.
  - Join multi-line option text with a space.
  - Preserve Hindi Devanagari exactly.
  - If options are on ONE line: "(a) X  (b) Y  (c) Z  (d) W" — split correctly.
  - If option text is a letter/number only (e.g. "(a) A", "(b) 18") — that IS the answer.
  - null if that option is missing from the OCR.

correct_option: Always null. Answers are merged from the answer key separately.

has_image:
  - true if the question requires an image/figure/diagram to be answerable.
  - Signs: options are "(a) Image 1 (b) Image 2...", garbled symbol text like
    "uэязV00210", "Il x / A + / O ||", or the question says "given figure",
    "following figure", "mirror image", "embedded figure", "folding paper",
    "Venn diagram" with NO actual diagram text present.
  - false otherwise.

has_passage:
  - true if and only if the passage field is non-null.

subject_name:
  - The most recent ALL-CAPS section heading seen before this question.
  - Use the FULL heading, joining two-line headings with a space:
    e.g. "GENERAL INTELLIGENCE AND REASONING ABILITY",
         "TEST OF HINDI LANGUAGE AND COMPREHENSION",
         "ARITHMETICAL AND NUMERICAL ABILITY".
  - Standard names: GENERAL ABILITY, ARITHMETIC ABILITY, GENERAL HINDI,
    GENERAL ENGLISH, GENERAL AWARENESS, NATURAL SCIENCE, SPECIAL EDUCATION.

topic_name:
  - Your best-guess topic WITHIN the subject. Be specific.
  - Examples:
      GENERAL ABILITY: "Series Completion", "Blood Relations", "Syllogism",
        "Direction Sense", "Venn Diagrams", "Coding-Decoding", "Seating Arrangement",
        "Analogy", "Odd One Out", "Figure Matrix", "Paper Folding"
      ARITHMETIC ABILITY: "Profit & Loss", "Simple Interest", "Time & Work",
        "Speed Distance Time", "Ratio & Proportion", "Data Interpretation",
        "Number Series", "Percentage", "Geometry", "Algebra"
      GENERAL HINDI: "मुहावरे", "विलोम शब्द", "पर्यायवाची", "वाक्य शुद्धि",
        "उपसर्ग-प्रत्यय", "संधि", "कारक", "अलंकार", "गद्यांश"
      GENERAL ENGLISH: "Error Spotting", "Fill in the Blank", "Synonyms",
        "Antonyms", "Sentence Improvement", "Para Jumbles", "Reading Comprehension",
        "Idioms & Phrases", "Spelling"
  - null if you cannot determine topic.

CRITICAL RULES:
1. Extract ONLY questions numbered 1–100 with four options. Skip answer key lines
   like "1.(a) 2.(b)" and hints/solutions text.
2. STOP at the ANSWERS / ANSWER SHEET / HINTS & SOLUTIONS section.
3. OCR QUIRK — question number may appear ALONE on its own line:
     "4."
     "Which of the following..."
   Treat them as ONE question.
4. OCR QUIRK — options may appear OUT OF ORDER or on SEPARATE lines due to
   two-column scanning. Reconstruct the correct (a)(b)(c)(d) order.
5. OCR QUIRK — some lines are garbled noise (reversed text, symbol fragments).
   Ignore lines that are clearly not question content.
6. Preserve Hindi Devanagari EXACTLY — do NOT translate, fix, or paraphrase.
7. For passage-based question groups, include the FULL passage in EVERY question
   of the group, not just the first one.
8. Return ONLY the JSON array. No explanation. No markdown. No preamble.
"""


def build_user_message(chunk: str, section_hint: str | None) -> str:
    hint = f"\n[SECTION CONTEXT: {section_hint}]\n\n" if section_hint else "\n\n"
    return f"Extract all MCQs from this exam paper text:{hint}{chunk}"


# ─────────────────────────────────────────────
# LLM CALL
# ─────────────────────────────────────────────

def call_claude(client: anthropic.Anthropic, user_text: str) -> str:
    """Call Claude and return the raw text response."""
    msg = client.messages.create(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_text}],
    )
    text = msg.content[0].text.strip()
    if msg.stop_reason == "max_tokens":
        print("    ⚠  Response hit max_tokens — may be truncated")
    # Strip accidental markdown fences
    if text.startswith("```"):
        text = text.split("```")[1]
        if text.startswith("json"):
            text = text[4:]
        text = text.rstrip("`").strip()
    return text


def safe_parse_array(text: str, label: str) -> list:
    """Parse JSON array, auto-repair if truncated."""
    if not text.endswith("]"):
        last = text.rfind("}")
        if last != -1:
            text = text[:last + 1] + "\n]"
            print(f"    ⚠  {label}: truncated JSON — auto-repaired")
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        print(f"    ✗  {label}: JSON parse failed — {e}")
        Path(f"{label}_raw.txt").write_text(text, encoding="utf-8")
        return []


# ─────────────────────────────────────────────
# DEDUPLICATION
# ─────────────────────────────────────────────

def _completeness_score(q: dict) -> int:
    """Score a question by completeness — used to pick the best version when
    the same q_no appears in multiple chunks due to overlap."""
    score = 0
    if q.get("question_stem"):      score += 10
    if q.get("option_a"):           score += 3
    if q.get("option_b"):           score += 3
    if q.get("option_c"):           score += 3
    if q.get("option_d"):           score += 3
    if q.get("passage"):            score += 5
    if q.get("topic_name"):         score += 1
    stem = q.get("question_stem") or ""
    if len(stem) < 15:              score -= 5   # penalise partial extractions
    return score


def deduplicate(questions: list) -> list:
    """
    Remove duplicates from overlapping chunks.

    Dedup key: q_no ALONE — not (subject_name, q_no), because the same question
    can receive different subject_name values in different chunks depending on
    which section heading was visible in that chunk.

    When the same q_no appears more than once, keep the MORE COMPLETE version:
    the one with more non-null fields and a longer question_stem. This gracefully
    handles partially-split questions at chunk boundaries.
    """
    best: dict = {}  # q_no → best (most complete) question seen

    for q in questions:
        q_no = q.get("q_no")
        if q_no is None:
            continue
        if q_no not in best:
            best[q_no] = q
        else:
            if _completeness_score(q) > _completeness_score(best[q_no]):
                best[q_no] = q

    # Return in original order, de-duped
    seen:   set  = set()
    unique: list = []
    for q in questions:
        q_no = q.get("q_no")
        if q_no is not None and q_no not in seen:
            seen.add(q_no)
            unique.append(best[q_no])

    return unique


def post_process(questions: list, answer_key: dict,
                 section_ranges: list | None = None) -> list:
    """
    1. Merge correct_option from regex-extracted answer key.
    2. Fix subject_name using dynamically detected section_ranges.
       - If ranges were detected: always use them (authoritative from the paper itself).
       - If no ranges detected: keep whatever the LLM assigned.
    3. Ensure has_passage matches passage field.
    4. Sort by q_no.
    """
    for q in questions:
        q_no = q.get("q_no")

        # Merge answer key
        if q_no and q_no in answer_key:
            q["correct_option"] = answer_key[q_no]

        # Fix subject_name from detected section ranges
        if section_ranges and q_no:
            correct_subj = section_for_qno(q_no, section_ranges)
            if correct_subj:
                q["subject_name"] = correct_subj
        elif not q.get("subject_name") or len(q.get("subject_name","")) < 4:
            # No ranges detected — keep LLM value, but fix blank/garbled ones
            q["subject_name"] = q.get("subject_name") or ""

        # Ensure has_passage is consistent with passage field
        q["has_passage"] = bool(q.get("passage"))

        # Ensure has_image is boolean
        q["has_image"] = bool(q.get("has_image", False))

        # Ensure correct_option is lowercase or null
        co = q.get("correct_option")
        if co:
            q["correct_option"] = co.lower()

    questions.sort(key=lambda q: q.get("q_no") or 0)
    return questions


# ─────────────────────────────────────────────
# EXTRACT ONE FILE
# ─────────────────────────────────────────────

def extract_file(txt_path: Path, client: anthropic.Anthropic) -> list:
    """
    Full extraction pipeline for one OCR text file.
    Returns list of question dicts.
    """
    raw_text = txt_path.read_text(encoding="utf-8")

    # Step 1: Detect section ranges from this paper's headings
    section_ranges = detect_section_ranges(raw_text)
    if section_ranges:
        print(f"    Sections detected:")
        for s, e, n in section_ranges:
            print(f"      Q{s:3d}-Q{e:3d}  {n}")
    else:
        print("    ⚠  No section headings detected — subject_name will rely on LLM only")

    # Step 2: Extract answer key (full text including key section)
    answer_key = extract_answer_key(raw_text)
    print(f"    Answer key: {len(answer_key)} answers parsed by regex")

    # Step 2: Prepare questions-only text for LLM
    q_text = strip_hints_solutions(raw_text)
    q_text = strip_answer_key_section(q_text)

    # Step 3: Split into chunks
    chunks = split_into_chunks(q_text)
    print(f"    Split into {len(chunks)} chunk(s)")

    all_questions: list = []

    for ci, chunk in enumerate(chunks):
        # Build section context hint for this chunk
        q_nos_in_chunk = [
            int(m.group(1))
            for m in re.finditer(r'(?m)^\s*(\d{1,3})\.', chunk)
            if 1 <= int(m.group(1)) <= 100
        ]
        if q_nos_in_chunk and section_ranges:
            sections = sorted({section_for_qno(n, section_ranges) for n in q_nos_in_chunk
                                if section_for_qno(n, section_ranges)})
            section_hint = ", ".join(sections) if sections else None
        elif q_nos_in_chunk:
            section_hint = None  # no ranges detected, LLM infers from headings
        else:
            section_hint = None

        label = f"chunk_{ci+1}"
        print(f"    {label}: {len(chunk):,} chars"
              + (f"  [{section_hint}]" if section_hint else ""), end=" ... ", flush=True)

        user_msg = build_user_message(chunk, section_hint)

        # Retry up to 3 times on transient API errors
        response  = None
        for attempt in range(3):
            try:
                response = call_claude(client, user_msg)
                break
            except Exception as api_err:
                err_str = str(api_err)
                if attempt < 2 and any(x in err_str.lower() for x in
                        ["overloaded", "rate_limit", "timeout", "529", "529"]):
                    wait = (attempt + 1) * 10
                    print(f"\n    ⚠  API error ({err_str[:60]}), retrying in {wait}s ...",
                          end=" ", flush=True)
                    time.sleep(wait)
                else:
                    print(f"\n    ✗  chunk_{ci+1} failed: {api_err}")
                    traceback.print_exc()
                    break

        if response is None:
            print(f"SKIPPED (API error)")
        else:
            questions = safe_parse_array(response, label)
            all_questions.extend(questions)
            print(f"{len(questions)} questions")

        if ci < len(chunks) - 1:
            time.sleep(DELAY_BETWEEN)

    # Step 4: Deduplicate
    before = len(all_questions)
    all_questions = deduplicate(all_questions)
    if before > len(all_questions):
        print(f"    Deduped: {before} → {len(all_questions)}")

    # Step 5: Post-process
    all_questions = post_process(all_questions, answer_key, section_ranges)

    # Report answer coverage
    answered = sum(1 for q in all_questions if q.get("correct_option"))
    missing_ans = [q["q_no"] for q in all_questions if not q.get("correct_option")]
    print(f"    Questions: {len(all_questions)}  |  Answers merged: {answered}/{len(all_questions)}")
    if missing_ans:
        print(f"    Missing answers: {missing_ans}")

    return all_questions


# ─────────────────────────────────────────────
# BATCH RUNNER
# ─────────────────────────────────────────────

def batch_extract(
    input_folder:  str,
    output_dir:    str | None = None,
    skip_existing: bool = False,
    dry_run:       bool = False,
    single_file:   str | None = None,
) -> None:

    in_path = Path(input_folder)
    if not in_path.exists():
        print(f"ERROR: Input folder not found: {in_path}")
        sys.exit(1)

    if output_dir:
        out_path = Path(output_dir)
    else:
        out_path = in_path.parent / "extracted_questions"

    if single_file:
        # Accept filename with or without .txt extension
        candidate = Path(single_file)
        if not candidate.suffix:
            candidate = candidate.with_suffix(".txt")

        target = in_path / candidate.name
        if not target.exists():
            # Fuzzy fallback: normalise whitespace and try to match
            # (handles PowerShell collapsing double-spaces, etc.)
            import unicodedata
            def normalise(s: str) -> str:
                s = unicodedata.normalize("NFKC", s)
                return re.sub(r"\s+", " ", s).strip().lower()

            needle = normalise(candidate.stem)
            all_txts = sorted(in_path.glob("*.txt"))
            match = next(
                (f for f in all_txts if normalise(f.stem) == needle),
                None
            )
            if match is None:
                # Partial match on first 25 normalised chars
                match = next(
                    (f for f in all_txts if needle[:25] in normalise(f.stem)),
                    None
                )
            if match:
                target = match
                print(f"  (matched: {target.name})")
            else:
                print(f"ERROR: File not found: {target}")
                print(f"  Available files in {in_path}:")
                for f in all_txts:
                    print(f"    {f.name}")
                sys.exit(1)

        txt_files = [target]
    else:
        txt_files = sorted(in_path.glob("*.txt"))

    if not txt_files:
        print(f"No .txt files found in: {in_path}")
        sys.exit(0)

    print(f"{'[DRY RUN] ' if dry_run else ''}Extracting questions from "
          f"{len(txt_files)} file(s)")
    print(f"  Input  : {in_path}")
    print(f"  Output : {out_path}")
    print(f"  Model  : {MODEL}")
    print()

    if not dry_run:
        out_path.mkdir(parents=True, exist_ok=True)
        client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)

    results: list[dict] = []
    log_path = out_path / "extraction_log.json"

    for idx, txt_path in enumerate(txt_files, 1):
        json_path = out_path / f"{txt_path.stem}.json"
        print(f"[{idx:2d}/{len(txt_files)}] {txt_path.name}")

        if skip_existing and json_path.exists():
            existing = json.loads(json_path.read_text(encoding="utf-8"))
            print(f"         → SKIPPED ({len(existing)} questions already extracted)")
            results.append({"file": txt_path.name, "status": "skipped",
                            "questions": len(existing)})
            print()
            continue

        if dry_run:
            text  = txt_path.read_text(encoding="utf-8")
            chars = len(text)
            chunks = split_into_chunks(strip_answer_key_section(
                      strip_hints_solutions(text)))
            print(f"         → would process: {chars:,} chars, "
                  f"{len(chunks)} chunk(s)")
            results.append({"file": txt_path.name, "status": "dry_run",
                            "chunks": len(chunks)})
            print()
            continue

        t_start = time.time()
        try:
            questions = extract_file(txt_path, client)

            # Save JSON
            json_path.write_text(
                json.dumps(questions, ensure_ascii=False, indent=2),
                encoding="utf-8"
            )
            elapsed = time.time() - t_start
            print(f"         → {json_path.name}  "
                  f"({len(questions)} questions, {elapsed:.0f}s)")

            results.append({
                "file":      txt_path.name,
                "status":    "ok",
                "questions": len(questions),
                "answered":  sum(1 for q in questions if q.get("correct_option")),
                "has_image": sum(1 for q in questions if q.get("has_image")),
                "seconds":   round(elapsed),
            })

        except Exception as exc:
            elapsed = time.time() - t_start
            print(f"         → FAILED after {elapsed:.0f}s: {exc}")
            traceback.print_exc()
            results.append({"file": txt_path.name, "status": "failed",
                            "error": str(exc)})

        # Save log after each file so progress is preserved
        if not dry_run:
            log_path.write_text(
                json.dumps(results, ensure_ascii=False, indent=2),
                encoding="utf-8"
            )

        print()
        if idx < len(txt_files):
            time.sleep(DELAY_BETWEEN)

    # ── Summary ──────────────────────────────────────────────
    ok      = [r for r in results if r["status"] == "ok"]
    failed  = [r for r in results if r["status"] == "failed"]
    skipped = [r for r in results if r["status"] == "skipped"]

    print("─" * 60)
    print("EXTRACTION COMPLETE")
    print(f"  ✅  Processed : {len(ok)}")
    if skipped:
        print(f"  ⏭   Skipped   : {len(skipped)}")
    if failed:
        print(f"  ❌  Failed    : {len(failed)}")
        for r in failed:
            print(f"       {r['file']}: {r.get('error','')}")
    if ok:
        total_q  = sum(r["questions"] for r in ok)
        total_an = sum(r.get("answered", 0) for r in ok)
        total_im = sum(r.get("has_image", 0) for r in ok)
        print(f"  Total questions  : {total_q:,}")
        print(f"  Answers merged   : {total_an:,} / {total_q:,}")
        print(f"  Image questions  : {total_im:,}")
    print(f"  Output folder    : {out_path}")
    if not dry_run:
        print(f"  Log              : {log_path}")
    print("─" * 60)


# ─────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Extract structured MCQ questions from cleaned OCR text files."
    )
    parser.add_argument(
        "input_folder",
        help="Folder containing cleaned .txt OCR files"
    )
    parser.add_argument(
        "--output-dir", default=None,
        help="Output folder for .json files "
             "(default: <input_folder>/../extracted_questions/)"
    )
    parser.add_argument(
        "--skip-existing", action="store_true",
        help="Skip files whose .json output already exists"
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Show what would be processed without calling the API"
    )
    parser.add_argument(
        "--file", default=None,
        help="Process a single file by name (e.g. myfile.txt)"
    )
    args = parser.parse_args()

    batch_extract(
        input_folder=args.input_folder,
        output_dir=args.output_dir,
        skip_existing=args.skip_existing,
        dry_run=args.dry_run,
        single_file=args.file,
    )