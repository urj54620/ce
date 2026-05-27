"""
extract_questions_gemini.py
===========================
Extracts structured MCQ questions from OCR text files using Gemini Flash.

Handles TWO paper formats:
  FORMAT A — DSSSB TGT (2-column papers, previously used):
    • 100 questions per paper
    • Options: (a) (b) (c) (d)
    • Answer key: N.(a) / N.(b) format
    • Sections: GENERAL ABILITY, ARITHMETIC ABILITY, GENERAL HINDI, GENERAL ENGLISH

  FORMAT B — DSSSB 3-column Kiran papers (NEW):
    • 200 questions per paper
    • Options: (1) (2) (3) (4)  — map to option_a/b/c/d
    • Answer key: N. (1) / N. (2) / N. (3) / N. (4) format
    • Sections vary: MENTAL ABILITY, GENERAL AWARENESS, GENERAL INTELLIGENCE
                     AND REASONING ABILITY, ARITHMETICAL AND NUMERICAL ABILITY, etc.
    • May have truncated option text due to 3-col OCR cropping
    • Answer key may contain * for bonus/invalid questions (mapped to null)
    • Answer key uses | as separator between entries (ignored)

Format is auto-detected from the OCR text.

Input  : folder containing cleaned OCR .txt files
Output : folder/extracted_questions/<stem>.json + extraction_log.json

USAGE:
    python extract_questions_gemini.py "D:/CECMS/.../ocr_cleaned_texts"
    python extract_questions_gemini.py <folder> --skip-existing
    python extract_questions_gemini.py <folder> --file "filename.txt"
    python extract_questions_gemini.py <folder> --dry-run

SETUP (.env):
    GEMINI_API_KEY=AIzaSy...
"""

import argparse
import json
import os
import re
import sys
import time
import traceback
import unicodedata
from pathlib import Path

from google import genai
from google.genai import types as genai_types
from dotenv import load_dotenv

load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
if not GEMINI_API_KEY:
    raise EnvironmentError("GEMINI_API_KEY not set in .env file")

_client = genai.Client(api_key=GEMINI_API_KEY)

# ─────────────────────────────────────────────
# CONSTANTS
# ─────────────────────────────────────────────

MODEL            = "gemini-3.1-flash-lite-preview"
CHUNK_CHAR_LIMIT = 12000
DELAY_BETWEEN    = 1.0

# Option number → letter mapping for (1-4) format papers
OPT_NUM_TO_LETTER = {"1": "a", "2": "b", "3": "c", "4": "d"}


# ─────────────────────────────────────────────
# FORMAT DETECTION
# ─────────────────────────────────────────────

def detect_format(text: str) -> str:
    """
    Auto-detect paper format from OCR text.
    Returns 'ab' for (a-d) option format or '14' for (1-4) option format.
    """
    # Count option lines in each format
    lines   = text.split("\n")
    cnt_14  = sum(1 for l in lines if re.match(r'^\s*\([1-4]\)\s+\S', l.strip()))
    cnt_ab  = sum(1 for l in lines if re.match(r'^\s*\([a-dA-D]\)\s+\S', l.strip()))
    # Also count inline options
    cnt_14 += sum(1 for l in lines if re.search(r'\(1\).*\(2\).*\(3\)', l))
    cnt_ab += sum(1 for l in lines if re.search(r'\(a\).*\(b\).*\(c\)', l))
    return "14" if cnt_14 > cnt_ab else "ab"


def max_question_number(text: str) -> int:
    """Detect whether this paper has 100 or 200 questions."""
    q_nos = {int(m.group(1))
             for l in text.split("\n")
             for m in [re.match(r'^\s*(\d{1,3})\.\s', l.strip())]
             if m and int(m.group(1)) <= 210}
    if not q_nos:
        return 100
    mx = max(q_nos)
    return 200 if mx > 120 else 100


# ─────────────────────────────────────────────
# SECTION DETECTION
# ─────────────────────────────────────────────

