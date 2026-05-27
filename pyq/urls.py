from django.urls import path
from . import views

app_name = 'pyq'

urlpatterns = [
    # ---------------------------------------------------------
    # 1. DASHBOARD
    # ---------------------------------------------------------
    # The empty path '' acts as the fallback 'home' for this app
    path('', views.paper_list, name='home'),
    path('papers/', views.paper_list, name='paper_list'),
    
    # ---------------------------------------------------------
    # 2. UPLOAD MATRIX
    # ---------------------------------------------------------
    path('upload/pyq/', views.pyp_upload, name='pyp_upload'),
    path('upload/mock/', views.mock_upload, name='mock_upload'),
    path('ajax/load-target-papers/', views.load_target_papers, name='load_target_papers'),

    # ---------------------------------------------------------
    # 3. PAPER MANAGEMENT & FILES
    # ---------------------------------------------------------
    path('papers/<int:paper_id>/', views.paper_detail, name='paper_detail'),
    path('papers/<int:paper_id>/pdf/view/', views.view_pdf, name='view_pdf'),
    path('papers/<int:paper_id>/pdf/download/', views.download_pdf, name='download_pdf'),
    path('papers/<int:paper_id>/reparse/', views.trigger_reparse, name='trigger_reparse'),
    path('papers/<int:paper_id>/delete/', views.delete_paper, name='delete_paper'),

    # ---------------------------------------------------------
    # 4. REVIEW WORKSPACE (HTMX / AJAX)
    # ---------------------------------------------------------
    path('papers/<int:paper_id>/workspace/', views.review_paper_questions, name='review_paper_questions'),
    path('questions/<int:ques_id>/update/', views.update_question_ajax, name='update_question_ajax'),
]