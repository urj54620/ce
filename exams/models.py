#exams/models.py
from django.db import models
from django.core.exceptions import ValidationError
from django.utils.text import slugify


class ExamHead(models.Model):
    """
    Used only when an exam has multiple stream/variant exams.

    Example:
        ExamHead: DSSSB JE
            - Exam: DSSSB JE Civil
            - Exam: DSSSB JE Electrical
            - Exam: DSSSB JE Mechanical

    Do NOT create ExamHead for standalone exams like Civil Services Exam.
    """

    name = models.CharField(max_length=200, unique=True)
    description = models.TextField(blank=True, null=True)
    agency = models.CharField(max_length=120, blank=True, null=True)
    detailed_analysis = models.TextField(blank=True, null=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Exam Head"
        verbose_name_plural = "Exam Heads"

    def __str__(self):
        return self.name


class Exam(models.Model):
    """
    Actual exam that users prepare for.

    Standalone exam:
        Civil Services Examination
        head = None
        stream = None

    Stream exam:
        DSSSB JE Civil
        head = DSSSB JE
        stream = Civil
    """

    name = models.CharField(max_length=200)

    head = models.ForeignKey(
        ExamHead,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exams",
        help_text="Use only when this exam is a stream/variant under an ExamHead.",
    )

    stream = models.CharField(
        max_length=120,
        blank=True,
        null=True,
        help_text="Required only when this exam belongs to an ExamHead.",
    )

    description = models.TextField(blank=True, null=True)
    nature = models.TextField(blank=True, null=True)
    scheme = models.TextField(blank=True, null=True)
    agency = models.CharField(max_length=120, blank=True, null=True)
    detailed_analysis = models.TextField(blank=True, null=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["name"],
                condition=models.Q(head__isnull=True),
                name="unique_standalone_exam_name",
            ),
            models.UniqueConstraint(
                fields=["head", "stream"],
                condition=models.Q(head__isnull=False),
                name="unique_stream_per_exam_head",
            ),
        ]

    def __str__(self):
        if self.head and self.stream:
            return f"{self.head.name} – {self.stream}"
        return self.name

    def clean(self):
        errors = {}

        if self.head and not self.stream:
            errors["stream"] = "Stream is required when exam belongs to an ExamHead."

        if not self.head and self.stream:
            errors["stream"] = "Standalone exam should not have a stream."

        if errors:
            raise ValidationError(errors)

    @property
    def is_standalone(self):
        return self.head is None

    @property
    def is_stream_exam(self):
        return self.head is not None

    @property
    def exam_group_name(self):
        return self.head.name if self.head else self.name

    @property
    def effective_agency(self):
        """
        Returns exam agency if available, otherwise inherits from ExamHead.
        Useful for stream exams where agency may be stored only on the head.
        """
        if self.agency:
            return self.agency
        if self.head and self.head.agency:
            return self.head.agency
        return None

    @property
    def stream_siblings(self):
        if self.head:
            return self.head.exams.exclude(pk=self.pk)
        return Exam.objects.none()


