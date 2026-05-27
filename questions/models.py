from django.db import models

from syllabus.models import (
    Subject, Section, Topic, SubTopic,
    PaperSubTopic, PaperTopic, SubTopicCandidate,
)
from exams.models import Paper


class OLT(models.Model):
    """Objective Learning Tag — classifies the cognitive demand of a question."""

    name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True, null=True)
    olt_type = models.CharField(max_length=100, blank=True, null=True)

    def __str__(self):
        return self.name


class QuestionGroup(models.Model):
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

class Question(models.Model):
    # ------------------------------------------------------------------
    # Choices
    # ------------------------------------------------------------------
    CATEGORY_CHOICES = [
        ("core", "Core"),
        ("derivative", "Derivative"),
        ("peripheral", "Peripheral"),
    ]
    CHECK_STATUS_CHOICES = [
        ("pending", "Pending"),
        ("review", "Review"),
        ("checked", "Checked"),
    ]
    SOURCE_TYPE_CHOICES = [
        ("PYQ", "Previous Year Question"),
        ("AI", "AI Generated"),
    ]
    Q_CLASS_CHOICES = [
        ("PYQ", "PYQ"),
        ("A", "Class A"),
        ("B", "Class B"),
        ("C", "Class C"),
        ("D", "Class D"),
        ("E", "Class E"),
    ]
    DIFFICULTY_CHOICES = [
        ("easy", "Easy"),
        ("moderate", "Moderate"),
        ("hard", "Hard"),
    ]
    NATURE_CHOICES = [
        ("factual", "Factual"),
        ("conceptual", "Conceptual"),
        ("application", "Application"),
        ("analytical", "Analytical"),
    ]

    # ------------------------------------------------------------------
    # Workflow
    # ------------------------------------------------------------------
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, blank=True, null=True)
    check_status = models.CharField(max_length=10, choices=CHECK_STATUS_CHOICES, default="pending")
    is_active = models.BooleanField(default=True)

    # ------------------------------------------------------------------
    # Origin
    # ------------------------------------------------------------------
    source_type = models.CharField(max_length=20, choices=SOURCE_TYPE_CHOICES, default="PYQ")
    q_class = models.CharField(max_length=3, choices=Q_CLASS_CHOICES, blank=True)
    base_question = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="variants",
        help_text="Source PYQ for variant questions. Null for original PYQs.",
    )

    # ------------------------------------------------------------------
    # Exam context
    # ------------------------------------------------------------------
    paper = models.ForeignKey(Paper, on_delete=models.SET_NULL, null=True, blank=True, related_name="questions")
    year = models.IntegerField(blank=True, null=True)
    set = models.CharField(max_length=1, blank=True, null=True) # A/B/C/D
    shift = models.CharField(max_length=10, blank=True, null=True)
    q_no = models.CharField(max_length=10, blank=True, null=True)

    mcq_paper = models.ForeignKey(
        "pyq.MCQPaper",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="questions"
    )

    # ------------------------------------------------------------------
    # Grouping for passage/direction/case/data sets     
    # ------------------------------------------------------------------
    group = models.ForeignKey(
    QuestionGroup,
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
    correct_option = models.CharField(max_length=1)               # A / B / C / D
    explanation_html = models.TextField(blank=True, null=True)
    difficulty_level = models.CharField(max_length=20, choices=DIFFICULTY_CHOICES, blank=True, null=True)
    nature = models.CharField(max_length=20, choices=NATURE_CHOICES, blank=True, null=True)

    # ------------------------------------------------------------------
    # Tagging — paper syllabus nodes (scoped test creation)
    # ------------------------------------------------------------------
    paper_subtopic = models.ForeignKey(
        PaperSubTopic,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="questions",
    )
    paper_topic = models.ForeignKey(
        PaperTopic,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="questions",
        help_text="Fallback when subtopic-level tagging is not done.",
    )


     # ------------------------------------------------------------------
    # Syllabus node names assigned by LLM (for filtering without joins and tagging to fks)
    # ------------------------------------------------------------------

    subject_name = models.CharField(max_length=100, blank=True, null=True)
    section_name = models.CharField(max_length=100, blank=True, null=True)  
    topic_name = models.CharField(max_length=100, blank=True, null=True)
    subtopic_name = models.CharField(max_length=100, blank=True, null=True)
    # ------------------------------------------------------------------
    # Tagging — canonical flat FKs (auto-populated on save)
    # ------------------------------------------------------------------
    subject = models.ForeignKey(Subject, on_delete=models.SET_NULL, null=True, blank=True, related_name="questions")
    section = models.ForeignKey(Section, on_delete=models.SET_NULL, null=True, blank=True, related_name="questions")
    topic = models.ForeignKey(Topic, on_delete=models.SET_NULL, null=True, blank=True, related_name="questions")
    subtopic = models.ForeignKey(SubTopic, on_delete=models.SET_NULL, null=True, blank=True, related_name="questions")
    olt = models.ForeignKey(OLT, on_delete=models.SET_NULL, null=True, blank=True, related_name="questions")

    # ------------------------------------------------------------------
    # Current Affairs
    # ------------------------------------------------------------------
    is_current_related = models.BooleanField(default=False)
    current_year = models.PositiveSmallIntegerField(blank=True, null=True)
    current_month = models.PositiveSmallIntegerField(blank=True, null=True)
    current_date = models.DateField(blank=True, null=True)
    current_source = models.CharField(max_length=200, blank=True, null=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["paper", "year", "q_no"]

    def __str__(self):
        return f"Q{self.q_no} | {self.paper} ({self.year})"

    # ------------------------------------------------------------------
    # Auto-populate canonical flat FKs from paper syllabus nodes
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
        self._populate_canonical_fks()
        super().save(*args, **kwargs)


class QuestionImage(models.Model):
    USAGE_CHOICES = [
        ("stem", "Stem"),
        ("opt_a", "Option A"),
        ("opt_b", "Option B"),
        ("opt_c", "Option C"),
        ("opt_d", "Option D"),
        ("explanation", "Explanation"),
    ]

    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="images")
    image = models.ImageField(upload_to="question_images/")
    usage = models.CharField(max_length=20, choices=USAGE_CHOICES)
    caption = models.CharField(max_length=200, blank=True, null=True)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["question", "usage", "order"]

    def __str__(self):
        return f"Image [{self.usage}] for Q#{self.question_id}"


# ------------------------------------------------------------------
# Back-populate the M2M on SubTopicCandidate (avoids circular import
# in syllabus app — declared here where Question exists).
# ------------------------------------------------------------------
SubTopicCandidate.questions = models.ManyToManyField(
    Question,
    blank=True,
    related_name="subtopic_candidates",
)