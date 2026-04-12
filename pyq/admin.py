from django.contrib import admin
from .models import Institute, MCQPaper, ParseRun, Ques, QuesMedia


@admin.register(Institute)
class InstituteAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "is_active")
    search_fields = ("name",)


@admin.register(MCQPaper)
class MCQPaperAdmin(admin.ModelAdmin):
    list_display = ("paper", "year", "source_type", "status")
    list_filter = ("source_type", "status")
    search_fields = ("test_name",)


@admin.register(ParseRun)
class ParseRunAdmin(admin.ModelAdmin):
    list_display = ("paper", "engine", "status", "started_at")
    list_filter = ("status",)


class QuesMediaInline(admin.TabularInline):
    model = QuesMedia
    extra = 0


@admin.register(Ques)
class QuesAdmin(admin.ModelAdmin):
    list_display = ("id", "mcq_paper", "q_no_int", "status", "confidence")
    list_filter = ("status", "mcq_paper")
    search_fields = ("question_html",)
    inlines = [QuesMediaInline]