_SECTION_KEYWORDS = re.compile(
    r'\b(GENERAL|MENTAL|ARITHMETIC|ARITHMETICAL|NUMERICAL|QUANTITATIVE|'
    r'ANALYTICAL|HINDI|ENGLISH|ABILITY|AWARENESS|INTELLIGENCE|REASONING|'
    r'SCIENCE|EDUCATION|COMPREHENSION|LANGUAGE|TEST|KNOWLEDGE)\b',
    re.IGNORECASE
)

_HEADING_NOISE = {
    # TGT paper noise
    'DISCOVEREY', 'BAGI S', 'DISCOURTEOUS', 'TRACTABLE', 'CORRALLED',
    'MASAWA', 'CORO9', 'MATEROY HO', 'BOMBR', 'TIBA OMI', 'PARR',
    'TEA JARR', 'YATIRIA', 'IL S-P', 'QTM ORK MPI KNG ILF GJC',
    'TURAL SCIENCE', 'URAL SCIENCE', 'DSSSB TG', 'TITUT', 'GT HINDI',
    'DSSSB TGT SPECIAL EDI', 'DSSSB TGT NAT',
    # 3-col Kiran paper noise
    'SOLVED PAPE', 'KIRAN INSTITUTE OF', 'CAREER EXCELLENCE', 'MAINSTREAM',
    'DSSSB A', 'FICKLE', 'APPALLING', 'VENERABLE', 'GENERAL AWARE',
    'SSB ADMINISTRATIVE C', 'ENESS', 'OFFICER EXAM', 'TENDENT EXAM',
    'RAYA', 'ABCD', 'ABCDE',
}


def detect_section_ranges(text: str, max_q: int = 100) -> list[tuple[int, int, str]]:
    """
    Detect section ranges from OCR text.
    Returns [(start_qno, end_qno, section_name), ...] sorted by start_qno.
    max_q: 100 or 200 — the paper's total question count.
    """
    h = re.search(r'(?m)^[ \t]*HINTS?\s*[&AND]*\s*SOLUTIONS?[ \t]*$', text, re.IGNORECASE)
    a = re.search(r'(?m)^[ \t]*(?:ANSWERS?|ANSWER\s+SHEET)[ \t]*$', text, re.IGNORECASE)
    q_text = text[:h.start()].rstrip() if h else text
    q_text = q_text[:a.start()].rstrip() if a else q_text
    lines  = q_text.split('\n')

    def _is_heading(s: str) -> bool:
        # Allow digits at end: "MENTAL ABILITY-1", "GENERAL AWARENESS-2"
        return (bool(re.match(r'^[A-Z][A-Z\s\-&/0-9]{3,}$', s))
                and not re.match(r'^\d', s)
                and len(s) >= 5
                and s not in _HEADING_NOISE
                and bool(_SECTION_KEYWORDS.search(s)))

    # Collect headings (join consecutive ALL-CAPS lines)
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
            # Normalise: strip trailing "-1", "-2" suffix so MENTAL ABILITY-1
            # and MENTAL ABILITY-2 merge into one section name
            raw_name = ' '.join(parts)
            clean_name = re.sub(r'[-–]\s*\d+\s*$', '', raw_name).strip()
            heading_positions.append((i, clean_name))
            i = j
        else:
            i += 1

    if not heading_positions:
        return []

    # Find first q_no after each heading
    section_starts: list[tuple[int, str]] = []
    for hi, (h_line, h_name) in enumerate(heading_positions):
        next_h_line = heading_positions[hi + 1][0] if hi + 1 < len(heading_positions) else len(lines)
        for li in range(h_line + 1, next_h_line):
            m = re.match(r'^\s*(\d{1,3})\.\s*$|^\s*(\d{1,3})\.\s+\S', lines[li])
            if m:
                q_no = int(m.group(1) or m.group(2))
                if 1 <= q_no <= max_q:
                    section_starts.append((q_no, h_name))
                    break

    if not section_starts:
        return []

    section_starts.sort(key=lambda x: x[0])
    ranges = []
    for i, (start, name) in enumerate(section_starts):
        end = section_starts[i + 1][0] - 1 if i + 1 < len(section_starts) else max_q
        ranges.append((start, end, name))

    return ranges


