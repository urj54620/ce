"""
fix_hindi_subject.py
====================
Scans all JSON question files in a folder and relabels subject_name to
"GENERAL HINDI" for any question whose stem + options are predominantly
written in Devanagari script.

All other fields (including subject_name of non-Hindi questions) are
left completely untouched.

Detection rule:
  - Collect text from: question_stem + option_a + option_b + option_c + option_d
  - Count Devanagari characters vs Latin characters
  - If Devanagari makes up > 60% of all alphabetic characters → GENERAL HINDI
  - The passage field is intentionally excluded from the check because a
    passage may be in Hindi while the question itself is in English (or
    vice versa for reading comprehension).

Output:
  <input_folder>/fixed/
    <original_filename>.json   (same name, corrected content)

A summary is printed showing how many questions were relabelled per file.

Usage:
    python fix_hindi_subject.py "D:/CECMS/.../extracted_questions"
    python fix_hindi_subject.py <folder> --threshold 0.6
    python fix_hindi_subject.py <folder> --dry-run
    python fix_hindi_subject.py <folder> --output-dir "D:/CECMS/.../fixed"
"""

import argparse
import json
import re
import sys
from pathlib import Path


# ─────────────────────────────────────────────
# DETECTION
# ─────────────────────────────────────────────

def devanagari_ratio(text: str) -> float:
    """
    Return fraction of alphabetic characters that are Devanagari (U+0900–U+097F).
    Returns 0.0 if the text contains no alphabetic characters.
    """
    if not text:
        return 0.0
    deva  = len(re.findall(r'[\u0900-\u097F]', text))
    latin = len(re.findall(r'[a-zA-Z]', text))
    total = deva + latin
    return deva / total if total > 0 else 0.0


def is_hindi_question(q: dict, threshold: float = 0.60) -> bool:
    """
    Returns True if the question and its options are predominantly Devanagari.

    Only question_stem and the four options are examined — not the passage,
    so that passage-based comprehension questions with a Hindi passage but
    English questions are handled correctly.
    """
    combined = ' '.join(filter(None, [
        q.get('question_stem') or '',
        q.get('option_a')      or '',
        q.get('option_b')      or '',
        q.get('option_c')      or '',
        q.get('option_d')      or '',
    ]))
    return devanagari_ratio(combined) > threshold


# ─────────────────────────────────────────────
# PROCESS ONE FILE
# ─────────────────────────────────────────────

def process_file(
    json_path:  Path,
    out_path:   Path,
    threshold:  float,
    dry_run:    bool,
) -> dict:
    """
    Read a JSON question file, relabel Hindi questions, write output.
    Returns a stats dict.
    """
    try:
        questions = json.loads(json_path.read_text(encoding='utf-8'))
    except (json.JSONDecodeError, OSError) as e:
        return {'file': json_path.name, 'status': 'error', 'error': str(e)}

    if not isinstance(questions, list):
        return {'file': json_path.name, 'status': 'error',
                'error': 'JSON is not an array'}

    relabelled      = []
    already_correct = []
    unchanged       = 0

    for q in questions:
        if not isinstance(q, dict):
            unchanged += 1
            continue

        if is_hindi_question(q, threshold):
            old_subject = q.get('subject_name', '')
            if old_subject != 'GENERAL HINDI':
                q['subject_name'] = 'GENERAL HINDI'
                relabelled.append({
                    'q_no':    q.get('q_no'),
                    'old':     old_subject,
                })
            else:
                already_correct.append(q.get('q_no'))
        else:
            unchanged += 1

    if not dry_run and (relabelled or True):   # always write to keep output folder clean
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(questions, ensure_ascii=False, indent=2),
            encoding='utf-8'
        )

    return {
        'file':            json_path.name,
        'status':          'ok',
        'total':           len(questions),
        'relabelled':      len(relabelled),
        'already_correct': len(already_correct),
        'unchanged':       unchanged,
        'changes':         relabelled,
    }


