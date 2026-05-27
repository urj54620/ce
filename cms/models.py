# cms/models.py
from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models, transaction
from django.utils import timezone


class Role(models.Model):
    """
    Data-driven role catalog.
    """
    code = models.SlugField(max_length=50, unique=True)  # e.g. SME, QAE, EXAM_HEAD
    name = models.CharField(max_length=80)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    rank = models.PositiveIntegerField(default=100)  # display ordering only
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["rank", "name"]

    def __str__(self) -> str:
        return f"{self.name} [{self.code}]"


class Member(models.Model):
    """
    Created ONLY after a RoleApplication is approved.
    Think of this as: verified CMS operator record.
    """
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="cms_member",
    )
    primary_role = models.ForeignKey(
        Role,
        on_delete=models.PROTECT,
        related_name="members_primary",
    )

    approved_application = models.OneToOneField(
        "RoleApplication",
        on_delete=models.PROTECT,
        related_name="created_member",
    )

    is_active = models.BooleanField(default=True)

    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="cms_members_approved",
    )
    approved_at = models.DateTimeField(default=timezone.now)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"Member<{self.user}> ({self.primary_role.code})"


class MemberProfile(models.Model):
    """
    A stable profile snapshot used by CMS.
    Populated from the approved RoleApplication.
    """
    member = models.OneToOneField(
        Member,
        on_delete=models.CASCADE,
        related_name="profile",
    )

    full_name = models.CharField(max_length=120)
    phone = models.CharField(
        max_length=20,
        blank=True,
        validators=[
            RegexValidator(
                regex=r"^\+?[0-9]{8,15}$",
                message="Phone must be 8–15 digits, optionally starting with +.",
            )
        ],
    )
    email = models.EmailField(blank=True)

    bio = models.TextField(blank=True)
    city = models.CharField(max_length=80, blank=True)
    state = models.CharField(max_length=80, blank=True)
    country = models.CharField(max_length=80, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"Profile<{self.full_name}>"


class RoleApplication(models.Model):
    """
    User applies for a Role by submitting this application.
    On approval -> create Member + MemberProfile from this row.
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        SUBMITTED = "SUBMITTED", "Submitted"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        WITHDRAWN = "WITHDRAWN", "Withdrawn"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="role_applications",
    )
    requested_role = models.ForeignKey(
        Role,
        on_delete=models.PROTECT,
        related_name="applications",
    )

    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.DRAFT,
    )

    # --- Application payload (what user submitted)
    full_name = models.CharField(max_length=120)
    phone = models.CharField(
        max_length=20,
        blank=True,
        validators=[
            RegexValidator(
                regex=r"^\+?[0-9]{8,15}$",
                message="Phone must be 8–15 digits, optionally starting with +.",
            )
        ],
    )
    email = models.EmailField(blank=True)
    bio = models.TextField(blank=True)
    city = models.CharField(max_length=80, blank=True)
    state = models.CharField(max_length=80, blank=True)
    country = models.CharField(max_length=80, blank=True)

    # optional: attach evidence/links as JSON
    extra = models.JSONField(blank=True, null=True)

    submitted_at = models.DateTimeField(null=True, blank=True)

    # --- Review/decision
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="role_applications_reviewed",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["status", "created_at"]),
            models.Index(fields=["user", "status"]),
        ]
        constraints = [
            # prevent multiple active SUBMITTED apps for same user+role
            models.UniqueConstraint(
                fields=["user", "requested_role", "status"],
                condition=models.Q(status="SUBMITTED"),
                name="uniq_submitted_application_per_user_role",
            )
        ]

    def __str__(self) -> str:
        return f"RoleApplication<{self.user}> → {self.requested_role.code} ({self.status})"

    # ---------- lifecycle helpers ----------
    def submit(self) -> None:
        if self.status not in {self.Status.DRAFT}:
            raise ValidationError("Only DRAFT applications can be submitted.")
        self.status = self.Status.SUBMITTED
        self.submitted_at = timezone.now()
        self.full_clean()
        self.save(update_fields=["status", "submitted_at", "updated_at"])


        


    @transaction.atomic
    def withdraw(self) -> None:
        if self.status not in {self.Status.DRAFT, self.Status.SUBMITTED}:
            raise ValidationError("Only DRAFT or SUBMITTED applications can be withdrawn.")

        self.status = self.Status.WITHDRAWN
        self.save(update_fields=["status", "updated_at"])

    @property
    def is_editable(self) -> bool:
        return self.status == self.Status.DRAFT

    @transaction.atomic
    def approve(self, reviewer_user, note: str = "") -> Member:
        """
        Approve the application:
        - Create Member (if not exists)
        - Create MemberProfile from application fields
        - Mark application APPROVED
        """
        if self.status != self.Status.SUBMITTED:
            raise ValidationError("Only SUBMITTED applications can be approved.")

        if not self.requested_role.is_active:
            raise ValidationError("Cannot approve: requested role is inactive.")

        # prevent double approval creating duplicates
        if hasattr(self, "created_member"):
            raise ValidationError("This application already created a Member.")

        # Ensure the user doesn't already have a Member
        if hasattr(self.user, "cms_member"):
            raise ValidationError("This user is already a Member.")

        now = timezone.now()

        member = Member.objects.create(
            user=self.user,
            primary_role=self.requested_role,
            approved_application=self,
            approved_by=reviewer_user,
            approved_at=now,
            is_active=True,
        )

        MemberProfile.objects.create(
            member=member,
            full_name=self.full_name,
            phone=self.phone,
            email=self.email,
            bio=self.bio,
            city=self.city,
            state=self.state,
            country=self.country,
        )

        self.status = self.Status.APPROVED
        self.reviewed_by = reviewer_user
        self.reviewed_at = now
        self.decision_note = note
        self.save(update_fields=["status", "reviewed_by", "reviewed_at", "decision_note", "updated_at"])

        return member

    @transaction.atomic
    def reject(self, reviewer_user, note: str = "") -> None:
        if self.status != self.Status.SUBMITTED:
            raise ValidationError("Only SUBMITTED applications can be rejected.")
        now = timezone.now()
        self.status = self.Status.REJECTED
        self.reviewed_by = reviewer_user
        self.reviewed_at = now
        self.decision_note = note
        self.save(update_fields=["status", "reviewed_by", "reviewed_at", "decision_note", "updated_at"])