def section_for_qno(q_no: int, ranges: list) -> str:
    for start, end, name in ranges:
        if start <= q_no <= end:
            return name
    return ""


# ─────────────────────────────────────────────
# ANSWER KEY EXTRACTION
# ─────────────────────────────────────────────

def extract_answer_key(text: str, fmt: str, max_q: int) -> dict:
    """
    Extract answer key from OCR text.

    fmt='ab': matches N.(a) / N.(b) / N.(c) / N.(d)
    fmt='14': matches N. (1) / N. (2) / N. (3) / N. (4)
              and maps: 1→a, 2→b, 3→c, 4→d
              * answers → null (bonus/invalid questions)

    Returns {q_no: letter} where letter is always a/b/c/d or None for *.
    """
    # Find answer key section
    answers_match = re.search(
        r'(?m)^[ \t]*(?:ANSWERS?|ANSWER\s+SHEET)[ \t]*$', text, re.IGNORECASE)
    hints_match = re.search(
        r'(?m)^[ \t]*HINTS?\s*[&AND]*\s*SOLUTIONS?[ \t]*$', text, re.IGNORECASE)

    if answers_match:
        start    = answers_match.start()
        end      = hints_match.start() if hints_match else len(text)
        key_text = text[start:end]
    else:
        key_text = text

    # Strip | separators (used in some Kiran keys: "9. (2) | 11. (1)")
    key_text = key_text.replace('|', ' ')

    answer_key = {}

    if fmt == "ab":
        pattern = re.compile(r'(?<!\d)(\d{1,3})[.:\-]\(?([a-dA-D])\)?(?!\w)')
        for m in pattern.finditer(key_text):
            q_no = int(m.group(1))
            if 1 <= q_no <= max_q:
                answer_key[q_no] = m.group(2).lower()

    else:  # fmt == "14"
        # Match: N. (X) where X is 1-4 or *
        pattern = re.compile(r'(?<!\d)(\d{1,3})\.\s*\(([1-4*])\)')
        for m in pattern.finditer(key_text):
            q_no = int(m.group(1))
            if 1 <= q_no <= max_q:
                val = m.group(2)
                if val == '*':
                    answer_key[q_no] = None   # bonus/invalid — explicitly null
                else:
                    answer_key[q_no] = OPT_NUM_TO_LETTER[val]

    return answer_key


def strip_hints_solutions(text: str) -> str:
    h = re.search(r'(?m)^[ \t]*HINTS?\s*[&AND]*\s*SOLUTIONS?[ \t]*$', text, re.IGNORECASE)
    return text[:h.start()].rstrip() if h else text


def strip_answer_key_section(text: str) -> str:
    a = re.search(r'(?m)^[ \t]*(?:ANSWERS?|ANSWER\s+SHEET)[ \t]*$', text, re.IGNORECASE)
    return text[:a.start()].rstrip() if a else text


# ─────────────────────────────────────────────
# CHUNKING
# ─────────────────────────────────────────────

def split_into_chunks(text: str, max_chars: int = CHUNK_CHAR_LIMIT,
                      overlap: int = 1200) -> list[str]:
    if len(text) <= max_chars:
        return [text]

    lines   = text.split("\n")
    q_start = re.compile(r'^\s*\d{1,3}\.\s*$|^\s*\d{1,3}\.\s+\S')
    units, current = [], []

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

    chunks, cu, cl, i = [], [], 0, 0
    while i < len(units):
        u = units[i]
        if cl + len(u) + 1 > max_chars and cu:
            chunks.append("\n".join(cu).strip())
            bgt, keep = overlap, []
            for x in reversed(cu):
                bgt -= len(x) + 1
                keep.insert(0, x)
                if bgt <= 0:
                    break
            cu, cl = keep, sum(len(x) + 1 for x in keep)
        else:
            cu.append(u)
            cl += len(u) + 1
            i += 1
    if cu:
        chunks.append("\n".join(cu).strip())
    return chunks


