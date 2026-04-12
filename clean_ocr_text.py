"""

clean_ocr_text.py
=================
Cleans raw OCR text files produced by ocr_batch.py before they are fed
to the LLM for question extraction.

What it removes:
  - Empty lines and single/double-character fragments
  - Symbol-only lines (no alphanumeric content)
  - Bleed-through lines: garbled text from the reverse side of a scanned
    page bleeding through the paper and being misread by OCR.
    These look like: 'noriw 189ggs bloow msitsq od wol', 'tud sro ats'
  - Book/page header bleed: partial headers like 'SAP: DSSSB TGT Tier I',
    'EMBER, 2018 1ST SHIFT', '110 SAP: Solved Papers'
  - Lines that are only symbols/punctuation with no real content

What it KEEPS (conservative — do no harm):
  - All question lines (^[0-9]+\\.)
  - All option lines (^\\([a-d]\\))
  - All answer key lines ([0-9]+\\.([a-d]))
  - All Hindi/Devanagari content
  - ALL section headings (ALL CAPS)
  - All real English sentences and fragments
  - Abbreviations, labels, proper nouns (Singers, American, CBFC, etc.)
  - Mathematical expressions and number lines
  - Anything ambiguous — let the LLM handle residual noise

Input folder:
    D:/CECMS/PYPs_pdfs/DSSSB_tgt/ocr_raw_texts/
      file1.txt, file2.txt, ...

Output folder (created automatically):
    D:/CECMS/PYPs_pdfs/DSSSB_tgt/ocr_cleaned_texts/
      file1.txt, file2.txt, ...   (same filenames)

Usage:
    python clean_ocr_text.py "D:/CECMS/PYPs_pdfs/DSSSB_tgt/ocr_raw_texts"

    # Custom output folder:
    python clean_ocr_text.py input_folder --output-dir output_folder

    # Preview stats without writing files:
    python clean_ocr_text.py input_folder --dry-run
"""


import argparse
import re
import sys
from pathlib import Path


# ─────────────────────────────────────────────
# DROP RULES
# ─────────────────────────────────────────────

# Bleed-through patterns — OCR misreads of reversed/bled ink from scan back-side
_BLEEDTHROUGH = [
    # Random lowercase consonant clusters: 'tud sro ats', 'ord vin ai'
    re.compile(r'^[a-z]{2,5}\s+[a-z]{2,5}\s+[a-z]{2,5}$'),
    # Digit + letter-garble combos: '41 99mod Hiw War', 'noriw 189ggs bloow'
    re.compile(r'^\d+\s+\d+[a-z]+\s'),
    re.compile(r'^[a-z]+\d+[a-z]+\s'),
    # Capitalised-but-nonsense: 'Sob noy blow Jer', 'Juris 99 voy co'
    re.compile(r'^[A-Z][a-z]{2,5}\s+\d+[a-z]+\s'),
    re.compile(r'^[A-Z][a-z]{2,5}\s+[a-z]{2,5}\s+[a-z]{3,5}\s+[A-Z][a-z]{2,5}$'),
    # Known specific garbled tokens from DSSSB scan bleed-through
    re.compile(r'\b(?:wol|bloow|msitsq|noriw|svods|sulf|smol|gled|terit|'
               r'holter|taura|gad|manbsdov|ramuats|svob|sge)\b', re.IGNORECASE),
]

# Book/page header bleed patterns — partial page numbers and book titles
_HEADER_BLEED = [
    re.compile(r'^SAP\s*:', re.IGNORECASE),                     # 'SAP: DSSSB...'
    re.compile(r'^\d+\s+SAP\s*:'),                              # '110 SAP: ...'
    re.compile(r'^EMBER,\s*\d{4}'),                             # 'EMBER, 2018'
    re.compile(r'^\d{2,3}\s+[A-Z]{2,}\s*:'),                   # '116 SAP:'
    re.compile(r'^[A-Z]+\s+TGT\s+Tier\s+I\s*:', re.IGNORECASE),# 'SAP: DSSSB TGT Tier I:'
    re.compile(r'Solved\s+Papers?\s*\|\s*\d+$', re.IGNORECASE), # '...Solved Papers | 117'
    re.compile(r'^\d+\s*\|\s*SAP', re.IGNORECASE),             # '117 | SAP...'
]