# ─────────────────────────────────────────────
# BATCH RUNNER
# ─────────────────────────────────────────────

def batch_fix(
    input_folder: str,
    output_dir:   str | None,
    threshold:    float,
    dry_run:      bool,
) -> None:
    in_path = Path(input_folder)
    if not in_path.exists():
        print(f"ERROR: Folder not found: {in_path}")
        sys.exit(1)

    json_files = sorted(in_path.glob('*.json'))
    # Skip the extraction log
    json_files = [f for f in json_files if f.name != 'extraction_log.json']

    if not json_files:
        print(f"No JSON files found in: {in_path}")
        sys.exit(0)

    out_path = Path(output_dir) if output_dir else in_path / 'fixed'

    print(f"{'[DRY RUN] ' if dry_run else ''}"
          f"Processing {len(json_files)} JSON file(s)")
    print(f"  Input     : {in_path}")
    print(f"  Output    : {out_path}")
    print(f"  Threshold : >{threshold*100:.0f}% Devanagari chars = GENERAL HINDI")
    print()

    if not dry_run:
        out_path.mkdir(parents=True, exist_ok=True)

    total_relabelled = 0
    total_questions  = 0

    for idx, jf in enumerate(json_files, 1):
        dest = out_path / jf.name
        result = process_file(jf, dest, threshold, dry_run)

        if result['status'] == 'error':
            print(f"[{idx:2d}/{len(json_files)}] {jf.name}")
            print(f"         ✗ ERROR: {result['error']}")
            print()
            continue

        n_rel   = result['relabelled']
        n_corr  = result['already_correct']
        n_tot   = result['total']
        total_relabelled += n_rel
        total_questions  += n_tot

        # Build summary line
        parts = []
        if n_rel   > 0: parts.append(f"{n_rel} relabelled → GENERAL HINDI")
        if n_corr  > 0: parts.append(f"{n_corr} already GENERAL HINDI")
        if not parts:   parts.append("no Hindi questions detected")

        print(f"[{idx:2d}/{len(json_files)}] {jf.name}")
        print(f"         {n_tot} questions  |  {',  '.join(parts)}")

        # Show what changed (only if there were changes)
        if n_rel > 0:
            for change in result['changes'][:5]:
                old = change['old'] or '(empty)'
                print(f"           Q{change['q_no']:3d}: {repr(old):35s} → 'GENERAL HINDI'")
            if n_rel > 5:
                print(f"           ... and {n_rel - 5} more")

        if not dry_run:
            print(f"         → {dest.name}")
        print()

    print("─" * 60)
    print(f"DONE.  {len(json_files)} files  |  "
          f"{total_questions:,} questions total  |  "
          f"{total_relabelled} relabelled to GENERAL HINDI")
    print(f"Output: {out_path}")
    print("─" * 60)


# ─────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────

if __name__ == '__main__':
    parser = argparse.ArgumentParser(
        description='Relabel Hindi questions (Devanagari stem+options) '
                    'as subject_name = "GENERAL HINDI" in extracted JSON files.'
    )
    parser.add_argument(
        'input_folder',
        help='Folder containing extracted question JSON files'
    )
    parser.add_argument(
        '--output-dir', default=None,
        help='Where to write fixed files (default: <input_folder>/fixed/)'
    )
    parser.add_argument(
        '--threshold', type=float, default=0.60,
        metavar='0.0-1.0',
        help='Fraction of alphabetic chars that must be Devanagari '
             'to classify as Hindi (default: 0.60)'
    )
    parser.add_argument(
        '--dry-run', action='store_true',
        help='Show what would change without writing any files'
    )
    args = parser.parse_args()

    if not 0.0 < args.threshold < 1.0:
        print("ERROR: --threshold must be between 0.0 and 1.0")
        sys.exit(1)

    batch_fix(
        input_folder = args.input_folder,
        output_dir   = args.output_dir,
        threshold    = args.threshold,
        dry_run      = args.dry_run,
    )