# ─────────────────────────────────────────────
# LLM PROMPTS
# ─────────────────────────────────────────────

_SYSTEM_BASE = """\
You are an expert at parsing Indian competitive exam papers (DSSSB).
You receive raw OCR text from a scanned exam paper and must extract every
multiple-choice question into a structured JSON array.

OUTPUT FORMAT — return ONLY a valid JSON array, no markdown, no preamble:
[
  {{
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
  }}
]

FIELD RULES:

q_no: Question number as integer. Paper has {max_q} questions total (Q1-Q{max_q}).

passage:
  - Full text of any shared passage, table, or direction block for a GROUP.
  - Repeat same passage for EVERY question in that group.
  - Reconstruct tables as plain text with pipes: "Col1 | Col2\\nVal1 | Val2".
  - null if question stands alone.

question_stem:
  - Full question text. Join continuation lines with a space.
  - Preserve ALL structure: Roman numerals (I. II. III.), Statements/Conclusions.
  - Hindi Devanagari: copy EXACTLY, do NOT translate.
  - Do NOT include option lines here.

{options_rule}

correct_option: Always null — filled in later from answer key.

has_image:
  - true if question requires an image/figure/diagram to answer it.
  - Signs: "given figure", "mirror image", "following figure", garbled OCR symbols.
  - Also true for: pie chart, bar graph, line chart referenced as "given below".
  - false otherwise.

has_passage: true if and only if passage field is non-null.

subject_name: Most recent ALL-CAPS section heading before this question.
  Common names: MENTAL ABILITY, GENERAL AWARENESS, GENERAL INTELLIGENCE AND REASONING ABILITY,
  ARITHMETICAL AND NUMERICAL ABILITY, ENGLISH LANGUAGE AND COMPREHENSION,
  GENERAL HINDI, GENERAL ENGLISH, ARITHMETIC ABILITY, GENERAL ABILITY.

topic_name: Your best-guess specific topic within the subject.
  Examples — Reasoning: "Series Completion", "Blood Relations", "Syllogism", "Seating Arrangement",
    "Direction Sense", "Coding-Decoding", "Analogy", "Odd One Out", "Venn Diagrams", "Figure Matrix"
  Arithmetic: "Profit & Loss", "Simple Interest", "Time & Work", "Speed Distance Time",
    "Ratio & Proportion", "Data Interpretation", "Percentage", "Geometry", "HCF & LCM"
  English: "Error Spotting", "Fill in the Blank", "Synonyms", "Antonyms",
    "Sentence Improvement", "Reading Comprehension", "Idioms & Phrases"
  GK: "History", "Geography", "Polity", "Science", "Current Affairs", "Sports", "Economics"

CRITICAL RULES:
1. Extract questions numbered 1–{max_q}. Stop at ANSWERS/HINTS & SOLUTIONS.
2. OCR QUIRK: options may be on separate lines, out of order, or inline.
   Always reconstruct correct order {opts_order}.
3. OCR QUIRK: option text may be TRUNCATED (e.g. "(2) Ag" or "(4) None of the abov").
   Copy truncated text AS-IS — do NOT guess or complete it.
4. OCR QUIRK: question number may appear alone on its own line before the text.
5. Hindi Devanagari must be copied EXACTLY — do NOT translate or paraphrase.
6. For passage groups, include FULL passage text in EVERY question of the group.
7. Return ONLY the JSON array. No explanation. No markdown fences.
"""

SYSTEM_PROMPT_AB = _SYSTEM_BASE.format(
    max_q=100,
    options_rule="""option_a / option_b / option_c / option_d:
  - Text after (a) / (b) / (c) / (d) — strip the prefix.
  - null if that option is missing.""",
    opts_order="(a)(b)(c)(d) → option_a/b/c/d"
)

SYSTEM_PROMPT_14 = _SYSTEM_BASE.format(
    max_q=200,
    options_rule="""option_a / option_b / option_c / option_d:
  - Options are labelled (1)(2)(3)(4) in this paper — NOT (a)(b)(c)(d).
  - Map them: (1) → option_a,  (2) → option_b,  (3) → option_c,  (4) → option_d.
  - Strip the (N) prefix from the option text.
  - Options may appear inline: "(1) West  (2) East  (3) North  (4) South" — split correctly.
  - null if that option is missing from the OCR.""",
    opts_order="(1)→option_a, (2)→option_b, (3)→option_c, (4)→option_d"
)


