# pyq/paper_views.py
from django.shortcuts import render, get_object_or_404, redirect
from django.http import HttpResponseRedirect, Http404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from google.cloud import storage
from datetime import timedelta
from .models import MCQPaper
from django.conf import settings   
from core.storage_backends import MCQPaperStorage  


# ─────────────────────────────────────────
# HELPER
# ─────────────────────────────────────────

def get_signed_url(file_name, disposition='inline', expiry_mins=15):
    client = storage.Client()
    bucket = client.bucket(settings.GS_BUCKET_NAME)

    # Prepend storage location prefix (mcq_papers/)
    storage_location = MCQPaperStorage().location
    full_path = f"{storage_location}/{file_name}"

    blob = bucket.blob(full_path)

    if not blob.exists():
        raise Http404(f"File not found in storage: {full_path}")

    url = blob.generate_signed_url(
        expiration=timedelta(minutes=expiry_mins),
        method='GET',
        response_disposition=disposition,
        response_type='application/pdf',
        version='v4',
    )
    return url


# ─────────────────────────────────────────
# LIST
# ─────────────────────────────────────────

@login_required
def paper_list(request):
    """Show ALL MCQ papers with optional status filter."""
    status_filter = request.GET.get('status', '')
    source_filter = request.GET.get('source_type', '')

    papers = MCQPaper.objects.select_related(
        'exam', 'paper', 'stream', 'institute',
        'target_exam', 'target_paper', 'created_by'
    ).order_by('-created_at')

    if status_filter:
        papers = papers.filter(status=status_filter)

    if source_filter:
        papers = papers.filter(source_type=source_filter)

    status_choices = MCQPaper._meta.get_field('status').choices
    source_choices = MCQPaper.SourceType.choices

    return render(request, 'pyq/paper_list.html', {
        'papers': papers,
        'status_filter': status_filter,
        'source_filter': source_filter,
        'status_choices': status_choices,
        'source_choices': source_choices,
        'total_count': papers.count(),
    })


# ─────────────────────────────────────────
# DETAIL
# ─────────────────────────────────────────

@login_required
def paper_detail(request, paper_id):
    """Detail view for a single MCQPaper."""
    paper = get_object_or_404(
        MCQPaper.objects.select_related(
            'exam', 'paper', 'stream', 'institute',
            'target_exam', 'target_paper', 'created_by'
        ),
        id=paper_id
    )
    return render(request, 'pyq/paper_detail.html', {'paper': paper})


# ─────────────────────────────────────────
# VIEW PDF (inline in browser)
# ─────────────────────────────────────────

@login_required
def view_pdf(request, paper_id):
    """Open PDF in a new browser tab."""
    paper = get_object_or_404(MCQPaper, id=paper_id)

    if not paper.pdf_file:
        raise Http404("No PDF attached to this paper.")

    url = get_signed_url(
        file_name=paper.pdf_file.name,
        disposition='inline',
        expiry_mins=15,
    )
    return HttpResponseRedirect(url)


# ─────────────────────────────────────────
# DOWNLOAD PDF
# ─────────────────────────────────────────

@login_required
def download_pdf(request, paper_id):
    """Force-download the PDF with a clean filename."""
    paper = get_object_or_404(MCQPaper, id=paper_id)

    if not paper.pdf_file:
        raise Http404("No PDF attached to this paper.")

    if paper.source_type == 'PYQ':
        filename = f"{paper.exam}_{paper.paper}_{paper.year}.pdf"
    else:
        filename = f"{paper.institute}_{paper.test_code}.pdf"

    # sanitize filename
    filename = filename.replace(' ', '_').replace('/', '-')

    url = get_signed_url(
        file_name=paper.pdf_file.name,
        disposition=f'attachment; filename="{filename}"',
        expiry_mins=15,
    )
    return HttpResponseRedirect(url)


# ─────────────────────────────────────────
# DELETE PAPER
# ─────────────────────────────────────────

@login_required
def delete_paper(request, paper_id):
    """Delete MCQPaper record AND its PDF file from GCS."""
    paper = get_object_or_404(MCQPaper, id=paper_id)

    if request.method == 'POST':
        paper_name = str(paper)

        # Delete file from GCS first
        if paper.pdf_file:
            try:
                client = storage.Client()
                bucket = client.bucket('ce-cms-bucket')
                blob = bucket.blob(paper.pdf_file.name)
                if blob.exists():
                    blob.delete()
            except Exception as e:
                messages.warning(request, f"Record deleted but GCS file could not be removed: {e}")

        # Delete DB record
        paper.delete()
        messages.success(request, f'"{paper_name}" has been deleted successfully.')
        return redirect('paper_list')

    # GET → show confirmation page
    return render(request, 'pyq/paper_confirm_delete.html', {'paper': paper})