# pyq/tasks.py
import logging
import pdfplumber
from celery import shared_task
import re
import tempfile
import os
import json
import anthropic
from .models import MCQPaper, ParseRun, Ques

logger = logging.getLogger(__name__)


import base64
from io import BytesIO
from pdf2image import convert_from_path


def detect_answer_key_pages(pages, client):
    """Scan all pages to find which contain an answer key grid."""
    answer_key_pages = []
    for i, page in enumerate(pages):
        buf = BytesIO()
        page.save(buf, format='JPEG', quality=70)
        img_b64 = base64.standard_b64encode(buf.getvalue()).decode()
        msg = client.messages.create(
            model="claude-sonnet-4-20250514",
            max_tokens=10,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": img_b64}},
                    {"type": "text", "text": "Does this page contain an ANSWERS grid with entries like '1.(a) 2.(a) 3.(b)'? Reply only YES or NO."}
                ]
            }]
        )
        if msg.content[0].text.strip().upper().startswith('YES'):
            answer_key_pages.append(i)
            logger.info(f"Answer key found on page {i+1}")
    return answer_key_pages


def extract_answer_key(page_image, client):
    """Extract answer key grid from a page image. Returns {q_no_str: letter}."""
    buf = BytesIO()
    page_image.save(buf, format='JPEG', quality=85)
    img_b64 = base64.standard_b64encode(buf.getvalue()).decode()
    msg = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=2000,
        messages=[{
            "role": "user",
            "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": img_b64}},
                {"type": "text", "text": """Extract the answer key grid from this page.
Return ONLY a JSON object mapping question number to correct option letter.
Example: {"1": "a", "2": "b", "3": "c"}
Use lowercase letters (a/b/c/d) only.
Return ONLY the JSON object, no markdown, no explanation."""}
            ]
        }]
    )
    raw = msg.content[0].text.strip()
    if raw.startswith('```'):
        raw = raw.split('\n', 1)[1].rsplit('```', 1)[0]
    return json.loads(raw)


def claude_vision_extract_page(page_image, page_num, client):
    """Extract all MCQ questions from a single page image. Returns list of dicts."""
    buf = BytesIO()
    page_image.save(buf, format='JPEG', quality=85)
    img_b64 = base64.standard_b64encode(buf.getvalue()).decode()
    msg = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=4000,
        messages=[{
            "role": "user",
            "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": img_b64}},
                {"type": "text", "text": """Extract all MCQ questions from this exam paper page.
This is a scanned Indian exam paper. Questions may be in English or Hindi.
The page has two columns — read left column top-to-bottom, then right column top-to-bottom.

Return ONLY a JSON array. Each element:
{
    "q_no_raw": "question number as shown (e.g. '1', '21', '61')",
    "question_html": "full question text exactly as written, preserve Hindi",
    "option_a": "option text exactly as written",
    "option_b": "option text exactly as written",
    "option_c": "option text exactly as written",
    "option_d": "option text exactly as written",
    "has_images": true or false,
    "has_math": true or false,
    "confidence": 0.0 to 1.0
}

Rules:
- Preserve Hindi text exactly as written
- has_images=true if question references or contains a figure/diagram/table
- has_math=true if question contains equations, formulas, or mathematical symbols
- If a question is cut off at page edge, include what is visible with confidence < 0.7
- Ignore page headers, footers, section titles, and solution/hints sections
- Return ONLY the JSON array, no markdown, no explanation"""}
            ]
        }]
    )
    raw = msg.content[0].text.strip()
    if raw.startswith('```'):
        raw = raw.split('\n', 1)[1].rsplit('```', 1)[0]
    try:
        questions = json.loads(raw)
        logger.info(f"Page {page_num}: extracted {len(questions)} questions")
        return questions
    except json.JSONDecodeError as e:
        logger.error(f"Page {page_num}: JSON parse failed: {e}")
        return []


@shared_task
def test_task(message):
    """Simple test task to verify Celery is working."""
    return f"Task completed: {message}"