def get_system_prompt(fmt: str, max_q: int) -> str:
    if fmt == "ab":
        return SYSTEM_PROMPT_AB.replace("1–100", f"1–{max_q}").replace("Q1-Q100", f"Q1-Q{max_q}")
    else:
        return SYSTEM_PROMPT_14.replace("1–200", f"1–{max_q}").replace("Q1-Q200", f"Q1-Q{max_q}")


def build_user_message(chunk: str, section_hint: str | None) -> str:
    hint = f"\n[SECTION CONTEXT: {section_hint}]\n\n" if section_hint else "\n\n"
    return f"Extract all MCQs from this exam paper text:{hint}{chunk}"


# ─────────────────────────────────────────────
# LLM CALL
# ─────────────────────────────────────────────

def call_gemini(user_text: str, system_prompt: str) -> str:
    response = _client.models.generate_content(
        model=MODEL,
        contents=user_text,
        config=genai_types.GenerateContentConfig(
            system_instruction=system_prompt,
            response_mime_type="application/json",
        ),
    )
    return response.text


def safe_parse_array(text: str, label: str) -> list:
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
    score = 0
    if q.get("question_stem"):  score += 10
    if q.get("option_a"):       score += 3
    if q.get("option_b"):       score += 3
    if q.get("option_c"):       score += 3
    if q.get("option_d"):       score += 3
    if q.get("passage"):        score += 5
    if q.get("topic_name"):     score += 1
    stem = q.get("question_stem") or ""
    if len(stem) < 15:          score -= 5
    return score


def deduplicate(questions: list) -> list:
    best: dict = {}
    for q in questions:
        q_no = q.get("q_no")
        if q_no is None:
            continue
        if q_no not in best or _completeness_score(q) > _completeness_score(best[q_no]):
            best[q_no] = q

    seen, unique = set(), []
    for q in questions:
        q_no = q.get("q_no")
        if q_no is not None and q_no not in seen:
            seen.add(q_no)
            unique.append(best[q_no])
    return unique


# ─────────────────────────────────────────────
# POST-PROCESSING
# ─────────────────────────────────────────────

def post_process(questions: list, answer_key: dict,
                 section_ranges: list, fmt: str) -> list:
    """
    1. Merge correct_option from answer key.
    2. For (1-4) format: also fix any options the LLM may have left
       in wrong slots (remap if q has option_1 instead of option_a etc.)
    3. Apply section_ranges for subject_name.
    4. Ensure type consistency.
    """
    for q in questions:
        q_no = q.get("q_no")

        # Merge answer key
        if q_no and q_no in answer_key:
            q["correct_option"] = answer_key[q_no]  # may be None for * answers

        # Fix subject_name from detected ranges
        if section_ranges and q_no:
            subj = section_for_qno(q_no, section_ranges)
            if subj:
                q["subject_name"] = subj
        if not q.get("subject_name"):
            q["subject_name"] = ""

        # has_passage consistency
        q["has_passage"] = bool(q.get("passage"))
        q["has_image"]   = bool(q.get("has_image", False))

        # Normalise correct_option case
        co = q.get("correct_option")
        if co and isinstance(co, str):
            q["correct_option"] = co.lower()

        # For (1-4) format: if LLM accidentally put option text in
        # numeric keys (option_1, option_2), remap them
        if fmt == "14":
            for num, letter in OPT_NUM_TO_LETTER.items():
                key = f"option_{num}"
                if key in q and q[key] and not q.get(f"option_{letter}"):
                    q[f"option_{letter}"] = q.pop(key)

    questions.sort(key=lambda q: q.get("q_no") or 0)
    return questions


# ─────────────────────────────────────────────
# EXTRACT ONE FILE
# ─────────────────────────────────────────────

