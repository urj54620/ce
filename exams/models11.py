from django.db import models
from django.core.exceptions import ValidationError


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
        if self.parent:
            return f"{self.parent.name} – {self.stream or self.name}"
        return self.name

    def clean(self):
        errors = {}

        if self.parent_id == self.id:
            errors["parent"] = "An exam cannot be its own parent."

        if self.parent and not self.stream:
            errors["stream"] = "Stream is required for a variant exam."

        if not self.parent and self.stream:
            errors["stream"] = "Root exam should not have a stream value."

        if errors:
            raise ValidationError(errors)

    @property
    def is_root(self):
        return self.parent is None

    @property
    def is_variant(self):
        return self.parent is not None

    @property
    def has_variants(self):
        return self.variants.exists()

    @property
    def family(self):
        return self.parent if self.parent else self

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
    name = models.CharField(max_length=120)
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

    def clean(self):
        if self.order < 1:
            raise ValidationError({"order": "Order must be 1 or greater."})


class Paper(models.Model):
    PAPER_TYPE_CHOICES = [
        ("mcq", "MCQ"),
        ("conventional", "Conventional"),
        ("mixed", "Mixed"),
    ]

    name = models.CharField(max_length=150)
    code = models.CharField(max_length=50, blank=True, null=True)
    agency = models.CharField(max_length=120, blank=True, null=True)

    exam = models.ForeignKey(
        Exam,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="stream_papers",
        help_text="Stream-specific paper. Leave blank for common papers.",
    )
    exam_family = models.ForeignKey(
        Exam,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="papers",
        help_text="Root exam to which this paper belongs.",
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
        if self.exam:
            return f"{self.exam} - {self.name}"
        if self.exam_family:
            return f"{self.exam_family} - {self.name}"
        return self.name

    def clean(self):
        errors = {}

        if not self.exam_family:
            errors["exam_family"] = "Exam family is required."
        elif self.exam_family.parent is not None:
            errors["exam_family"] = "Exam family must be a root exam."

        if self.exam:
            if self.exam.parent is None:
                errors["exam"] = "Exam must be a stream variant."
            elif self.exam_family and self.exam.parent_id != self.exam_family_id:
                errors["exam"] = "Stream exam must belong to the selected exam family."

        if errors:
            raise ValidationError(errors)


class ExamPaper(models.Model):
    stage = models.ForeignKey(ExamStage, on_delete=models.CASCADE, related_name="exam_papers")
    paper = models.ForeignKey(Paper, on_delete=models.CASCADE, related_name="exam_papers")
    order = models.PositiveSmallIntegerField()

    class Meta:
        unique_together = [
            ("stage", "paper"),
            ("stage", "order"),
        ]
        ordering = ["stage", "order"]

    def __str__(self):
        return f"{self.stage} | {self.paper} (#{self.order})"