def classify_pdf(pdf_path):
    """
    Determine if a PDF is digital (text-selectable) or scanned (image-based).
    
    Returns:
        True  → digital PDF (use pdfplumber)
        False → scanned PDF (use OCR)
    """
    try:
        with pdfplumber.open(pdf_path) as pdf:
            total_pages = len(pdf.pages)
            pages_to_check = min(3, total_pages)
            total_chars = 0

            for page in pdf.pages[:pages_to_check]:
                text = page.extract_text() or ''
                char_count = len(text.strip())
                total_chars += char_count
                logger.info(f"Page chars: {char_count}")

            avg_chars = total_chars / pages_to_check
            is_digital = avg_chars > 100

            logger.info(
                f"PDF classification: {total_pages} pages, "
                f"avg {avg_chars:.0f} chars/page → "
                f"{'DIGITAL' if is_digital else 'SCANNED'}"
            )

            return is_digital

    except Exception as e:
        logger.error(f"classify_pdf failed: {e}")
        return False  # assume scanned if classification fails


def extract_text_digital(pdf_path):
    """
    Extract text from a digital PDF using pdfplumber.
    
    Returns:
        str → full extracted text with page markers
    """
    text_parts = []

    with pdfplumber.open(pdf_path) as pdf:
        total_pages = len(pdf.pages)
        logger.info(f"Extracting text from {total_pages} pages")

        for page_num, page in enumerate(pdf.pages, 1):
            text = page.extract_text()

            if text and text.strip():
                text_parts.append(
                    f"\n--- Page {page_num} ---\n{text}"
                )
                logger.info(
                    f"Page {page_num}: {len(text.strip())} chars extracted"
                )
            else:
                logger.warning(f"Page {page_num}: no text found")

    full_text = '\n'.join(text_parts)
    logger.info(f"Total extracted: {len(full_text)} characters")
    return full_text

def chunk_into_questions(raw_text):
    """
    Split raw extracted text into individual question blocks.

    Handles patterns like:
      Q.1, Q.2, Q.10, Q.100

    Returns:
        list of str → each string is one question block
    """
    # Split on Q. followed by digits
    # Use lookahead so the Q. stays with the chunk
    pattern = r'(?=Q\.\d+)'
    chunks = re.split(pattern, raw_text)

    cleaned = []
    for chunk in chunks:
        chunk = chunk.strip()

        # Skip empty chunks and header content
        # A valid chunk must have Q. and some answer options
        if not chunk:
            continue
        if not re.match(r'Q\.\d+', chunk):
            continue
        if len(chunk) < 50:
            continue

        cleaned.append(chunk)

    logger.info(f"Found {len(cleaned)} question chunks")
    return cleaned


def claude_extract_question(chunk):
    """
    Send a question chunk to Claude API.
    Returns structured dict or None if extraction fails.
    """
    client = anthropic.Anthropic(
        api_key=os.getenv('ANTHROPIC_API_KEY')
    )

    prompt = f"""You are extracting MCQ question data from raw text parsed from an Indian exam paper PDF.

The text may be in Hindi, English, or both. Extract accurately preserving the language.

Return ONLY a valid JSON object with these exact fields:

{{
    "q_no_raw": "question number as shown (just the number e.g. '1', '2')",
    "question_html": "full question text exactly as written, preserve Hindi/English",
    "option_a": "text of option 1/A exactly as written",
    "option_b": "text of option 2/B exactly as written",
    "option_c": "text of option 3/C exactly as written",
    "option_d": "text of option 4/D exactly as written",
    "correct_option": null,
    "has_math": true or false,
    "has_images: true or false,
    "confidence": 0.0 to 1.0
}}

Rules:
- Extract question and options EXACTLY as written — do not translate
- Ignore: Question ID, Option ID, Status, Chosen Option, Page markers
- correct_option is always null — we never guess the answer
- has_math = true if question contains equations, formulas, numbers used mathematically
- has_image = true if question references a figure, diagram, table or image
- confidence = how cleanly you could extract (1.0 = perfect, lower if text is garbled)
- Return ONLY the JSON object — no explanation, no markdown, no backticks

Raw text:
{chunk[:2000]}"""

    message = client.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=1000,
        messages=[{"role": "user", "content": prompt}]
    )

    raw = message.content[0].text.strip()

    # Strip markdown fences if Claude adds them
    raw = re.sub(r'^```json\s*', '', raw)
    raw = re.sub(r'^```\s*', '', raw)
    raw = re.sub(r'\s*```$', '', raw)

    data = json.loads(raw)

    # Must have question text to be valid
    if not data.get('question_html'):
        return None

    return data