class ExamStage(models.Model):
    STAGE_TYPE_CHOICES = [
        ("mcq", "MCQ"),
        ("conventional", "Conventional"),
        ("mixed", "Mixed"),
    ]

    STAGE_MODE_CHOICES = [
        ("written", "Written"),
        ("interview", "Interview"),
        ("physical", "Physical Test"),
        ("skill", "Skill Test"),
        ("medical", "Medical Examination"),
        ("document", "Document Verification"),
        ("other", "Other"),
    ]

    exam = models.ForeignKey(
        Exam,
        on_delete=models.CASCADE,
        related_name="stages",
    )

    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=140, blank=True)
    order = models.PositiveSmallIntegerField()

    stage_type = models.CharField(
        max_length=20,
        choices=STAGE_TYPE_CHOICES,
        default="mcq",
        help_text="Question/paper nature: MCQ, conventional, or mixed.",
    )

    stage_mode = models.CharField(
        max_length=30,
        choices=STAGE_MODE_CHOICES,
        default="written",
        help_text="Operational mode of the stage: written, interview, physical, etc.",
    )

    requires_papers = models.BooleanField(
        default=True,
        help_text="Set False for stages like interview, physical test, medical, etc.",
    )

    note = models.TextField(blank=True, null=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["exam", "order"]
        constraints = [
            models.UniqueConstraint(
                fields=["exam", "slug"],
                name="unique_stage_slug_per_exam",
            ),
            models.UniqueConstraint(
                fields=["exam", "order"],
                name="unique_stage_order_per_exam",
            ),
            models.UniqueConstraint(
                fields=["exam", "name"],
                name="unique_stage_name_per_exam",
            ),
        ]

    def __str__(self):
        return f"{self.exam} — {self.name}"

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)

    def clean(self):
        errors = {}

        if self.order is not None and self.order < 1:
            errors["order"] = "Order must be 1 or greater."

        if self.stage_mode != "written" and self.requires_papers:
            errors["requires_papers"] = (
                "Non-written stages usually should not require papers. "
                "Set requires_papers=False unless this is intentional."
            )

        if errors:
            raise ValidationError(errors)


class Paper(models.Model):
    """
    Represents a paper/assessment unit.

    Paper is not directly attached to a stage.
    Actual exam-stage mapping happens through ExamPaper.

    However, Paper has an ownership boundary:
    - owning_exam: for papers belonging to one specific exam
    - owning_head: for papers shared across stream exams under one ExamHead

    Examples:
        UPSC CSE Prelims GS Paper I
            owning_exam = UPSC Civil Services Examination

        DSSSB JE Paper I General Section
            owning_head = DSSSB JE

        DSSSB JE Civil Engineering Section
            owning_exam = DSSSB JE Civil
    """

    PAPER_TYPE_CHOICES = [
        ("mcq", "MCQ"),
        ("conventional", "Conventional"),
        ("mixed", "Mixed"),
    ]

    name = models.CharField(max_length=150)
    code = models.CharField(max_length=50, blank=True, null=True)

    owning_exam = models.ForeignKey(
        Exam,
        on_delete=models.CASCADE,
        related_name="owned_papers",
        null=True,
        blank=True,
        help_text="Use when this paper belongs to one specific exam.",
    )

    owning_head = models.ForeignKey(
        ExamHead,
        on_delete=models.CASCADE,
        related_name="owned_papers",
        null=True,
        blank=True,
        help_text="Use when this paper is shared across exams under one ExamHead.",
    )

    paper_type = models.CharField(
        max_length=20,
        choices=PAPER_TYPE_CHOICES,
        default="mcq",
    )

    nature = models.CharField(max_length=150, blank=True, null=True)
    scheme = models.CharField(max_length=150, blank=True, null=True)
    marking_scheme = models.CharField(max_length=150, blank=True, null=True)
    declared_syllabus = models.TextField(blank=True, null=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            # Paper code should be globally unique when provided.
            models.UniqueConstraint(
                fields=["code"],
                condition=models.Q(code__isnull=False) & ~models.Q(code=""),
                name="unique_paper_code_when_provided",
            ),

            # Paper name should be unique only within one owning exam.
            models.UniqueConstraint(
                fields=["owning_exam", "name"],
                condition=models.Q(owning_exam__isnull=False),
                name="unique_paper_name_per_owning_exam",
            ),

            # Paper name should be unique only within one owning ExamHead.
            models.UniqueConstraint(
                fields=["owning_head", "name"],
                condition=models.Q(owning_head__isnull=False),
                name="unique_paper_name_per_owning_head",
            ),
        ]

    def __str__(self):
        if self.code:
            return f"{self.name} ({self.code})"
        return self.name

    def clean(self):
        errors = {}

        if self.owning_exam_id and self.owning_head_id:
            errors["owning_head"] = "A paper cannot have both owning_exam and owning_head."

        if not self.owning_exam_id and not self.owning_head_id:
            errors["owning_exam"] = "Paper must belong either to a specific exam or to an ExamHead."

        if errors:
            raise ValidationError(errors)


