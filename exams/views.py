from django.shortcuts import render
from django.db.models import Prefetch

from .models import Exam, ExamStage, ExamPaper


def exam_hierarchy(request):
    exams = (
        Exam.objects.filter(parent__isnull=True)
        .prefetch_related(
            Prefetch(
                "stages",
                queryset=ExamStage.objects.filter(is_active=True)
                .prefetch_related(
                    Prefetch(
                        "exam_papers",
                        queryset=ExamPaper.objects.select_related("paper").order_by("order"),
                    )
                )
                .order_by("order"),
            ),
            Prefetch(
                "variants",
                queryset=Exam.objects.filter(is_active=True).prefetch_related(
                    Prefetch(
                        "stages",
                        queryset=ExamStage.objects.filter(is_active=True)
                        .prefetch_related(
                            Prefetch(
                                "exam_papers",
                                queryset=ExamPaper.objects.select_related("paper").order_by("order"),
                            )
                        )
                        .order_by("order"),
                    )
                ),
            ),
        )
        .filter(is_active=True)
        .order_by("name")
    )

    return render(request, "exams/exam_hierarchy.html", {"exams": exams})