def save_questions(results, paper, parse_run):
    """
    Save extracted question dicts as Ques objects.
    
    Returns:
        int → number of questions saved successfully
    """
    saved = 0
    skipped = 0

    for i, data in enumerate(results, 1):
        try:
            # Check for duplicate q_no_int in same paper
            q_no_int = None
            try:
                q_no_int = int(data.get('q_no_raw', ''))
            except (ValueError, TypeError):
                q_no_int = None

            # Skip if this question number already exists for this paper
            if q_no_int and Ques.objects.filter(
                mcq_paper=paper,
                q_no_int=q_no_int
            ).exists():
                logger.warning(f"Q{q_no_int} already exists for paper {paper.id} — skipping")
                skipped += 1
                continue

            Ques.objects.create(
            mcq_paper=paper,
            parse_run=parse_run,
            q_no_int=q_no_int,
            q_no_raw=data.get('q_no_raw', str(i)),
            question_html=data.get('question_html', ''),
            option_a=data.get('option_a', ''),
            option_b=data.get('option_b', ''),
            option_c=data.get('option_c', ''),
            option_d=data.get('option_d', ''),
            correct_option=data.get('correct_option'),
            has_math=data.get('has_math', False),
            has_images=data.get('has_image', False),  # ← fixed
            confidence=data.get('confidence', 0.0),
            status='extracted',
)
            saved += 1
            logger.info(f"Saved Q{q_no_int or i}")

        except Exception as e:
            logger.warning(f"Failed to save question {i}: {e}")
            continue

    logger.info(f"Save complete: {saved} saved, {skipped} skipped")
    return saved


