#pyq/models.py

import logging
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import HttpResponse, HttpResponseRedirect, Http404, JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.http import require_POST
from google.cloud import storage

from core.storage_backends import MCQPaperStorage
from exams.models import Exam, Paper
from .forms import PYQPaperUploadForm, MockPaperUploadForm
from .models import MCQPaper, Ques
from .tasks import parse_paper_task

logger = logging.getLogger(__name__)


# =====================================================================
# GCS HELPER FUNCTION
# =====================================================================

def get_signed_url(file_name, disposition='inline', expiry_mins=15):
    """Generates a secure 15-minute temporary URL for Google Cloud Storage files."""
    client = storage.Client()
    bucket = client.bucket(settings.GS_BUCKET_NAME)

    # FIX: Do not manually join with 'location'. 
    # file_name (from paper.pdf_file.name) is already the full path 
    # within the bucket if using django-storages correctly.
    blob = bucket.blob(file_name)

    if not blob.exists():
        # For debugging, log the actual path we are looking for
        logger.error(f"GCS File check failed at path: {file_name}")
        raise Http404(f"File not found in storage: {file_name}")

    url = blob.generate_signed_url(
        expiration=timedelta(minutes=expiry_mins),
        method='GET',
        response_disposition=disposition,
        # Only set response_type if you are certain it's a PDF. 
        # If the file might be something else, remove this argument.
        content_type='application/pdf', 
        version='v4',
    )
    return url


# =====================================================================
# 1. DASHBOARD LIST
# =====================================================================

@login_required
def paper_list(request):
    """Show ALL MCQ papers with multi-select filters."""
    status_filter = request.GET.get('status', '')
    selected_exams = request.GET.getlist('exams')
    selected_papers = request.GET.getlist('papers')

    # Base QuerySet - Correctly mapped to the models schema
    papers = MCQPaper.objects.select_related(
        'paper__owning_exam', 'paper__owning_head',
        'institute', 
        'target_paper__owning_exam', 'target_paper__owning_head', 
        'created_by'
    ).order_by('-created_at')

    # Apply Filters
    if status_filter:
        papers = papers.filter(status=status_filter)
        
    if selected_exams:
        papers = papers.filter(
            Q(paper__owning_exam__id__in=selected_exams) |
            Q(paper__owning_head__id__in=selected_exams) |
            Q(target_paper__owning_exam__id__in=selected_exams) |
            Q(target_paper__owning_head__id__in=selected_exams)
        )
        
    if selected_papers:
        papers = papers.filter(
            Q(paper__id__in=selected_papers) | 
            Q(target_paper__id__in=selected_papers)
        )

    # Context Data
    status_choices = MCQPaper.STATUS_CHOICES
    source_choices = MCQPaper.SOURCE_TYPE_CHOICES 
    
    available_exams = Exam.objects.filter(is_active=True).order_by('name')
    available_papers = Paper.objects.filter(is_active=True).order_by('name')

    return render(request, 'pyq/paper_list.html', {
        'papers': papers.distinct(),
        'status_filter': status_filter,
        'selected_exams': [int(e) for e in selected_exams if e.isdigit()],
        'selected_papers': [int(p) for p in selected_papers if p.isdigit()],
        'status_choices': status_choices,
        'source_choices': source_choices,
        'available_exams': available_exams,
        'available_papers': available_papers,
        'total_count': papers.count(),
    })


# =====================================================================
# 2. UPLOADS
# =====================================================================

@login_required
def pyp_upload(request):
    if request.method == "POST":
        form = PYQPaperUploadForm(request.POST, request.FILES)
        if form.is_valid():
            paper = form.save(commit=False)
            paper.source_type = "PYQ"
            paper.created_by = request.user
            paper.status = 'uploaded'
            paper.save()
            
            messages.success(request, "PYQ paper uploaded successfully. Ready for processing!")
            return redirect(reverse("pyq:paper_list"))
    else:
        form = PYQPaperUploadForm()

    return render(request, "pyq/pyp_upload.html", {"form": form})


