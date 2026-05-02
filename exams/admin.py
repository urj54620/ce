from django.contrib import admin

from .models import (
    ExamHead,
    Exam,
    ExamStage,
    Paper,
    PaperChoiceGroup,
    PaperChoice,
    ExamPaper,
)


# ---------------------------------------------------------------------------
# Inlines
# ---------------------------------------------------------------------------

class ExamInline(admin.TabularInline):
    model = Exam
    fk_name = "head"
    extra = 0
    fields = ("name", "stream", "agency", "is_active")
    verbose_name = "Stream Exam"
    verbose_name_plural = "Stream Exams"
    show_change_link = True


class ExamStageInline(admin.TabularInline):
    model = ExamStage
    extra = 0
    fields = (
        "order",
        "name",
        "slug",
        "stage_type",
        "stage_mode",
        "requires_papers",
        "is_active",
    )
    readonly_fields = ("slug",)
    ordering = ("order",)
    show_change_link = True


class PaperChoiceInline(admin.TabularInline):
    model = PaperChoice
    extra = 0
    fields = ("order", "name", "code", "is_active")
    ordering = ("order",)
    show_change_link = True


class PaperChoiceGroupInline(admin.TabularInline):
    model = PaperChoiceGroup
    extra = 0
    fields = (
        "name",
        "selection_type",
        "min_choices",
        "max_choices",
        "is_active",
    )
    show_change_link = True


class ExamPaperInline(admin.TabularInline):
    model = ExamPaper
    extra = 0
    fields = (
        "order",
        "paper",
        "paper_role",
        "choice_group",
        "choice",
        "is_qualifying",
        "marks_counted",
        "is_active",
    )
    ordering = ("order",)
    autocomplete_fields = ("paper", "choice_group", "choice")
    show_change_link = True


# ---------------------------------------------------------------------------
# ExamHead
# ---------------------------------------------------------------------------

@admin.register(ExamHead)
class ExamHeadAdmin(admin.ModelAdmin):
    list_display = ("name", "agency", "exam_count", "owned_paper_count", "is_active")
    list_filter = ("is_active", "agency")
    search_fields = ("name", "agency")

    fieldsets = (
        (None, {
            "fields": ("name", "agency", "is_active"),
        }),
        ("Details", {
            "classes": ("collapse",),
            "fields": ("description", "detailed_analysis"),
        }),
    )

    inlines = [ExamInline]

    @admin.display(description="Exams")
    def exam_count(self, obj):
        count = obj.exams.count()
        return count if count else "—"

    @admin.display(description="Owned Papers")
    def owned_paper_count(self, obj):
        count = obj.owned_papers.count()
        return count if count else "—"

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .prefetch_related("exams", "owned_papers")
        )


# ---------------------------------------------------------------------------
# Exam
# ---------------------------------------------------------------------------

@admin.register(Exam)
class ExamAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "head",
        "stream",
        "effective_agency",
        "exam_type",
        "stage_count",
        "owned_paper_count",
        "is_active",
    )
    list_filter = ("is_active", "agency", "head")
    search_fields = ("name", "stream", "agency", "head__name")
    autocomplete_fields = ("head",)
    readonly_fields = (
        "is_standalone",
        "is_stream_exam",
        "exam_group_name",
        "effective_agency",
    )

    fieldsets = (
        (None, {
            "fields": ("name", "head", "stream", "agency", "is_active"),
        }),
        ("Details", {
            "classes": ("collapse",),
            "fields": ("description", "nature", "scheme", "detailed_analysis"),
        }),
        ("Computed", {
            "classes": ("collapse",),
            "fields": (
                "is_standalone",
                "is_stream_exam",
                "exam_group_name",
                "effective_agency",
            ),
        }),
    )

    inlines = [ExamStageInline, PaperChoiceGroupInline]

    @admin.display(description="Type")
    def exam_type(self, obj):
        return "Stream Exam" if obj.head_id else "Standalone"

    @admin.display(description="Stages")
    def stage_count(self, obj):
        count = obj.stages.count()
        return count if count else "—"

    @admin.display(description="Owned Papers")
    def owned_paper_count(self, obj):
        count = obj.owned_papers.count()
        return count if count else "—"

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related("head")
            .prefetch_related("stages", "paper_choice_groups", "owned_papers")
        )


# ---------------------------------------------------------------------------
# ExamStage
# ---------------------------------------------------------------------------

@admin.register(ExamStage)
class ExamStageAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "exam",
        "order",
        "stage_type",
        "stage_mode",
        "requires_papers",
        "slug",
        "is_active",
    )
    list_filter = (
        "stage_type",
        "stage_mode",
        "requires_papers",
        "is_active",
        "exam",
    )
    search_fields = ("name", "slug", "exam__name", "exam__head__name")
    autocomplete_fields = ("exam",)
    readonly_fields = ("slug",)
    ordering = ("exam", "order")

    fieldsets = (
        (None, {
            "fields": (
                "exam",
                "name",
                "slug",
                "order",
                "stage_type",
                "stage_mode",
                "requires_papers",
                "is_active",
            ),
        }),
        ("Notes", {
            "classes": ("collapse",),
            "fields": ("note",),
        }),
    )

    inlines = [PaperChoiceGroupInline, ExamPaperInline]

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("exam", "exam__head")


# ---------------------------------------------------------------------------
# Paper
# ---------------------------------------------------------------------------