class PaperChoiceGroup(models.Model):
    """
    Represents a paper-choice block inside one exam stage.

    Example:
        UPSC CSE Mains Optional Subject
        UPSC CSE Mains Indian Language Paper
        State PCS Optional Subject

    This is NOT for stream exams like DSSSB JE Civil/Electrical.
    Stream exams should still use ExamHead + Exam.
    """

    SELECTION_TYPE_CHOICES = [
        ("exactly_one", "Exactly One"),
        ("at_least_one", "At Least One"),
        ("any_number", "Any Number"),
    ]

    exam = models.ForeignKey(
        Exam,
        on_delete=models.CASCADE,
        related_name="paper_choice_groups",
    )

    stage = models.ForeignKey(
        ExamStage,
        on_delete=models.CASCADE,
        related_name="paper_choice_groups",
    )

    name = models.CharField(max_length=150)

    selection_type = models.CharField(
        max_length=30,
        choices=SELECTION_TYPE_CHOICES,
        default="exactly_one",
    )

    min_choices = models.PositiveSmallIntegerField(default=1)
    max_choices = models.PositiveSmallIntegerField(default=1)

    note = models.TextField(blank=True, null=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["exam", "stage", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["exam", "stage", "name"],
                name="unique_choice_group_per_exam_stage",
            )
        ]

    def __str__(self):
        return f"{self.exam} | {self.stage.name} | {self.name}"

    def clean(self):
        errors = {}

        if self.stage_id and self.exam_id:
            if self.stage.exam_id != self.exam_id:
                errors["stage"] = "Selected stage does not belong to the selected exam."

        if self.min_choices < 1:
            errors["min_choices"] = "Minimum choices must be at least 1."

        if self.max_choices < self.min_choices:
            errors["max_choices"] = "Maximum choices cannot be less than minimum choices."

        if self.selection_type == "exactly_one":
            if self.min_choices != 1 or self.max_choices != 1:
                errors["selection_type"] = (
                    "For 'Exactly One', min_choices and max_choices should both be 1."
                )

        if errors:
            raise ValidationError(errors)


class PaperChoice(models.Model):
    """
    Represents one selectable option inside a PaperChoiceGroup.

    Example:
        Choice Group: UPSC CSE Mains Optional Subject
            - Political Science
            - Sociology
            - Anthropology

        Choice Group: Indian Language Paper
            - Hindi
            - Urdu
            - Sanskrit
    """

    choice_group = models.ForeignKey(
        PaperChoiceGroup,
        on_delete=models.CASCADE,
        related_name="choices",
    )

    name = models.CharField(max_length=150)
    code = models.CharField(max_length=50, blank=True, null=True)
    order = models.PositiveSmallIntegerField(default=1)

    note = models.TextField(blank=True, null=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["choice_group", "order", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["choice_group", "name"],
                name="unique_choice_name_per_group",
            ),
            models.UniqueConstraint(
                fields=["choice_group", "code"],
                condition=models.Q(code__isnull=False) & ~models.Q(code=""),
                name="unique_choice_code_per_group_when_provided",
            ),
        ]

    def __str__(self):
        return f"{self.choice_group.name} → {self.name}"

    def clean(self):
        if self.order is not None and self.order < 1:
            raise ValidationError({"order": "Order must be 1 or greater."})


