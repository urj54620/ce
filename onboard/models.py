
# onboard/models.py

from django.conf import settings
from django.db import models
from django.utils import timezone


class TimeStampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class WorkType(models.Model):
    """
    Reusable Work template (pipeline step).
    """
   

    
    title = models.CharField(max_length=180, unique=True)
    code = models.CharField(max_length=60, unique=True)
    description = models.TextField(blank=True, null=True)

    order = models.PositiveSmallIntegerField(default=0, help_text="Order in onboarding pipeline")
    required = models.BooleanField(default=True)
    auto_trigger = models.BooleanField(default=False)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="created_worktypes"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["order"]
        indexes = [
            models.Index(fields=["order"]),
        ]

    def __str__(self):
        return f"{self.order}. {self.title} ({self.code})"


class ExamOnboarding(TimeStampedModel):
    """
    One onboarding run for one Exam.
    """
    exam = models.OneToOneField("exams.Exam", on_delete=models.CASCADE, related_name="onboarding")

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="created_onboardings"
    )

    current_worktype = models.ForeignKey(
        WorkType, null=True, blank=True, on_delete=models.SET_NULL, related_name="current_for_onboardings"
    )

    status = models.CharField(
        max_length=30,
        default="in_progress",
        choices=[
            ("in_progress", "In progress"),
            ("blocked", "Blocked"),
            ("completed", "Completed"),
            ("cancelled", "Cancelled"),
        ],
        db_index=True,
    )

    notes = models.TextField(blank=True, null=True)

    class Meta:
        indexes = [
            models.Index(fields=["status"]),
        ]

    def __str__(self):
        return f"Onboarding: {self.exam.name} [{self.status}]"

    def next_worktype(self):
        """
        Returns the next WorkType after the current_worktype, or first if none.
        """
        if self.current_worktype is None:
            return WorkType.objects.order_by("order").first()
        return WorkType.objects.filter(order__gt=self.current_worktype.order).order_by("order").first()


class Work(TimeStampedModel):
    """
    Concrete execution of a WorkType for a given ExamOnboarding.
    """
    onboarding = models.ForeignKey(ExamOnboarding, on_delete=models.CASCADE, related_name="works")
    work_type = models.ForeignKey(WorkType, on_delete=models.CASCADE, related_name="works")

    status = models.CharField(
        max_length=24,
        choices=[
            ("not_started", "Not started"),
            ("in_progress", "In progress"),
            ("in_review", "In review"),
            ("completed", "Completed"),
            ("blocked", "Blocked"),
        ],
        default="not_started",
        db_index=True,
    )

    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="assigned_works"
    )
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    payload = models.JSONField(default=dict, blank=True, help_text="Work-specific structured data")
    attachments = models.JSONField(default=list, blank=True, help_text="List of files/URLs")
    meta = models.JSONField(default=dict, blank=True, help_text="Computed metadata (counts, errors, etc.)")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["onboarding", "work_type"], name="unique_onboarding_worktype"),
        ]
        ordering = ["work_type__order"]
        indexes = [
            models.Index(fields=["onboarding", "status"]),
            models.Index(fields=["work_type", "status"]),
        ]

    def __str__(self):
        return f"{self.onboarding.exam.name} :: {self.work_type.title} [{self.status}]"

    def start(self, user):
        self.status = "in_progress"
        self.started_at = timezone.now()
        if not self.assigned_to:
            self.assigned_to = user
        self.save(update_fields=["status", "started_at", "assigned_to", "updated_at"])

    def complete(self, user=None, auto=False):
        # (Optional) validate payload before completion in service layer
        self.status = "completed"
        self.completed_at = timezone.now()
        self.save(update_fields=["status", "completed_at", "updated_at"])

    def reopen(self, user=None, reason=None):
        self.status = "in_progress"
        self.completed_at = None
        self.save(update_fields=["status", "completed_at", "updated_at"])

        if reason and user:
            WorkComment.objects.create(work=self, author=user, body=f"Reopened: {reason}")


class Job(TimeStampedModel):
    """
    Checklist item under a Work (your 'Task' layer).
    """
    work = models.ForeignKey(Work, on_delete=models.CASCADE, related_name="jobs")
    title = models.CharField(max_length=240)
    description = models.TextField(blank=True, null=True)

    is_done = models.BooleanField(default=False, db_index=True)
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="assigned_jobs"
    )
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["is_done", "created_at"]
        indexes = [
            models.Index(fields=["work", "is_done"]),
        ]

    def __str__(self):
        return f"{self.title} ({'done' if self.is_done else 'pending'})"

    def mark_done(self, user=None):
        self.is_done = True
        self.completed_at = timezone.now()
        self.save(update_fields=["is_done", "completed_at", "updated_at"])


class WorkComment(TimeStampedModel):
    work = models.ForeignKey(Work, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    body = models.TextField()
    is_internal = models.BooleanField(default=True)

    class Meta:
        ordering = ["-created_at"]


class OnboardingAudit(TimeStampedModel):
    """
    Audit trail for state changes.
    """
    onboarding = models.ForeignKey(ExamOnboarding, on_delete=models.CASCADE, related_name="audits")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=120)
    details = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["onboarding", "created_at"]),
        ]