def _is_drop(line: str) -> tuple[bool, str]:
    """
    Decide whether to drop a line.
    Returns (should_drop: bool, reason: str).
    """
    l = line.strip()

    # ── Always-keep fast path ──────────────────────────────
    # Question number line
    if re.match(r'^\d{1,3}\.\s', l) or re.match(r'^\d{1,3}\.\s*$', l):
        return False, 'question_num'
    # Option line
    if re.match(r'^\s*\([a-dA-D]\)', l):
        return False, 'option'
    # Answer key line
    if re.match(r'^\d+\.\([a-d]\)', l):
        return False, 'answer_key'
    # Hindi / Devanagari content
    if re.search(r'[\u0900-\u097F]{2,}', l):
        return False, 'hindi'
    # ALL CAPS section heading (e.g. GENERAL AWARENESS)
    if re.match(r'^[A-Z][A-Z\s\-&/]{3,}$', l) and not re.match(r'^\d', l):
        return False, 'section_heading'

    # ── Drop rules ─────────────────────────────────────────
    # D1: Empty
    if not l:
        return True, 'empty'

    # D2: Too short — 1 or 2 chars, not a meaningful standalone token
    if len(l) <= 2:
        return True, 'too_short'

    # D3: Symbols only — no alphanumeric content at all
    if not re.search(r'[a-zA-Z0-9\u0900-\u097F]', l):
        return True, 'symbols_only'

    # D4: Bleed-through noise patterns
    for pattern in _BLEEDTHROUGH:
        if pattern.search(l):
            return True, 'bleedthrough'

    # D5: Book / page header bleed
    for pattern in _HEADER_BLEED:
        if pattern.search(l):
            return True, 'header_bleed'

    return False, 'keep'


# ─────────────────────────────────────────────
# CLEAN A SINGLE TEXT
# ─────────────────────────────────────────────

def clean_text(raw: str) -> tuple[str, dict]:
    """
    Clean a raw OCR text string.
    Returns (cleaned_text, stats_dict).
    """
    lines = raw.split('\n')
    kept   = []
    stats  = {'total': len(lines), 'kept': 0, 'dropped': 0, 'by_reason': {}}

    for line in lines:
        drop, reason = _is_drop(line)
        if drop:
            stats['dropped'] += 1
            stats['by_reason'][reason] = stats['by_reason'].get(reason, 0) + 1
        else:
            kept.append(line)
            stats['kept'] += 1

    # Remove runs of 3+ consecutive blank lines → max 1 blank line
    cleaned_lines = []
    blank_run = 0
    for line in kept:
        if not line.strip():
            blank_run += 1
            if blank_run <= 1:
                cleaned_lines.append(line)
        else:
            blank_run = 0
            cleaned_lines.append(line)

    stats['kept'] = len(cleaned_lines)
    return '\n'.join(cleaned_lines), stats


# ─────────────────────────────────────────────
# BATCH RUNNER
# ─────────────────────────────────────────────

def batch_clean(
    input_folder: str,
    output_dir:   str | None = None,
    dry_run:      bool = False,
) -> None:

    in_path = Path(input_folder)
    if not in_path.exists():
        print(f"ERROR: Input folder not found: {in_path}")
        sys.exit(1)

    txt_files = sorted(in_path.glob("*.txt"))
    if not txt_files:
        print(f"No .txt files found in: {in_path}")
        sys.exit(0)

    if output_dir:
        out_path = Path(output_dir)
    else:
        out_path = in_path.parent / "ocr_cleaned_texts"

    print(f"{'[DRY RUN] ' if dry_run else ''}"
          f"Cleaning {len(txt_files)} file(s)")
    print(f"  Input  : {in_path}")
    print(f"  Output : {out_path}")
    print()

    if not dry_run:
        out_path.mkdir(parents=True, exist_ok=True)

    total_dropped = 0
    total_lines   = 0

    for idx, txt_path in enumerate(txt_files, 1):
        raw = txt_path.read_text(encoding='utf-8')
        cleaned, stats = clean_text(raw)

        total_lines   += stats['total']
        total_dropped += stats['dropped']

        # Format reason summary
        reasons = ', '.join(
            f"{r}:{n}" for r, n in sorted(stats['by_reason'].items())
            if r != 'keep'
        )

        print(f"[{idx:2d}/{len(txt_files)}] {txt_path.name}")
        print(f"         lines: {stats['total']} → {stats['kept']} kept, "
              f"{stats['dropped']} dropped  [{reasons}]")

        if not dry_run:
            out_file = out_path / txt_path.name
            out_file.write_text(cleaned, encoding='utf-8')
            print(f"         → {out_file.name}")

        print()

    print("─" * 60)
    print(f"DONE.  {len(txt_files)} files  |  "
          f"{total_lines:,} lines total  |  "
          f"{total_dropped:,} dropped  |  "
          f"{total_lines - total_dropped:,} kept")
    print(f"Output: {out_path}")
    print("─" * 60)


# ─────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────

if __name__ == '__main__':
    parser = argparse.ArgumentParser(
        description='Clean raw OCR text files by removing bleed-through noise.'
    )
    parser.add_argument(
        'input_folder',
        help='Folder containing raw .txt OCR files'
    )
    parser.add_argument(
        '--output-dir', default=None,
        help='Output folder for cleaned files '
             '(default: <input_folder>/../ocr_cleaned_texts/)'
    )
    parser.add_argument(
        '--dry-run', action='store_true',
        help='Show stats without writing output files'
    )
    args = parser.parse_args()

    batch_clean(
        input_folder=args.input_folder,
        output_dir=args.output_dir,
        dry_run=args.dry_run,
    )