@login_required
def mock_upload(request):
    if request.method == "POST":
        form = MockPaperUploadForm(request.POST, request.FILES)
        if form.is_valid():
            paper = form.save(commit=False)
            paper.source_type = "MOCK"
            paper.created_by = request.user
            paper.status = 'uploaded'
            paper.save()
            
            messages.success(request, "Mock paper uploaded successfully.")
            return redirect(reverse("pyq:paper_list"))
    else:
        form = MockPaperUploadForm()

    return render(request, "pyq/mock_upload.html", {"form": form})


@login_required
def load_target_papers(request):
    """AJAX helper to load related papers in the dropdowns."""
    exam_id = request.GET.get("target_exam")
    selected_paper = request.GET.get("target_paper")

    papers = Paper.objects.none()
    if exam_id:
        papers = Paper.objects.filter(owning_exam_id=exam_id, is_active=True).order_by("name")

    html = render_to_string(
        "pyq/partials/target_paper_dropdown.html",
        {"papers": papers, "selected_paper": selected_paper},
        request=request,
    )
    return HttpResponse(html)


# =====================================================================
# 3. PAPER DETAIL & FILE MANAGEMENT
# =====================================================================

@login_required
def paper_detail(request, paper_id):
    paper = get_object_or_404(MCQPaper, id=paper_id)
    return render(request, 'pyq/paper_detail.html', {'paper': paper})


@login_required
def view_pdf(request, paper_id):
    paper = get_object_or_404(MCQPaper, id=paper_id)
    if not paper.pdf_file:
        raise Http404("No PDF attached to this paper.")
    
    url = get_signed_url(paper.pdf_file.name, disposition='inline')
    return HttpResponseRedirect(url)


@login_required
def download_pdf(request, paper_id):
    paper = get_object_or_404(MCQPaper, id=paper_id)
    if not paper.pdf_file:
        raise Http404("No PDF attached to this paper.")

    if paper.source_type == 'PYQ':
        filename = f"PYQ_{paper.year}.pdf"
    else:
        filename = f"MOCK_{paper.test_code}.pdf"

    url = get_signed_url(file_name=paper.pdf_file.name, disposition=f'attachment; filename="{filename}"')
    return HttpResponseRedirect(url)


@login_required
@require_POST
def trigger_reparse(request, paper_id):
    """Triggers the Celery Extraction Task manually."""
    paper = get_object_or_404(MCQPaper, id=paper_id)
    engine = request.POST.get('engine', 'hybrid')
    
    paper.status = 'parsing'
    paper.save()
    
    parse_paper_task.delay(paper.id, engine=engine)
    messages.success(request, f"Re-parsing triggered using engine: {engine}")
    return redirect('pyq:paper_detail', paper_id=paper.id)


@login_required
def delete_paper(request, paper_id):
    """Deletes the db record AND the physical file from GCS."""
    paper = get_object_or_404(MCQPaper, id=paper_id)

    if request.method == 'POST':
        if paper.pdf_file:
            try:
                client = storage.Client()
                bucket = client.bucket(settings.GS_BUCKET_NAME)
                blob = bucket.blob(f"{MCQPaperStorage().location}/{paper.pdf_file.name}")
                if blob.exists():
                    blob.delete()
            except Exception as e:
                logger.error(f"GCS Deletion Failed: {e}")
                messages.warning(request, "Record deleted but GCS file could not be removed.")

        paper.delete()
        messages.success(request, "Paper has been deleted successfully.")
        return redirect('pyq:paper_list')

    return render(request, 'pyq/paper_confirm_delete.html', {'paper': paper})


# =====================================================================
# 4. REVIEW WORKSPACE
# =====================================================================

@login_required
def review_paper_questions(request, paper_id):
    """HTMX Workspace - Renders the dual pane UI."""
    paper = get_object_or_404(MCQPaper, id=paper_id)
    return HttpResponse(f"Placeholder Workspace View for Paper {paper.id}")


@login_required
@require_POST
def update_question_ajax(request, ques_id):
    """Handles async saves from the HTMX cards."""
    return JsonResponse({'status': 'success', 'message': 'AJAX Hooked Up.'})