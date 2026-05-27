from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.urls import reverse

from exams.models import Paper
from .forms import PYQPaperUploadForm, MockPaperUploadForm
from .models import MCQPaper


@login_required
def home(request):
    papers = MCQPaper.objects.select_related(
        "exam",
      
        "exam_paper",
        "institute",
        "target_exam",
        "target_paper",
        "created_by",
    ).order_by("-created_at")[:20]
    print(papers)
    return render(request, "pyq/home.html", {"papers": papers})


@login_required
def pyp_upload(request):
    if request.method == "POST":
        form = PYQPaperUploadForm(request.POST, request.FILES)
        if form.is_valid():
            paper = form.save(commit=False)
            paper.source_type = MCQPaper.SourceType.PYQ
            paper.created_by = request.user
            paper.save()
            messages.success(request, "PYQ paper uploaded successfully.")
            return redirect(reverse("pyq:home"))
    else:
        form = PYQPaperUploadForm()

    context = {
        "form": form,
    }
    return render(request, "pyq/pyp_upload.html", context)


@login_required
def mock_upload(request):
    if request.method == "POST":
        form = MockPaperUploadForm(request.POST, request.FILES)
        if form.is_valid():
            paper = form.save(commit=False)
            paper.source_type = MCQPaper.SourceType.MOCK
            paper.created_by = request.user
            paper.save()
            messages.success(request, "Mock paper uploaded successfully.")
            return redirect(reverse("pyq:home"))
    else:
        form = MockPaperUploadForm()

    context = {
        "form": form,
    }
    return render(request, "pyq/mock_upload.html", context)





@login_required
def load_target_papers(request):
    exam_id = request.GET.get("target_exam")
    selected_paper = request.GET.get("target_paper")

    papers = Paper.objects.none()
    if exam_id:
        papers = Paper.objects.filter(
            exam_id=exam_id,
            is_active=True,
        ).order_by("name")

    html = render_to_string(
        "pyq/partials/target_paper_dropdown.html",
        {
            "papers": papers,
            "selected_paper": selected_paper,
        },
        request=request,
    )
    return HttpResponse(html)