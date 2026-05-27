from django.contrib import admin
from .models import Exam, ExamStage, Paper, ExamPaper


@admin.register(Exam)
class ExamAdmin(admin.ModelAdmin):
    list_display = ("name", "stream", "parent", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name",)


@admin.register(ExamStage)
class ExamStageAdmin(admin.ModelAdmin):
    list_display = ("exam", "name", "order", "stage_type")
    list_filter = ("stage_type", "exam")
    ordering = ("exam", "order")


@admin.register(Paper)
class PaperAdmin(admin.ModelAdmin):
    list_display = ("name", "paper_type", "exam_family", "is_active")
    list_filter = ("paper_type", "is_active")
    search_fields = ("name", "code")


@admin.register(ExamPaper)
class ExamPaperAdmin(admin.ModelAdmin):
    list_display = ("stage", "paper", "order")
    list_filter = ("stage",)
    ordering = ("stage", "order")