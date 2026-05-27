from collections import OrderedDict

from django.shortcuts import render
from django.db.models import Prefetch

from .models import ExamHead, Exam, ExamStage, ExamPaper


def prepare_stage_papers(stage):
    """
    Attach prepared paper groups to each stage.

    Adds:
        stage.compulsory_papers
        stage.optional_groups

    optional_groups format:
        [
            {
                "choice_group": PaperChoiceGroup object,
                "papers": [ExamPaper, ExamPaper, ...]
            }
        ]
    """

    compulsory_papers = []
    optional_group_map = OrderedDict()

    for ep in stage.exam_papers.all():
        if ep.paper_role == "optional":
            group = ep.choice_group

            if group not in optional_group_map:
                optional_group_map[group] = {
                    "choice_group": group,
                    "papers": [],
                }

            optional_group_map[group]["papers"].append(ep)
        else:
            compulsory_papers.append(ep)

    stage.compulsory_papers = compulsory_papers
    stage.optional_groups = list(optional_group_map.values())

    return stage


def prepare_exam_stages(exam):
    """
    Attach prepared paper groups to all stages of an exam.
    """

    for stage in exam.stages.all():
        prepare_stage_papers(stage)

    return exam


def exam_hierarchy(request):
    exam_paper_queryset = (
        ExamPaper.objects.filter(is_active=True)
        .select_related(
            "paper",
            "choice_group",
            "choice",
        )
        .order_by("order")
    )

    stage_queryset = (
        ExamStage.objects.filter(is_active=True)
        .prefetch_related(
            Prefetch(
                "exam_papers",
                queryset=exam_paper_queryset,
            )
        )
        .order_by("order")
    )

    standalone_exams = list(
        Exam.objects.filter(head__isnull=True, is_active=True)
        .prefetch_related(
            Prefetch("stages", queryset=stage_queryset)
        )
        .order_by("name")
    )

    exam_heads = list(
        ExamHead.objects.filter(is_active=True)
        .prefetch_related(
            Prefetch(
                "exams",
                queryset=Exam.objects.filter(is_active=True)
                .prefetch_related(
                    Prefetch("stages", queryset=stage_queryset)
                )
                .order_by("stream", "name"),
            )
        )
        .order_by("name")
    )

    for exam in standalone_exams:
        prepare_exam_stages(exam)

    for head in exam_heads:
        for exam in head.exams.all():
            prepare_exam_stages(exam)

    return render(
        request,
        "exams/exam_hierarchy.html",
        {
            "standalone_exams": standalone_exams,
            "exam_heads": exam_heads,
        },
    )