def extract_file(txt_path: Path) -> list:
    raw_text = txt_path.read_text(encoding="utf-8")

    # Auto-detect format and question count
    fmt   = detect_format(raw_text)
    max_q = max_question_number(raw_text)
    print(f"    Format: options={'(1-4)' if fmt=='14' else '(a-d)'}  "
          f"max_q={max_q}")

    section_ranges = detect_section_ranges(raw_text, max_q=max_q)
    if section_ranges:
        print(f"    Sections:")
        for s, e, n in section_ranges:
            print(f"      Q{s:3d}-Q{e:3d}  {n}")
    else:
        print("    ⚠  No section headings detected — LLM infers subject_name")

    answer_key = extract_answer_key(raw_text, fmt, max_q)
    star_qs    = [q for q, v in answer_key.items() if v is None]
    print(f"    Answer key: {len(answer_key)} answers  "
          f"({'*' + str(star_qs) + ' invalid' if star_qs else 'all valid'})")

    q_text = strip_hints_solutions(raw_text)
    q_text = strip_answer_key_section(q_text)
    chunks = split_into_chunks(q_text)
    print(f"    Chunks: {len(chunks)}")

    system_prompt = get_system_prompt(fmt, max_q)
    all_questions: list = []

    for ci, chunk in enumerate(chunks):
        q_nos_in_chunk = [
            int(m.group(1))
            for m in re.finditer(r'(?m)^\s*(\d{1,3})\.', chunk)
            if 1 <= int(m.group(1)) <= max_q
        ]
        if q_nos_in_chunk and section_ranges:
            sections     = sorted({section_for_qno(n, section_ranges)
                                    for n in q_nos_in_chunk
                                    if section_for_qno(n, section_ranges)})
            section_hint = ", ".join(sections) if sections else None
        else:
            section_hint = None

        label = f"chunk_{ci+1}"
        print(f"    {label}: {len(chunk):,} chars"
              + (f"  [{section_hint}]" if section_hint else ""),
              end=" ... ", flush=True)

        user_msg = build_user_message(chunk, section_hint)
        response = None

        for attempt in range(3):
            try:
                response = call_gemini(user_msg, system_prompt)
                break
            except Exception as api_err:
                err_str = str(api_err)
                if attempt < 2 and any(x in err_str.lower() for x in
                        ["429", "exhausted", "503", "unavailable", "timeout"]):
                    wait = (attempt + 1) * 10
                    print(f"\n    ⚠  Retrying in {wait}s …",
                          end=" ", flush=True)
                    time.sleep(wait)
                else:
                    print(f"\n    ✗  {label} failed: {api_err}")
                    break

        if response is None:
            print("SKIPPED")
        else:
            questions = safe_parse_array(response, label)
            all_questions.extend(questions)
            print(f"{len(questions)} questions")

        if ci < len(chunks) - 1:
            time.sleep(DELAY_BETWEEN)

    before = len(all_questions)
    all_questions = deduplicate(all_questions)
    if before > len(all_questions):
        print(f"    Deduped: {before} → {len(all_questions)}")

    all_questions = post_process(all_questions, answer_key, section_ranges, fmt)

    answered    = sum(1 for q in all_questions if q.get("correct_option"))
    missing_ans = [q["q_no"] for q in all_questions if not q.get("correct_option")]
    print(f"    Extracted: {len(all_questions)}/{max_q}  |  "
          f"Answers: {answered}/{len(all_questions)}"
          + (f"  |  Missing: {missing_ans[:10]}" if missing_ans else ""))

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

    out_path = Path(output_dir) if output_dir else in_path.parent / "extracted_questions"

    # Resolve single file with fuzzy name matching
    if single_file:
        candidate = Path(single_file)
        if not candidate.suffix:
            candidate = candidate.with_suffix(".txt")
        target = in_path / candidate.name

        if not target.exists():
            def _norm(s):
                return re.sub(r'\s+', ' ', unicodedata.normalize("NFKC", s)).strip().lower()
            needle   = _norm(candidate.stem)
            all_txts = sorted(in_path.glob("*.txt"))
            match    = next((f for f in all_txts if _norm(f.stem) == needle), None)
            if match is None:
                match = next((f for f in all_txts if needle[:25] in _norm(f.stem)), None)
            if match:
                target = match
                print(f"  (matched: {target.name})")
            else:
                print(f"ERROR: File not found: {target}")
                print(f"  Available files:")
                for f in sorted(in_path.glob("*.txt")):
                    print(f"    {f.name}")
                sys.exit(1)
        txt_files = [target]
    else:
        txt_files = sorted(in_path.glob("*.txt"))

    if not txt_files:
        print(f"No .txt files found in: {in_path}")
        sys.exit(0)

    print(f"{'[DRY RUN] ' if dry_run else ''}"
          f"Extracting from {len(txt_files)} file(s)")
    print(f"  Input : {in_path}")
    print(f"  Output: {out_path}")
    print(f"  Model : {MODEL}")
    print()

    if not dry_run:
        out_path.mkdir(parents=True, exist_ok=True)

    results:  list[dict] = []
    log_path = out_path / "extraction_log.json"

    for idx, txt_path in enumerate(txt_files, 1):
        json_path = out_path / f"{txt_path.stem}.json"
        print(f"[{idx:2d}/{len(txt_files)}] {txt_path.name}")

        if skip_existing and json_path.exists():
            try:
                existing = json.loads(json_path.read_text(encoding="utf-8"))
            except Exception:
                existing = []
            if len(existing) > 0:
                print(f"         → SKIPPED ({len(existing)} questions already extracted)")
                results.append({"file": txt_path.name, "status": "skipped",
                                "questions": len(existing)})
                print()
                continue
            else:
                print(f"         → Re-processing (previous run produced 0 questions)")

        if dry_run:
            text   = txt_path.read_text(encoding="utf-8")
            fmt    = detect_format(text)
            max_q  = max_question_number(text)
            chunks = split_into_chunks(
                strip_answer_key_section(strip_hints_solutions(text)))
            print(f"         → fmt={'(1-4)' if fmt=='14' else '(a-d)'}  "
                  f"max_q={max_q}  {len(chunks)} chunk(s)")
            results.append({"file": txt_path.name, "status": "dry_run"})
            print()
            continue

        t_start = time.time()
        try:
            questions = extract_file(txt_path)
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
                "seconds":   round(elapsed),
            })
        except Exception as exc:
            elapsed = time.time() - t_start
            print(f"         → FAILED: {exc}")
            traceback.print_exc()
            results.append({"file": txt_path.name, "status": "failed",
                            "error": str(exc)})

        if not dry_run:
            log_path.write_text(
                json.dumps(results, ensure_ascii=False, indent=2),
                encoding="utf-8"
            )
        print()
        if idx < len(txt_files):
            time.sleep(DELAY_BETWEEN)

    ok      = [r for r in results if r["status"] == "ok"]
    failed  = [r for r in results if r["status"] == "failed"]
    skipped = [r for r in results if r["status"] == "skipped"]
    print("─" * 60)
    print("EXTRACTION COMPLETE")
    print(f"  ✅  Processed : {len(ok)}")
    if skipped: print(f"  ⏭   Skipped   : {len(skipped)}")
    if failed:
        print(f"  ❌  Failed    : {len(failed)}")
        for r in failed:
            print(f"       {r['file']}: {r.get('error','')}")
    if ok:
        print(f"  Total questions: {sum(r['questions'] for r in ok):,}")
    print("─" * 60)


# ─────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Extract MCQs from OCR text files using Gemini Flash."
    )
    parser.add_argument("input_folder", help="Folder with .txt OCR files")
    parser.add_argument("--output-dir",     default=None)
    parser.add_argument("--skip-existing",  action="store_true")
    parser.add_argument("--dry-run",        action="store_true")
    parser.add_argument("--file",           default=None,
                        help="Single file name (with or without .txt)")
    args = parser.parse_args()
    batch_extract(args.input_folder, args.output_dir,
                  args.skip_existing, args.dry_run, args.file)