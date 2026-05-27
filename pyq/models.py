import hashlib
import re
import unicodedata

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from core.storage_backends import MCQPaperStorage
from exams.models import Paper
from questions.models import Question, OLT
from syllabus.models import (
    Subject,
    Section,
    Topic,
    SubTopic,
    PaperSubTopic,
    PaperTopic,
)


class Institute(models.Model):
    """Non-PYQ source — coaching institute or test-series provider."""

    name = models.CharField(max_length=200, unique=True)
    code = models.CharField(max_length=60, unique=True)
    website = models.URLField(blank=True, null=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.code})"


class MCQPaper(models.Model):
    """
    Physical administered instance of a Paper in a given year/shift/set.

    Rules:
    - PYQ requires paper + year.
    - MOCK / OTHER requires institute + test_code.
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

    source_type = models.CharField(
        max_length=10,
        choices=SOURCE_TYPE_CHOICES,
        default="PYQ",
    )

    # PYQ fields
    paper = models.ForeignKey(
        Paper,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="mcq_papers",
        help_text="Required for PYQ.",
    )
    year = models.PositiveSmallIntegerField(
        blank=True,
        null=True,
        help_text="Exam year. Required for PYQ.",
    )
    date = models.DateField(blank=True, null=True)
    shift = models.CharField(max_length=30, blank=True, null=True)
    set_code = models.CharField(max_length=30, blank=True, null=True)

    # Mock / Other fields
    institute = models.ForeignKey(
        Institute,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="mcq_papers",
        help_text="Required for MOCK / OTHER.",
    )
    test_code = models.CharField(
        max_length=120,
        blank=True,
        null=True,
        help_text="Institute-specific test code. Required for MOCK / OTHER.",
    )
    test_name = models.CharField(max_length=250, blank=True)
    target_paper = models.ForeignKey(
        Paper,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="mock_papers",
        help_text="Real paper this mock simulates.",
    )

    # Direct JSON upload option
    question_set_json = models.JSONField(blank=True, null=True)

    # Files
    pdf_file = models.FileField(
        upload_to="mcq_papers/%Y/",
        storage=MCQPaperStorage(),
        blank=True,
        null=True,
        help_text="Uploaded MCQ paper PDF.",
    )
    answer_key_file = models.FileField(
        upload_to="mcq_papers/%Y/answer_keys/",
        storage=MCQPaperStorage(),
        blank=True,
        null=True,
        help_text="Optional answer key file. Used for auto-verification if present.",
    )

    processed_pdf_file = models.FileField(
        upload_to="mcq_papers/%Y/processed/",
        storage=MCQPaperStorage(),
        blank=True,
        null=True,
        help_text="The 2-col/3-col split version ready for Document AI.",
    )

    # Parsing cache
    total_questions_declared = models.PositiveSmallIntegerField(blank=True, null=True)
    raw_ocr_text = models.TextField(
        blank=True,
        null=True,
        help_text="Raw OCR output. Used by parsing agents.",
    )
    questions_extracted = models.JSONField(
        default=dict,
        blank=True,
        null=True,
        help_text="Temporary parse cache. Cleared after Ques records are created.",
    )

    # Workflow
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="opened",
    )
    notes = models.TextField(blank=True, null=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="uploaded_mcq_papers",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-year", "paper"]
        constraints = [
            models.UniqueConstraint(
                fields=["paper", "year", "shift", "set_code"],
                condition=models.Q(source_type="PYQ"),
                name="unique_pyq_mcqpaper_instance",
            ),
            models.UniqueConstraint(
                fields=["institute", "test_code"],
                condition=models.Q(source_type__in=["MOCK", "OTHER"]),
                name="unique_mock_other_test_code_per_institute",
            ),
        ]

    def __str__(self):
        if self.source_type == "PYQ":
            return (
                f"{self.paper} — {self.year} "
                f"(Shift: {self.shift or '–'}, Set: {self.set_code or '–'})"
            )
        return f"{self.test_name or self.test_code} [{self.institute}]"

    def clean(self):
        errors = {}

        if self.source_type == "PYQ":
            if not self.paper_id:
                errors["paper"] = "PYQ papers require a paper."
            if not self.year:
                errors["year"] = "PYQ papers require a year."

        elif self.source_type in ("MOCK", "OTHER"):
            if not self.institute_id:
                errors["institute"] = "Mock/Other papers require an institute."
            if not self.test_code:
                errors["test_code"] = "Mock/Other papers require a test code."

        if errors:
            raise ValidationError(errors)


class ParseRun(models.Model):
    """A single parse attempt on an MCQPaper. Multiple runs are allowed."""

    STATUS_CHOICES = [
        ("created", "Created"),
        ("running", "Running"),
        ("completed", "Completed"),
        ("failed", "Failed"),
    ]

    paper = models.ForeignKey(
        MCQPaper,
        on_delete=models.CASCADE,
        related_name="parse_runs",
    )
    engine = models.CharField(max_length=80)
    config = models.JSONField(default=dict)
    metrics = models.JSONField(default=dict)
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="created",
    )
    started_at = models.DateTimeField(blank=True, null=True)
    completed_at = models.DateTimeField(blank=True, null=True)
    error = models.TextField(blank=True, null=True)

    class Meta:
        ordering = ["-started_at"]

    def __str__(self):
        return f"ParseRun [{self.engine}] on {self.paper} — {self.status}"


class QuesGroup(models.Model):
    """Common passage/direction/case/data group for staged questions."""

    GROUP_TYPE_CHOICES = [
        ("passage", "Passage"),
        ("direction", "Direction"),
        ("case", "Case"),
        ("data", "Data"),
        ("other", "Other"),
    ]

    mcq_paper = models.ForeignKey(
        MCQPaper,
        on_delete=models.CASCADE,
        related_name="question_groups",
    )
    group_type = models.CharField(
        max_length=20,
        choices=GROUP_TYPE_CHOICES,
        default="passage",
    )
    number_of_questions = models.PositiveSmallIntegerField()
    context_html = models.TextField(blank=True, null=True)
    q_serials = models.JSONField(
        default=list,
        help_text="List of question serials (q_no_int) that belong to this group.",
    )

    class Meta:
        ordering = ["mcq_paper", "id"]

    def __str__(self):
        return f"{self.mcq_paper} | {self.group_type} group #{self.id}"


class Ques(models.Model):
    """
    Staged question extracted from an MCQPaper.

    Questions land here first. Humans and AI agents fix formatting,
    verify answers, add explanations, and tag them before a service layer
    promotes them to the final Question bank.
    """

    STATUS_CHOICES = [
        ("extracted", "Extracted"),
        ("needs_fix", "Needs Fix"),
        ("verified", "Verified"),
        ("approved", "Approved"),
        ("published", "Published"),
        ("rejected", "Rejected"),
    ]

    OPTION_CHOICES = [
        ("A", "A"),
        ("B", "B"),
        ("C", "C"),
        ("D", "D"),
        ("E", "E"),
        ("F", "F"),
    ]

    # Source
    mcq_paper = models.ForeignKey(
        MCQPaper,
        on_delete=models.CASCADE,
        related_name="staged_questions",
    )
    parse_run = models.ForeignKey(
        ParseRun,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staged_questions",
    )

    # Numbering
    q_no_int = models.PositiveIntegerField(blank=True, null=True)
    q_no_raw = models.CharField(max_length=30, blank=True, null=True)

    # Grouping
    group = models.ForeignKey(
        QuesGroup,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="questions",
    )
    group_order = models.PositiveSmallIntegerField(blank=True, null=True)

    # Content
    question_html = models.TextField()
    option_a = models.TextField()
    option_b = models.TextField()
    option_c = models.TextField()
    option_d = models.TextField()
    option_e = models.TextField(blank=True, null=True)
    option_f = models.TextField(blank=True, null=True)

    option_count = models.PositiveSmallIntegerField(
        default=4,
        help_text="Number of visible options in the question.",
    )

    correct_option = models.CharField(
        max_length=1,
        choices=OPTION_CHOICES,
        blank=True,
        null=True,
        help_text="A / B / C / D / E / F. May be unknown at extraction time.",
    )
    explanation_html = models.TextField(blank=True, null=True)

    # Optional parser/review support
    raw_text = models.TextField(blank=True, null=True)
    source_page_number = models.PositiveSmallIntegerField(blank=True, null=True)

    # Current affairs flag
    has_current_affairs = models.BooleanField(default=False)

    # Parse metadata
    has_images = models.BooleanField(default=False)
    has_math = models.BooleanField(default=False)
    is_grouped = models.BooleanField(default=False)
    confidence = models.FloatField(
        default=0.0,
        help_text="Parser confidence score 0–1.",
    )
    answer_confidence = models.FloatField(
        default=0.0,
        help_text="Answer extraction confidence score 0–1.",
    )
    quality_flags = models.JSONField(
        default=list,
        help_text='QA issues, e.g. ["missing_option", "multi_col"].',
    )
    llm_suggested_tags = models.JSONField(default=dict, blank=True)

    # Paper context
    paper = models.ForeignKey(
        Paper,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staged_questions",
    )

    # Paper syllabus nodes
    paper_subtopic = models.ForeignKey(
        PaperSubTopic,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staged_questions",
    )
    paper_topic = models.ForeignKey(
        PaperTopic,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staged_questions",
    )

    # Canonical flat FKs
    subject = models.ForeignKey(
        Subject,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staged_questions",
    )
    section = models.ForeignKey(
        Section,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staged_questions",
    )
    topic = models.ForeignKey(
        Topic,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staged_questions",
    )
    subtopic = models.ForeignKey(
        SubTopic,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staged_questions",
    )
    olt = models.ForeignKey(
        OLT,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staged_questions",
    )

    # LLM-suggested names before FK mapping
    subject_name = models.CharField(max_length=100, blank=True, null=True)
    section_name = models.CharField(max_length=100, blank=True, null=True)
    topic_name = models.CharField(max_length=100, blank=True, null=True)
    subtopic_name = models.CharField(max_length=100, blank=True, null=True)

    # Review workflow
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="extracted",
    )
    reviewer_notes = models.TextField(blank=True, null=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_questions",
    )
    reviewed_at = models.DateTimeField(blank=True, null=True)

    # Publication link only; publishing workflow belongs in service layer
    published_question = models.OneToOneField(
        Question,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="source_ques",
        help_text="Set by publishing service after promotion to Question.",
    )

    fingerprint = models.CharField(
        max_length=64,
        help_text="SHA-256 of normalised question_html + options A-F.",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["mcq_paper", "q_no_int"]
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

    def __str__(self):
        return f"Ques Q{self.q_no_raw or self.q_no_int} | {self.mcq_paper} [{self.status}]"

    @staticmethod
    def _normalise(text: str) -> str:
        text = unicodedata.normalize("NFC", text or "")
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"\s+", " ", text).strip()
        return text.lower()

    def compute_fingerprint(self) -> str:
        raw = " | ".join(
            self._normalise(value)
            for value in (
                self.question_html,
                self.option_a,
                self.option_b,
                self.option_c,
                self.option_d,
                self.option_e,
                self.option_f,
            )
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _populate_paper_from_mcq_paper(self):
        if self.paper_id or not self.mcq_paper_id:
            return

        if self.mcq_paper.source_type == "PYQ":
            self.paper = self.mcq_paper.paper
        else:
            self.paper = self.mcq_paper.target_paper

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

    def _set_option_count(self):
        if self.option_f:
            self.option_count = 6
        elif self.option_e:
            self.option_count = 5
        else:
            self.option_count = 4

    def clean(self):
        errors = {}

        if self.correct_option:
            self.correct_option = self.correct_option.upper()

        if self.option_f and not self.option_e:
            errors["option_f"] = "Option F cannot exist without Option E."

        if self.correct_option == "E" and not self.option_e:
            errors["correct_option"] = "Correct option is E, but option_e is empty."

        if self.correct_option == "F" and not self.option_f:
            errors["correct_option"] = "Correct option is F, but option_f is empty."

        if self.correct_option and self.correct_option not in dict(self.OPTION_CHOICES):
            errors["correct_option"] = "Correct option must be between A and F."

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.correct_option:
            self.correct_option = self.correct_option.upper()

        self._populate_paper_from_mcq_paper()
        self._populate_canonical_fks()
        self._set_option_count()
        self.fingerprint = self.compute_fingerprint()

        super().save(*args, **kwargs)

    @classmethod
    def save_or_overwrite(cls, mcq_paper, parse_run, data: dict) -> "Ques":
        """
        Dedup-aware entry point for ingestion.

        Priority:
        1. Match by mcq_paper + q_no_int, if q_no_int is available.
        2. Else match by mcq_paper + fingerprint.
        3. Do not overwrite published questions.
        """

        tmp = cls(
            question_html=data.get("question_html", ""),
            option_a=data.get("option_a", ""),
            option_b=data.get("option_b", ""),
            option_c=data.get("option_c", ""),
            option_d=data.get("option_d", ""),
            option_e=data.get("option_e"),
            option_f=data.get("option_f"),
        )
        fingerprint = tmp.compute_fingerprint()

        existing = None
        q_no_int = data.get("q_no_int")

        if q_no_int:
            existing = cls.objects.filter(
                mcq_paper=mcq_paper,
                q_no_int=q_no_int,
            ).first()

        if existing is None:
            existing = cls.objects.filter(
                mcq_paper=mcq_paper,
                fingerprint=fingerprint,
            ).first()

        if existing:
            if existing.status == "published":
                return existing

            protected_fields = {
                "reviewer_notes",
                "reviewed_by",
                "reviewed_at",
                "published_question",
            }

            for field, value in data.items():
                if field not in protected_fields:
                    setattr(existing, field, value)

            existing.mcq_paper = mcq_paper
            existing.parse_run = parse_run
            existing.fingerprint = fingerprint
            existing.save()
            return existing

        instance = cls(
            mcq_paper=mcq_paper,
            parse_run=parse_run,
            **data,
        )
        instance.save()
        return instance


class QuesMedia(models.Model):
    """
    Media assets attached to a staged Ques.

    On publish, a service layer can create corresponding QuestionImage records
    and rewrite HTML placeholders with final image references.
    """

    USAGE_CHOICES = [
        ("stem", "Stem"),
        ("opt_a", "Option A"),
        ("opt_b", "Option B"),
        ("opt_c", "Option C"),
        ("opt_d", "Option D"),
        ("opt_e", "Option E"),
        ("opt_f", "Option F"),
        ("explanation", "Explanation"),
    ]

    ques = models.ForeignKey(
        Ques,
        on_delete=models.CASCADE,
        related_name="media",
    )
    file = models.ImageField(upload_to="ques_media/")
    usage = models.CharField(max_length=20, choices=USAGE_CHOICES)
    caption = models.CharField(max_length=200, blank=True, null=True)
    page_number = models.PositiveSmallIntegerField(
        blank=True,
        null=True,
        help_text="PDF page this image was extracted from.",
    )
    bbox = models.JSONField(
        blank=True,
        null=True,
        help_text="Bounding box {x0, y0, x1, y1} on the source page.",
    )
    content_hash = models.CharField(
        max_length=64,
        blank=True,
        null=True,
        help_text="SHA-256 hash for duplicate image detection.",
    )

    class Meta:
        ordering = ["ques", "usage", "page_number"]

    def __str__(self):
        return f"QuesMedia [{self.usage}] for Ques#{self.ques_id}"