import hashlib
import unicodedata

from django.conf import settings
from django.db import models

from syllabus.models import (
    Subject, Section, Topic, SubTopic,
    PaperSubTopic, PaperTopic,
)
from exams.models import Paper
from questions.models import Question, OLT


class Institute(models.Model):
    """Non-PYQ source — coaching institute or test-series provider."""

    name = models.CharField(max_length=200, unique=True)
    code = models.CharField(max_length=60, unique=True)
    website = models.URLField(blank=True, null=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return f"{self.name} ({self.code})"


class MCQPaper(models.Model):
    """
    Physical administered instance of a Paper in a given year/shift/set.
    Also acts as PaperEdition — no separate model needed.

    Rules
    -----
    PYQ  → paper + year required.
    MOCK / OTHER → institute + test_code required.
    """

    SOURCE_TYPE_CHOICES = [
        ("PYQ", "Previous Year Question"),
        ("MOCK", "Mock / Test Series"),
        ("OTHER", "Other"),
    ]
    STATUS_CHOICES = [
        ("opened", "Opened"),
        ("uploaded", "Uploaded"),
        ("parsing", "Parsing"),
        ("parsed", "Parsed"),
        ("staged", "Staged"),
        ("review", "In Review"),
        ("approved", "Approved"),
        ("published", "Published"),
        ("failed", "Failed"),
    ]

    source_type = models.CharField(max_length=10, choices=SOURCE_TYPE_CHOICES, default="PYQ")

    # PYQ fields
    paper = models.ForeignKey(
        Paper, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="mcq_papers",
        help_text="Required for PYQ.",
    )
    year = models.PositiveSmallIntegerField(
        blank=True, null=True,
        help_text="Exam year. Required for PYQ.",
    )
    date=models.DateField(blank=True, null=True)
    shift = models.CharField(max_length=30, blank=True, null=True)
    set_code = models.CharField(max_length=30, blank=True, null=True)   # Set A / Set B

    # Mock / Other fields
    institute = models.ForeignKey(
        Institute, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="mcq_papers",
        help_text="Required for MOCK / OTHER.",
    )
    test_code = models.CharField(
        max_length=120, blank=True, null=True,
        help_text="Institute-specific test code. Required for MOCK / OTHER.",
    )
    test_name = models.CharField(max_length=250, blank=True)
    target_paper = models.ForeignKey(
        Paper, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="mock_papers",
        help_text="Real paper this mock simulates.",
    )

    # File
    pdf_file = models.FileField(
        upload_to="mcq_papers/%Y/",
        help_text="Path includes paper/year/shift/set.",
        blank=True, null=True,
    )
    answer_key_file = models.FileField(
        upload_to="mcq_papers/%Y/answer_keys/", blank=True, null=True,
        help_text="Optional answer key file. Used for auto-verification if present.",
    )


    # Parsing cache
    total_questions_declared = models.PositiveSmallIntegerField(blank=True, null=True)
    raw_ocr_text = models.TextField(
        blank=True, null=True,
        help_text="Raw OCR output. Used by parsing agents.",
    )
    questions_extracted = models.JSONField(
        default=dict,
        blank=True, null=True,
        help_text="Temporary parse cache. Cleared after Ques records are created.",
    )

    # Workflow
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="opened")
    notes = models.TextField(blank=True, null=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL, null=True, blank=True,
        related_name="uploaded_mcq_papers",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-year", "paper"]

    def __str__(self):
        if self.source_type == "PYQ":
            return f"{self.paper} — {self.year} (Shift: {self.shift or '–'}, Set: {self.set_code or '–'})"
        return f"{self.test_name or self.test_code} [{self.institute}]"

    def clean(self):
        from django.core.exceptions import ValidationError
        if self.source_type == "PYQ":
            if not self.paper_id or not self.year:
                raise ValidationError("PYQ papers require both 'paper' and 'year'.")
        elif self.source_type in ("MOCK", "OTHER"):
            if not self.institute_id or not self.test_code:
                raise ValidationError("Mock/Other papers require both 'institute' and 'test_code'.")


class ParseRun(models.Model):
    """A single parse attempt on an MCQPaper. Multiple runs are allowed."""

    STATUS_CHOICES = [
        ("created", "Created"),
        ("running", "Running"),
        ("completed", "Completed"),
        ("failed", "Failed"),
    ]

    paper = models.ForeignKey(MCQPaper, on_delete=models.CASCADE, related_name="parse_runs")
    engine = models.CharField(max_length=80)            # e.g. docling, pdfplumber, ocr
    config = models.JSONField(default=dict)
    metrics = models.JSONField(default=dict)            # e.g. questions_found, confidence_avg
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="created")
    started_at = models.DateTimeField(blank=True, null=True)
    completed_at = models.DateTimeField(blank=True, null=True)
    error = models.TextField(blank=True, null=True)

    class Meta:
        ordering = ["-started_at"]

    def __str__(self):
        return f"ParseRun [{self.engine}] on {self.paper} — {self.status}"

