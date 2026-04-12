from django.db import models


# ---------------------------------------------------------------------------
# Canonical Knowledge Hierarchy
# ---------------------------------------------------------------------------

class Subject(models.Model):
    name = models.CharField(max_length=150, unique=True)
    slug = models.SlugField(max_length=160, blank=True, null=True)
    canonical_syllabus = models.TextField(blank=True, null=True)
    notes = models.TextField(blank=True, null=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Section(models.Model):
    subject = models.ForeignKey(Subject, on_delete=models.CASCADE, related_name="sections")
    name = models.CharField(max_length=200)

    class Meta:
        unique_together = ("subject", "name")
        ordering = ["subject", "name"]

    def __str__(self):
        return f"{self.subject.name} → {self.name}"


class Topic(models.Model):
    section = models.ForeignKey(Section, on_delete=models.CASCADE, related_name="topics")
    name = models.CharField(max_length=200)
    weightage = models.FloatField(default=0.0)
    tier = models.CharField(max_length=10, blank=True)          # Tier 1 / 2 / 3
    total_questions = models.PositiveIntegerField(default=0)
    canonical_description = models.TextField(blank=True, null=True)

    class Meta:
        unique_together = ("section", "name")
        ordering = ["section", "name"]

    def __str__(self):
        return f"{self.section} → {self.name}"


class SubTopic(models.Model):
    topic = models.ForeignKey(Topic, on_delete=models.CASCADE, related_name="subtopics")
    name = models.CharField(max_length=200)
    canonical_description = models.TextField(blank=True, null=True)

    class Meta:
        unique_together = ("topic", "name")
        ordering = ["topic", "name"]

    def __str__(self):
        return f"{self.topic} → {self.name}"


# ---------------------------------------------------------------------------
# Paper Syllabus Layer
# NOTE: FK to exams.Paper uses a string ref to avoid circular imports.
# ---------------------------------------------------------------------------

class PaperSubject(models.Model):
    paper = models.ForeignKey(
        "exams.Paper",
        on_delete=models.CASCADE,
        related_name="paper_subjects",
    )
    subject = models.ForeignKey(Subject, on_delete=models.PROTECT, related_name="paper_subjects")
    declared_syllabus = models.TextField(blank=True, null=True)
    weightage_pct = models.FloatField(default=0.0)
    subject_order = models.PositiveIntegerField(blank=True, null=True)

    class Meta:
        unique_together = ("paper", "subject")
        ordering = ["paper", "subject_order", "subject"]

    def __str__(self):
        return f"{self.paper} | {self.subject}"


class PaperTopic(models.Model):
    DEPTH_CHOICES = [
        ("awareness", "Awareness"),
        ("application", "Application"),
        ("analytical", "Analytical"),
    ]

    paper_subject = models.ForeignKey(PaperSubject, on_delete=models.CASCADE, related_name="paper_topics")
    topic = models.ForeignKey(Topic, on_delete=models.PROTECT, related_name="paper_topics")
    declared = models.BooleanField(default=False)
    inferred = models.BooleanField(default=False)
    depth_level = models.CharField(max_length=20, choices=DEPTH_CHOICES, blank=True, null=True)
    scope_notes = models.TextField(blank=True, null=True)
    priority = models.PositiveIntegerField(blank=True, null=True)

    class Meta:
        unique_together = ("paper_subject", "topic")
        ordering = ["paper_subject", "priority", "topic"]

    def __str__(self):
        return f"{self.paper_subject} → {self.topic.name}"


class PaperSubTopic(models.Model):
    paper_topic = models.ForeignKey(PaperTopic, on_delete=models.CASCADE, related_name="paper_subtopics")
    subtopic = models.ForeignKey(SubTopic, on_delete=models.PROTECT, related_name="paper_subtopics")
    declared = models.BooleanField(default=False)
    inferred = models.BooleanField(default=False)
    scope_notes = models.TextField(blank=True, null=True)
    priority = models.PositiveIntegerField(blank=True, null=True)

    class Meta:
        unique_together = ("paper_topic", "subtopic")
        ordering = ["paper_topic", "priority", "subtopic"]

    def __str__(self):
        return f"{self.paper_topic} → {self.subtopic.name}"


# ---------------------------------------------------------------------------
# Analytics Overlays
# NOTE: FK to exams.Exam uses a string ref.
# ---------------------------------------------------------------------------

class TopicExamMeta(models.Model):
    exam = models.ForeignKey("exams.Exam", on_delete=models.CASCADE, related_name="topic_exam_metas")
    paper_topic = models.ForeignKey(PaperTopic, on_delete=models.CASCADE, related_name="exam_metas")
    weightage_pct = models.FloatField(default=0.0)
    pyq_count = models.PositiveIntegerField(default=0)
    importance = models.FloatField(default=0.0)
    difficulty = models.FloatField(default=0.0)
    last_asked_year = models.IntegerField(blank=True, null=True)
    short_summary = models.TextField(blank=True, null=True)

    class Meta:
        unique_together = ("exam", "paper_topic")

    def __str__(self):
        return f"{self.exam} | {self.paper_topic}"


class TopicDemand(models.Model):
    exam = models.ForeignKey("exams.Exam", on_delete=models.SET_NULL, null=True, blank=True, related_name="topic_demands")
    paper_topic = models.ForeignKey(PaperTopic, on_delete=models.SET_NULL, null=True, blank=True, related_name="demand_reports")
    demand_insights = models.TextField()
    model_used = models.CharField(max_length=150, blank=True, null=True)
    pyq_count = models.PositiveIntegerField(default=0)
    year_span = models.CharField(max_length=80, blank=True, null=True)   # e.g. "2015–2024"
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Demand: {self.paper_topic} [{self.exam}]"


class SubTopicCandidate(models.Model):
    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("approved", "Approved"),
        ("rejected", "Rejected"),
    ]

    topic = models.ForeignKey(Topic, on_delete=models.CASCADE, related_name="subtopic_candidates")
    name = models.CharField(max_length=250)
    description = models.TextField(blank=True, null=True)
    demand = models.TextField(blank=True, null=True)
    sequence_number = models.PositiveIntegerField(blank=True, null=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    suggested_by = models.CharField(max_length=150, blank=True, null=True)
    approved_at = models.DateTimeField(blank=True, null=True)
    # M2M to questions.Question — declared in questions app to avoid circular import
    # questions = models.ManyToManyField("questions.Question", blank=True, related_name="subtopic_candidates")

    def __str__(self):
        return f"Candidate: {self.name} under {self.topic}"