from django.db import models


class Exam(models.Model):
    name = models.CharField(max_length=200, unique=True)
    stream = models.CharField(max_length=120, blank=True, null=True)
    parent = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="variants",
    )
    description = models.TextField(blank=True, null=True)
    nature = models.TextField(blank=True, null=True)
    scheme = models.TextField(blank=True, null=True)
    agency = models.CharField(max_length=120, blank=True, null=True)
    detailed_analysis = models.TextField(blank=True, null=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        if self.stream:
            return f"{self.parent} – {self.stream}"
        return self.name

    # ------------------------------------------------------------------
    # Convenience properties
    # ------------------------------------------------------------------

    @property
    def is_family(self):
        """True if this exam has stream variants."""
        return self.variants.exists()

    @property
    def has_streams(self):
        return self.is_family

    @property
    def is_single_stream(self):
        return self.parent is None and not self.is_family

    @property
    def stream_siblings(self):
        if self.parent:
            return self.parent.variants.exclude(pk=self.pk)
        return Exam.objects.none()


class ExamStage(models.Model):
    STAGE_TYPE_CHOICES = [
        ("mcq", "MCQ"),
        ("conventional", "Conventional"),
        ("mixed", "Mixed"),
    ]

    exam = models.ForeignKey(Exam, on_delete=models.CASCADE, related_name="stages")
    name = models.CharField(max_length=120)                          # e.g. Prelims, Tier 1
    slug = models.SlugField(max_length=140)
    order = models.PositiveSmallIntegerField()
    stage_type = models.CharField(max_length=20, choices=STAGE_TYPE_CHOICES, default="mcq")
    note = models.TextField(blank=True, null=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        unique_together = [("exam", "slug"), ("exam", "order")]
        ordering = ["exam", "order"]

    def __str__(self):
        return f"{self.exam} — {self.name}"


class Paper(models.Model):
    PAPER_TYPE_CHOICES = [
        ("mcq", "MCQ"),
        ("conventional", "Conventional"),
        ("mixed", "Mixed"),
    ]

    name = models.CharField(max_length=150)
    code = models.CharField(max_length=50, blank=True, null=True)   # e.g. GS-1
    agency = models.CharField(max_length=120, blank=True, null=True)
    exam_name = models.CharField(max_length=200, blank=True, null=True)   # human-readable, not FK
    exam_family = models.ForeignKey(
        Exam,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="papers",
        help_text="Top-level exam for provenance. Must not be a stream variant.",
    )
    paper_type = models.CharField(max_length=20, choices=PAPER_TYPE_CHOICES, default="mcq")
    nature = models.CharField(max_length=150, blank=True, null=True)
    scheme = models.CharField(max_length=150, blank=True, null=True)
    marking_scheme = models.CharField(max_length=150, blank=True, null=True)
    declared_syllabus = models.TextField(blank=True, null=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.exam_family}-{self.name}"


class ExamPaper(models.Model):
    """Junction table: assigns a Paper to an ExamStage."""

    stage = models.ForeignKey(ExamStage, on_delete=models.CASCADE, related_name="exam_papers")
    paper = models.ForeignKey(Paper, on_delete=models.CASCADE, related_name="exam_papers")
    order = models.PositiveSmallIntegerField()

    class Meta:
        unique_together = ("stage", "paper")
        ordering = ["stage", "order"]

    def __str__(self):
        return f"{self.stage} | {self.paper} (#{self.order})"