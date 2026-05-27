from django.urls import path
from .views import exam_hierarchy

app_name = "exams"

urlpatterns = [
    path("exam-hierarchy/", exam_hierarchy, name="exam_hierarchy"),
]