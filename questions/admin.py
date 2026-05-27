from django.contrib import admin
from .models import Question, QuestionImage, OLT, QuestionGroup


@admin.register(OLT)
class OLTAdmin(admin.ModelAdmin):
    list_display = ("name", "olt_type")
    search_fields = ("name",)


class QuestionImageInline(admin.TabularInline):
    model = QuestionImage
    extra = 0


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    list_display = ("id", "paper", "year", "q_no", "q_class", "check_status")
    list_filter = ("paper", "year", "q_class", "check_status")
    search_fields = ("question_html",)
    inlines = [QuestionImageInline]
    autocomplete_fields = ("paper_topic", "paper_subtopic", "subject", "topic", "subtopic")


@admin.register(QuestionGroup)
class QuestionGroupAdmin(admin.ModelAdmin):
    list_display = ("id",)