@shared_task(bind=True, max_retries=3)
def parse_paper_task(self, paper_id, engine='hybrid'):
    """
    Full pipeline: download PDF → classify → extract → chunk → Claude → save
    """
    from django.utils import timezone

    logger.info(f"Starting parse_paper_task for paper_id={paper_id}")

    try:
        paper = MCQPaper.objects.get(id=paper_id)
    except MCQPaper.DoesNotExist:
        logger.error(f"Paper {paper_id} not found")
        return {'status': 'error', 'message': f'Paper {paper_id} not found'}

    parse_run = ParseRun.objects.create(
        paper=paper,
        engine=engine,
        status='running',
        started_at=timezone.now(),
    )
    logger.info(f"ParseRun {parse_run.id} created")

    tmp_path = None
    try:
        from google.cloud import storage as gcs
        from django.conf import settings
        from core.storage_backends import MCQPaperStorage

        client = gcs.Client()
        bucket = client.bucket(settings.GS_BUCKET_NAME)
        full_path = f"{MCQPaperStorage().location}/{paper.pdf_file.name}"
        blob = bucket.blob(full_path)

        tmp = tempfile.NamedTemporaryFile(delete=False, suffix='.pdf')
        blob.download_to_filename(tmp.name)
        tmp.close()
        tmp_path = tmp.name
        logger.info(f"PDF downloaded to {tmp_path}")

    except Exception as e:
        parse_run.status = 'failed'
        parse_run.error = f"Download failed: {e}"
        parse_run.completed_at = timezone.now()
        parse_run.save()
        logger.error(f"Download failed: {e}")
        return {'status': 'error', 'message': str(e)}

    try:
        # Classify
        if engine == 'vision':
            is_digital = False
        else:
            is_digital = classify_pdf(tmp_path)
            
        parse_run.config = {
            'pdf_type': 'digital' if is_digital else 'scanned',
            'engine': engine
        }
        parse_run.save()

        # Extract text
        if is_digital:
            raw_text = extract_text_digital(tmp_path)
            if not raw_text.strip():
                raise ValueError("No text extracted from PDF")
            chunks = chunk_into_questions(raw_text)
            results = []
            failed_chunks = 0
            for i, chunk in enumerate(chunks, 1):
                try:
                    data = claude_extract_question(chunk)
                    if data:
                        results.append(data)
                    else:
                        failed_chunks += 1
                except Exception as e:
                    failed_chunks += 1
                    logger.warning(f"Chunk {i} failed: {e}")
                if i % 10 == 0:
                    logger.info(f"Progress: {i}/{len(chunks)}")
        else:
            # Vision pipeline for scanned PDFs
            vision_client = anthropic.Anthropic(api_key=os.getenv('ANTHROPIC_API_KEY'))
            pages = convert_from_path(tmp_path, dpi=200)
            logger.info(f"Converted PDF to {len(pages)} page images")

            # Find and extract answer key
            answer_key_page_indices = detect_answer_key_pages(pages, vision_client)
            answers = {}
            for idx in answer_key_page_indices:
                try:
                    page_answers = extract_answer_key(pages[idx], vision_client)
                    answers.update(page_answers)
                except Exception as e:
                    logger.warning(f"Answer key extraction failed for page {idx+1}: {e}")
            logger.info(f"Answer key: {len(answers)} answers loaded")

            # Extract questions from all non-answer-key pages
            question_pages = [i for i in range(len(pages)) if i not in answer_key_page_indices]
            results = []
            failed_chunks = 0
            for i in question_pages:
                try:
                    page_questions = claude_vision_extract_page(pages[i], i+1, vision_client)
                    results.extend(page_questions)
                except Exception as e:
                    failed_chunks += 1
                    logger.warning(f"Page {i+1} vision extraction failed: {e}")
                logger.info(f"Progress: page {i+1}/{len(pages)}, total so far: {len(results)}")

            # Merge answers into questions
            for q in results:
                q_no = str(q.get('q_no_raw', '')).strip().rstrip('.')
                if q_no in answers:
                    q['correct_option'] = answers[q_no]
            
            matched = sum(1 for q in results if q.get('correct_option'))
            logger.info(f"Answer merge: {matched}/{len(results)} questions matched")










        if not raw_text.strip():
            raise ValueError("No text extracted from PDF")

        # Chunk
        chunks = chunk_into_questions(raw_text)
        logger.info(f"Found {len(chunks)} question chunks")

        # Extract via Claude
        results = []
        failed_chunks = 0

        for i, chunk in enumerate(chunks, 1):
            try:
                data = claude_extract_question(chunk)
                if data:
                    results.append(data)
                else:
                    failed_chunks += 1
            except Exception as e:
                failed_chunks += 1
                logger.warning(f"Chunk {i} failed: {e}")
                continue

            if i % 10 == 0:
                logger.info(f"Progress: {i}/{len(chunks)}")

        # Save to DB
        saved = save_questions(results, paper, parse_run)

        # Update ParseRun
        parse_run.status = 'completed'
        parse_run.metrics = {
            'total_chunks': len(chunks),
            'questions_extracted': saved,
            'questions_failed': failed_chunks,
        }
        parse_run.completed_at = timezone.now()
        parse_run.save()

        # Update paper status
        paper.status = 'parsed'
        paper.save()

        logger.info(f"Done: {saved} saved, {failed_chunks} failed")

        return {
            'status': 'completed',
            'paper_id': paper_id,
            'parse_run_id': parse_run.id,
            'questions_extracted': saved,
            'questions_failed': failed_chunks,
        }

    except Exception as e:
        parse_run.status = 'failed'
        parse_run.error = str(e)
        parse_run.completed_at = timezone.now()
        parse_run.save()
        logger.error(f"parse_paper_task failed: {e}")
        return {'status': 'error', 'message': str(e)}

    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)
            logger.info("Temp file cleaned up")