class QuesGroup(models.Model):
    GROUP_TYPE_CHOICES = [
        ("passage", "Passage"),
        ("direction", "Direction"),
        ("case", "Case"),
        ("data", "Data"),
        ("other", "Other"),
    ]

    group_type = models.CharField(max_length=20, choices=GROUP_TYPE_CHOICES, default="passage")
    number_of_questions = models.PositiveSmallIntegerField()
    context_html = models.TextField(blank=True, null=True)

    def __str__(self):
        return f"Group {self.id}"
    
class Ques(models.Model):
    """
    Staged question extracted from an MCQPaper.

    Questions land here first. Humans and AI agents fix formatting,
    verify the correct answer, add explanations, and tag to the paper
    syllabus tree before the question is promoted to questions.Question
    via Ques.publish().
    """

    STATUS_CHOICES = [
        ("extracted", "Extracted"),
        ("needs_fix", "Needs Fix"),
        ("verified", "Verified"),
        ("approved", "Approved"),
        ("published", "Published"),
        ("rejected", "Rejected"),
    ]

    # ------------------------------------------------------------------
    # Source
    # ------------------------------------------------------------------
    mcq_paper = models.ForeignKey(MCQPaper, on_delete=models.CASCADE, related_name="staged_questions")
    parse_run = models.ForeignKey(
        ParseRun, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="staged_questions",
    )

    # ------------------------------------------------------------------
    # Question numbering
    # ------------------------------------------------------------------
    q_no_int = models.PositiveIntegerField(blank=True, null=True)       # unique per paper
    q_no_raw = models.CharField(max_length=30, blank=True, null=True)   # as printed


    # ------------------------------------------------------------------
    # Grouping for passage/direction/case/data sets     
    # ------------------------------------------------------------------
    group = models.ForeignKey(
    QuesGroup,
    on_delete=models.SET_NULL,
    null=True,
    blank=True,
    related_name="questions"
)
    group_order = models.PositiveSmallIntegerField(blank=True, null=True)

    # ------------------------------------------------------------------
    # Content
    # ------------------------------------------------------------------
    question_html = models.TextField()
    option_a = models.TextField()
    option_b = models.TextField()
    option_c = models.TextField()
    option_d = models.TextField()
    correct_option = models.CharField(
        max_length=1, blank=True, null=True,
        help_text="A / B / C / D. May be unknown at extraction time.",
    )
    explanation_html = models.TextField(blank=True, null=True)

    # ------------------------------------------------------------------
    # Parse metadata
    # ------------------------------------------------------------------
    has_images = models.BooleanField(default=False)
    has_math = models.BooleanField(default=False)
    confidence = models.FloatField(default=0.0, help_text="Parser confidence score 0–1.")
    quality_flags = models.JSONField(
        default=list,
        help_text='QA issues, e.g. ["missing_option", "multi_col"].',
    )

    # ------------------------------------------------------------------
    # Paper context (for tagging)
    # ------------------------------------------------------------------
    paper = models.ForeignKey(
        Paper, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="staged_questions",
    )

    # ------------------------------------------------------------------
    # Tagging — paper syllabus nodes
    # ------------------------------------------------------------------
    paper_subtopic = models.ForeignKey(
        PaperSubTopic, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="staged_questions",
    )
    paper_topic = models.ForeignKey(
        PaperTopic, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="staged_questions",
    )

    # ------------------------------------------------------------------
    # Tagging — canonical flat FKs (auto-populated on save)
    # ------------------------------------------------------------------
    subject = models.ForeignKey(Subject, on_delete=models.SET_NULL, null=True, blank=True, related_name="staged_questions")
    section = models.ForeignKey(Section, on_delete=models.SET_NULL, null=True, blank=True, related_name="staged_questions")
    topic = models.ForeignKey(Topic, on_delete=models.SET_NULL, null=True, blank=True, related_name="staged_questions")
    subtopic = models.ForeignKey(SubTopic, on_delete=models.SET_NULL, null=True, blank=True, related_name="staged_questions")
    olt = models.ForeignKey(OLT, on_delete=models.SET_NULL, null=True, blank=True, related_name="staged_questions")

    # ------------------------------------------------------------------
    # Review workflow
    # ------------------------------------------------------------------
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="extracted")
    reviewer_notes = models.TextField(blank=True, null=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL, null=True, blank=True,
        related_name="reviewed_questions",
    )
    reviewed_at = models.DateTimeField(blank=True, null=True)

    # ------------------------------------------------------------------
    # Publication
    # ------------------------------------------------------------------
    published_question = models.OneToOneField(
        Question,
        on_delete=models.SET_NULL, null=True, blank=True,
        related_name="source_ques",
        help_text="Set on publication.",
    )
    fingerprint = models.CharField(
        max_length=64,
        help_text=(
            "SHA-256 of normalised question_html + option_a/b/c/d. "
            "Used for deduplication within the same MCQPaper."
        ),
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # Primary dedup guard: one unique content fingerprint per MCQPaper.
        # q_no_int uniqueness is enforced separately and is nullable-safe.
        constraints = [
            models.UniqueConstraint(
                fields=["mcq_paper", "fingerprint"],
                name="unique_ques_per_paper_fingerprint",
            ),
            models.UniqueConstraint(
                fields=["mcq_paper", "q_no_int"],
                condition=models.Q(q_no_int__isnull=False),
                name="unique_ques_q_no_int_per_paper",
            ),
        ]
        ordering = ["mcq_paper", "q_no_int"]

    def __str__(self):
        return f"Ques Q{self.q_no_raw or self.q_no_int} | {self.mcq_paper} [{self.status}]"

    # ------------------------------------------------------------------
    # Fingerprint
    # ------------------------------------------------------------------

    @staticmethod
    def _normalise(text: str) -> str:
        """
        Strip HTML tags, collapse whitespace, lowercase, and apply Unicode
        NFC normalisation so that cosmetically identical strings from
        different parse runs hash identically.
        """
        import re
        text = unicodedata.normalize("NFC", text or "")
        text = re.sub(r"<[^>]+>", " ", text)       # strip HTML tags
        text = re.sub(r"\s+", " ", text).strip()    # collapse whitespace
        return text.lower()

    def compute_fingerprint(self) -> str:
        """
        SHA-256 over the normalised concatenation of the five content fields.
        A pipe character separates fields to prevent boundary collisions.
        """
        raw = " | ".join(
            self._normalise(f)
            for f in (
                self.question_html,
                self.option_a,
                self.option_b,
                self.option_c,
                self.option_d,
            )
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    # ------------------------------------------------------------------
    # Auto-populate canonical flat FKs (mirrors Question.save logic)
    # ------------------------------------------------------------------

    def _populate_canonical_fks(self):
        if self.paper_subtopic_id:
            st = self.paper_subtopic.subtopic
            t = st.topic
            sec = t.section
            self.subtopic = st
            self.topic = t
            self.section = sec
            self.subject = sec.subject
        elif self.paper_topic_id:
            t = self.paper_topic.topic
            sec = t.section
            self.subtopic = None
            self.topic = t
            self.section = sec
            self.subject = sec.subject

    def save(self, *args, **kwargs):
        # Always keep fingerprint in sync with content.
        self.fingerprint = self.compute_fingerprint()
        self._populate_canonical_fks()
        super().save(*args, **kwargs)

    # ------------------------------------------------------------------
    # Dedup-aware entry point for the ingestion pipeline
    # ------------------------------------------------------------------

    @classmethod
    def save_or_overwrite(cls, mcq_paper, parse_run, data: dict) -> "Ques":
        """
        The canonical way for a ParseRun to persist an extracted question.

        1. Compute the fingerprint from *data* content fields.
        2. Look for an existing Ques row with the same mcq_paper + fingerprint.
        3a. Not found → create a new Ques row.
        3b. Found, status is 'published' → do NOT overwrite; return the
            existing row unchanged so reviewed work is never clobbered.
        3c. Found, status is anything else → overwrite all fields in place
            and update parse_run to the latest run.

        Parameters
        ----------
        mcq_paper : MCQPaper
            The paper this question belongs to.
        parse_run : ParseRun | None
            The current parse run (may be None for JSON ingestion).
        data : dict
            Keyword arguments matching Ques field names. Must include at
            minimum: question_html, option_a, option_b, option_c, option_d.

        Returns
        -------
        Ques
            The created or updated instance.
        """
        # Build a throwaway instance just to compute the fingerprint.
        tmp = cls(
            question_html=data.get("question_html", ""),
            option_a=data.get("option_a", ""),
            option_b=data.get("option_b", ""),
            option_c=data.get("option_c", ""),
            option_d=data.get("option_d", ""),
        )
        fingerprint = tmp.compute_fingerprint()

        try:
            existing = cls.objects.get(mcq_paper=mcq_paper, fingerprint=fingerprint)
        except cls.DoesNotExist:
            existing = None

        if existing is not None:
            if existing.status == "published":
                # Reviewed and published — never overwrite.
                return existing

            # Overwrite all incoming fields; preserve review work already done.
            for field, value in data.items():
                setattr(existing, field, value)
            existing.mcq_paper = mcq_paper
            existing.parse_run = parse_run
            existing.fingerprint = fingerprint   # already correct, explicit for clarity
            existing._populate_canonical_fks()
            existing.save()   # triggers full save (fingerprint recomputed — same result)
            return existing

        # No duplicate found — create fresh.
        instance = cls(mcq_paper=mcq_paper, parse_run=parse_run, **data)
        instance.save()   # fingerprint computed inside save()
        return instance

    # ------------------------------------------------------------------
    # Publish: promote staged question to the canonical question bank
    # ------------------------------------------------------------------
    def publish(self):
        """
        Create (or update) a questions.Question from this Ques record.
        Sets published_question and marks status as 'published'.
        """
        if self.status != "approved":
            raise ValueError("Only approved staged questions can be published.")

        q, created = Question.objects.update_or_create(
            pk=self.published_question_id if self.published_question_id else None,
            defaults=dict(
                source_type="PYQ",
                paper=self.paper,
                mcq_paper=self.mcq_paper,
                year=self.mcq_paper.year,
                q_no=self.q_no_raw or str(self.q_no_int or ""),
                question_html=self.question_html,
                option_a=self.option_a,
                option_b=self.option_b,
                option_c=self.option_c,
                option_d=self.option_d,
                correct_option=self.correct_option or "",
                explanation_html=self.explanation_html or "",
                paper_subtopic=self.paper_subtopic,
                paper_topic=self.paper_topic,
                olt=self.olt,
                check_status="checked",
                is_active=True,
            ),
        )

        self.published_question = q
        self.status = "published"
        self.save(update_fields=["published_question", "status", "updated_at"])
        return q


class QuesMedia(models.Model):
    """
    Media assets attached to a staged Ques.

    On publish, corresponding QuestionImage records are created and HTML
    placeholders in the question stem are rewritten with final image refs.
    """

    USAGE_CHOICES = [
        ("stem", "Stem"),
        ("opt_a", "Option A"),
        ("opt_b", "Option B"),
        ("opt_c", "Option C"),
        ("opt_d", "Option D"),
        ("explanation", "Explanation"),
    ]

    ques = models.ForeignKey(Ques, on_delete=models.CASCADE, related_name="media")
    file = models.ImageField(upload_to="ques_media/")
    usage = models.CharField(max_length=20, choices=USAGE_CHOICES)
    caption = models.CharField(max_length=200, blank=True, null=True)
    page_number = models.PositiveSmallIntegerField(
        blank=True, null=True,
        help_text="PDF page this image was extracted from.",
    )
    bbox = models.JSONField(
        blank=True, null=True,
        help_text="Bounding box {x0, y0, x1, y1} on the source page.",
    )
    content_hash = models.CharField(
        max_length=64, blank=True, null=True,
        help_text="SHA-256 hash for duplicate image detection.",
    )

    class Meta:
        ordering = ["ques", "usage", "page_number"]

    def __str__(self):
        return f"QuesMedia [{self.usage}] for Ques#{self.ques_id}"