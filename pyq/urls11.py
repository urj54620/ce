from django.urls import path
from . import views11
from . import paper_views

app_name = "pyq"

urlpatterns = [
    path("", views11.home, name="home"),

    path("pyp-upload/", views11.pyp_upload, name="pyp_upload"),
    path("mock-upload/", views11.mock_upload, name="mock_upload"),


    path("htmx/load-target-papers/", views11.load_target_papers, name="load_target_papers"),



    path('papers/', paper_views.paper_list, name='paper_list'),
    path('papers/<int:paper_id>/', paper_views.paper_detail, name='paper_detail'),
    path('papers/<int:paper_id>/view/', paper_views.view_pdf, name='view_pdf'),
    path('papers/<int:paper_id>/download/', paper_views.download_pdf, name='download_pdf'),
    path('papers/<int:paper_id>/delete/', paper_views.delete_paper, name='delete_paper'),
]