@admin.register(Paper)
class PaperAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "code",
        "ownership",
        "paper_type",
        "linked_exam_paper_count",
        "is_active",
    )
    list_filter = (
        "paper_type",
        "is_active",
        "owning_exam",
        "owning_head",
    )
    search_fields = (
        "name",
        "code",
        "declared_syllabus",
        "owning_exam__name",
        "owning_exam__head__name",
        "owning_head__name",
    )
    autocomplete_fields = ("owning_exam", "owning_head")

    fieldsets = (
        (None, {
            "fields": ("name", "code", "paper_type", "is_active"),
        }),
        ("Ownership Boundary", {
            "fields": ("owning_exam", "owning_head"),
            "description": (
                "Use owning_exam for papers belonging to one specific exam. "
                "Use owning_head for papers shared across stream exams under one ExamHead. "
                "Do not set both."
            ),
        }),
        ("Scheme & Syllabus", {
            "classes": ("collapse",),
            "fields": ("nature", "scheme", "marking_scheme", "declared_syllabus"),
        }),
    )

    @admin.display(description="Ownership")
    def ownership(self, obj):
        if obj.owning_exam_id:
            return f"Exam: {obj.owning_exam}"
        if obj.owning_head_id:
            return f"Head: {obj.owning_head}"
        return "Unassigned"

    @admin.display(description="ExamPaper Links")
    def linked_exam_paper_count(self, obj):
        count = obj.exam_papers.count()
        return count if count else "—"

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related("owning_exam", "owning_exam__head", "owning_head")
            .prefetch_related("exam_papers")
        )


# ---------------------------------------------------------------------------
# PaperChoiceGroup
# ---------------------------------------------------------------------------

@admin.register(PaperChoiceGroup)
class PaperChoiceGroupAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "exam",
        "stage",
        "selection_type",
        "min_choices",
        "max_choices",
        "choice_count",
        "is_active",
    )
    list_filter = ("selection_type", "is_active", "exam", "stage")
    search_fields = (
        "name",
        "exam__name",
        "exam__head__name",
        "stage__name",
    )
    autocomplete_fields = ("exam", "stage")
    ordering = ("exam", "stage", "name")

    fieldsets = (
        (None, {
            "fields": (
                "exam",
                "stage",
                "name",
                "selection_type",
                "min_choices",
                "max_choices",
                "is_active",
            ),
        }),
        ("Notes", {
            "classes": ("collapse",),
            "fields": ("note",),
        }),
    )

    inlines = [PaperChoiceInline]

    @admin.display(description="Choices")
    def choice_count(self, obj):
        count = obj.choices.count()
        return count if count else "—"

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related("exam", "exam__head", "stage")
            .prefetch_related("choices")
        )


# ---------------------------------------------------------------------------
# PaperChoice
# ---------------------------------------------------------------------------

@admin.register(PaperChoice)
class PaperChoiceAdmin(admin.ModelAdmin):
    list_display = ("name", "choice_group", "order", "code", "is_active")
    list_filter = ("is_active", "choice_group")
    search_fields = (
        "name",
        "code",
        "choice_group__name",
        "choice_group__exam__name",
        "choice_group__exam__head__name",
    )
    autocomplete_fields = ("choice_group",)
    ordering = ("choice_group", "order", "name")

    fieldsets = (
        (None, {
            "fields": ("choice_group", "name", "code", "order", "is_active"),
        }),
        ("Notes", {
            "classes": ("collapse",),
            "fields": ("note",),
        }),
    )

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related(
                "choice_group",
                "choice_group__exam",
                "choice_group__exam__head",
                "choice_group__stage",
            )
        )


# ---------------------------------------------------------------------------
# ExamPaper
# ---------------------------------------------------------------------------

@admin.register(ExamPaper)
class ExamPaperAdmin(admin.ModelAdmin):
    list_display = (
        "exam",
        "stage",
        "paper",
        "paper_ownership",
        "order",
        "paper_role",
        "choice_group",
        "choice",
        "is_qualifying",
        "marks_counted",
        "is_active",
    )
    list_filter = (
        "paper_role",
        "is_qualifying",
        "marks_counted",
        "is_active",
        "exam",
        "stage",
        "paper__owning_exam",
        "paper__owning_head",
    )
    search_fields = (
        "exam__name",
        "exam__head__name",
        "stage__name",
        "paper__name",
        "paper__code",
        "paper__owning_exam__name",
        "paper__owning_head__name",
        "choice_group__name",
        "choice__name",
    )
    autocomplete_fields = ("exam", "stage", "paper", "choice_group", "choice")
    ordering = ("exam", "stage", "order")

    fieldsets = (
        (None, {
            "fields": (
                "exam",
                "stage",
                "paper",
                "order",
                "paper_role",
                "is_active",
            ),
        }),
        ("Choice / Optional Configuration", {
            "classes": ("collapse",),
            "fields": ("choice_group", "choice"),
        }),
        ("Qualifying / Merit Configuration", {
            "classes": ("collapse",),
            "fields": ("is_qualifying", "marks_counted"),
        }),
        ("Notes", {
            "classes": ("collapse",),
            "fields": ("note",),
        }),
    )

    @admin.display(description="Paper Ownership")
    def paper_ownership(self, obj):
        if obj.paper.owning_exam_id:
            return f"Exam: {obj.paper.owning_exam}"
        if obj.paper.owning_head_id:
            return f"Head: {obj.paper.owning_head}"
        return "Unassigned"

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related(
                "exam",
                "exam__head",
                "stage",
                "stage__exam",
                "paper",
                "paper__owning_exam",
                "paper__owning_exam__head",
                "paper__owning_head",
                "choice_group",
                "choice",
            )
        )