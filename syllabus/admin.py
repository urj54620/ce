from django.contrib import admin
from .models import (
    Subject, Section, Topic, SubTopic,
    PaperSubject, PaperTopic, PaperSubTopic,
    TopicExamMeta, TopicDemand, SubTopicCandidate
)


@admin.register(Subject)
class SubjectAdmin(admin.ModelAdmin):
    list_display = ("name", "is_active")
    search_fields = ("name",)


@admin.register(Section)
class SectionAdmin(admin.ModelAdmin):
    list_display = ("name", "subject")
    list_filter = ("subject",)
    search_fields = ("name", "subject__name")


@admin.register(Topic)
class TopicAdmin(admin.ModelAdmin):
    list_display = ("name", "section", "weightage", "tier")
    list_filter = ("section",)
    search_fields = ("name", "section__name", "section__subject__name")


@admin.register(SubTopic)
class SubTopicAdmin(admin.ModelAdmin):
    list_display = ("name", "topic")
    list_filter = ("topic",)
    search_fields = ("name", "topic__name", "topic__section__subject__name")


@admin.register(PaperSubject)
class PaperSubjectAdmin(admin.ModelAdmin):
    list_display = ("paper", "subject", "weightage_pct")
    list_filter = ("paper", "subject")
    search_fields = ("paper__name", "subject__name")


@admin.register(PaperTopic)
class PaperTopicAdmin(admin.ModelAdmin):
    list_display = ("topic", "paper_subject", "declared", "inferred", "priority")
    list_filter = ("paper_subject", "declared", "inferred")
    search_fields = (
        "topic__name",
        "paper_subject__paper__name",
        "paper_subject__subject__name",
    )


@admin.register(PaperSubTopic)
class PaperSubTopicAdmin(admin.ModelAdmin):
    list_display = ("subtopic", "paper_topic", "declared", "inferred")
    list_filter = ("paper_topic", "declared", "inferred")
    search_fields = (
        "subtopic__name",
        "paper_topic__topic__name",
        "paper_topic__paper_subject__paper__name",
    )


@admin.register(TopicExamMeta)
class TopicExamMetaAdmin(admin.ModelAdmin):
    list_display = ("exam", "paper_topic", "pyq_count", "importance")
    list_filter = ("exam",)
    search_fields = ("exam__name", "paper_topic__topic__name")


@admin.register(TopicDemand)
class TopicDemandAdmin(admin.ModelAdmin):
    list_display = ("exam", "paper_topic", "pyq_count", "year_span")
    list_filter = ("exam",)
    search_fields = ("exam__name", "paper_topic__topic__name")


@admin.register(SubTopicCandidate)
class SubTopicCandidateAdmin(admin.ModelAdmin):
    list_display = ("name", "topic", "status")
    list_filter = ("status",)
    search_fields = ("name", "topic__name")