class ExamPaper(models.Model):
    """
    Connects a paper to an exam stage.

    This is the contextual paper configuration.

    Example:
        UPSC CSE Mains Essay = compulsory
        UPSC CSE Mains English = qualifying
        UPSC CSE Mains Political Science Paper I = optional under Optional Subject choice
        DSSSB JE Civil Tier I Paper = compulsory under DSSSB JE Civil exam
    """

    PAPER_ROLE_CHOICES = [
        ("compulsory", "Compulsory"),
        ("optional", "Optional"),
        ("qualifying", "Qualifying"),
    ]

    exam = models.ForeignKey(
        Exam,
        on_delete=models.CASCADE,
        related_name="exam_papers",
    )

    stage = models.ForeignKey(
        ExamStage,
        on_delete=models.CASCADE,
        related_name="exam_papers",
    )

    paper = models.ForeignKey(
        Paper,
        on_delete=models.CASCADE,
        related_name="exam_papers",
    )

    order = models.PositiveSmallIntegerField()

    paper_role = models.CharField(
        max_length=30,
        choices=PAPER_ROLE_CHOICES,
        default="compulsory",
    )

    choice_group = models.ForeignKey(
        PaperChoiceGroup,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exam_papers",
        help_text="Set only when this paper belongs to a choice/optional group.",
    )

    choice = models.ForeignKey(
        PaperChoice,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exam_papers",
        help_text="Set only when this paper belongs to a specific choice.",
    )

    is_qualifying = models.BooleanField(
        default=False,
        help_text="True if the paper must be cleared but does not contribute to merit.",
    )

    marks_counted = models.BooleanField(
        default=True,
        help_text="False for qualifying papers whose marks are not counted in merit.",
    )

    note = models.TextField(blank=True, null=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["exam", "stage", "order"]
        constraints = [
            models.UniqueConstraint(
                fields=["exam", "stage", "paper"],
                name="unique_paper_per_exam_stage",
            ),
            models.UniqueConstraint(
                fields=["exam", "stage", "order"],
                name="unique_paper_order_per_exam_stage",
            ),
        ]

    def __str__(self):
        return f"{self.exam} | {self.stage.name} | {self.paper} (#{self.order})"

    def clean(self):
        errors = {}

        if self.order is not None and self.order < 1:
            errors["order"] = "Order must be 1 or greater."

        # Stage must belong to the selected exam.
        if self.stage_id and self.exam_id:
            if self.stage.exam_id != self.exam_id:
                errors["stage"] = "Selected stage does not belong to the selected exam."

        # Paper ownership boundary validation.
        if self.paper_id and self.exam_id:
            paper = self.paper

            if paper.owning_exam_id:
                if paper.owning_exam_id != self.exam_id:
                    errors["paper"] = "This paper belongs to a different exam."

            elif paper.owning_head_id:
                if not self.exam.head_id:
                    errors["paper"] = (
                        "This paper belongs to an ExamHead, but the selected exam is standalone."
                    )
                elif paper.owning_head_id != self.exam.head_id:
                    errors["paper"] = "This paper belongs to a different ExamHead."

            else:
                errors["paper"] = "This paper has no owning exam or owning head."

        # Choice group must belong to the same exam and stage.
        if self.choice_group_id:
            if self.exam_id and self.choice_group.exam_id != self.exam_id:
                errors["choice_group"] = "Choice group does not belong to the selected exam."

            if self.stage_id and self.choice_group.stage_id != self.stage_id:
                errors["choice_group"] = "Choice group does not belong to the selected stage."

            if not self.choice_id:
                errors["choice"] = "Choice is required when a choice group is selected."

        # Choice must belong to selected choice group.
        if self.choice_id:
            if not self.choice_group_id:
                errors["choice_group"] = "Choice group is required when a choice is selected."
            elif self.choice.choice_group_id != self.choice_group_id:
                errors["choice"] = "Selected choice does not belong to the selected choice group."

        # Optional papers should belong to a choice group.
        if self.paper_role == "optional" and not self.choice_group_id:
            errors["choice_group"] = "Optional papers should belong to a choice group."

        # Qualifying paper consistency.
        if self.paper_role == "qualifying":
            if not self.is_qualifying:
                errors["is_qualifying"] = "Qualifying paper role requires is_qualifying=True."

            if self.marks_counted:
                errors["marks_counted"] = "Qualifying papers usually should have marks_counted=False."

        if errors:
            raise ValidationError(errors)