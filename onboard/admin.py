from django.contrib import admin
from .models import WorkType, ExamOnboarding, Work, Job, WorkComment, OnboardingAudit


@admin.register(WorkType)
class WorkTypeAdmin(admin.ModelAdmin):
    list_display = ("title", "code", "order", "required")
    ordering = ("order",)


@admin.register(ExamOnboarding)
class ExamOnboardingAdmin(admin.ModelAdmin):
    list_display = ("exam", "status", "current_worktype")
    list_filter = ("status",)


@admin.register(Work)
class WorkAdmin(admin.ModelAdmin):
    list_display = ("onboarding", "work_type", "status", "assigned_to")
    list_filter = ("status", "work_type")


@admin.register(Job)
class JobAdmin(admin.ModelAdmin):
    list_display = ("title", "work", "is_done")
    list_filter = ("is_done",)


@admin.register(WorkComment)
class WorkCommentAdmin(admin.ModelAdmin):
    list_display = ("work", "author", "created_at")


@admin.register(OnboardingAudit)
class OnboardingAuditAdmin(admin.ModelAdmin):
    list_display = ("onboarding", "action", "created_at")