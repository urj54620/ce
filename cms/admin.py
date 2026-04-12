# cms/admin.py
from __future__ import annotations

from django.contrib import admin, messages
from django.core.exceptions import ValidationError

from .models import Member, MemberProfile, Role, RoleApplication


# -----------------------
# Inlines
# -----------------------
class MemberProfileInline(admin.StackedInline):
    model = MemberProfile
    extra = 0
    can_delete = False
    readonly_fields = ("created_at", "updated_at")
    fields = (
        "full_name",
        "phone",
        "email",
        "bio",
        "city",
        "state",
        "country",
        "created_at",
        "updated_at",
    )


# -----------------------
# Role
# -----------------------
@admin.register(Role)
class RoleAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "is_active", "rank", "created_at")
    search_fields = ("name", "code")
    list_filter = ("is_active",)
    ordering = ("rank", "name")


# -----------------------
# Member
# -----------------------
@admin.register(Member)
class MemberAdmin(admin.ModelAdmin):
    list_display = ("user", "primary_role", "is_active", "approved_by", "approved_at", "created_at")
    list_filter = ("is_active", "primary_role", "approved_at")
    search_fields = ("user__username", "user__email", "profile__full_name")
    autocomplete_fields = ("user", "primary_role", "approved_by")
    readonly_fields = ("approved_application", "approved_at", "created_at")
    inlines = [MemberProfileInline]

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.select_related("user", "primary_role", "approved_by").prefetch_related("profile")


# -----------------------
# MemberProfile (optional standalone)
# -----------------------
@admin.register(MemberProfile)
class MemberProfileAdmin(admin.ModelAdmin):
    list_display = ("full_name", "member", "email", "phone", "updated_at")
    search_fields = ("full_name", "email", "phone", "member__user__username")
    autocomplete_fields = ("member",)
    readonly_fields = ("created_at", "updated_at")


# -----------------------
# RoleApplication actions
# -----------------------
@admin.action(description="Approve selected applications (creates Member + MemberProfile)")
def approve_applications(modeladmin, request, queryset):
    approved = 0
    failed = 0

    for app in queryset.select_related("user", "requested_role"):
        try:
            # Only approve SUBMITTED
            if app.status != RoleApplication.Status.SUBMITTED:
                failed += 1
                continue
            app.approve(reviewer_user=request.user, note="Approved via admin bulk action.")
            approved += 1
        except (ValidationError, Exception) as e:
            failed += 1

    if approved:
        messages.success(request, f"Approved {approved} application(s).")
    if failed:
        messages.warning(request, f"Skipped/failed {failed} application(s). (Only SUBMITTED can be approved.)")


@admin.action(description="Reject selected applications")
def reject_applications(modeladmin, request, queryset):
    rejected = 0
    failed = 0

    for app in queryset.select_related("user", "requested_role"):
        try:
            if app.status != RoleApplication.Status.SUBMITTED:
                failed += 1
                continue
            app.reject(reviewer_user=request.user, note="Rejected via admin bulk action.")
            rejected += 1
        except (ValidationError, Exception):
            failed += 1

    if rejected:
        messages.success(request, f"Rejected {rejected} application(s).")
    if failed:
        messages.warning(request, f"Skipped/failed {failed} application(s). (Only SUBMITTED can be rejected.)")


# -----------------------
# RoleApplication
# -----------------------
@admin.register(RoleApplication)
class RoleApplicationAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "requested_role",
        "status",
        "submitted_at",
        "reviewed_by",
        "reviewed_at",
        "updated_at",
    )
    list_filter = ("status", "requested_role", "submitted_at", "reviewed_at")
    search_fields = ("user__username", "user__email", "full_name", "phone", "email")
    autocomplete_fields = ("user", "requested_role", "reviewed_by")
    actions = [approve_applications, reject_applications]

    readonly_fields = ("created_at", "updated_at", "submitted_at", "reviewed_at")

    fieldsets = (
        ("Application", {
            "fields": (
                "user",
                "requested_role",
                "status",
                "submitted_at",
            )
        }),
        ("Submitted Profile", {
            "fields": (
                "full_name",
                "phone",
                "email",
                "bio",
                "city",
                "state",
                "country",
                "extra",
            )
        }),
        ("Review", {
            "fields": (
                "reviewed_by",
                "reviewed_at",
                "decision_note",
            )
        }),
        ("System", {
            "fields": (
                "created_at",
                "updated_at",
            )
        }),
    )

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.select_related("user", "requested_role", "reviewed_by")