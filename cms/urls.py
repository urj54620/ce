from django.urls import path
from . import views

app_name = "cms"

urlpatterns = [
    path("", views.landing, name="landing"),
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("register/", views.register_view, name="register"),


    path("entry/", views.entry_router, name="entry_router"),

    
    path("applications/", views.application_home, name="application_home"),
    path("applications/list/", views.application_list, name="application_list"),
    path("applications/new/", views.application_create, name="application_create"),
    path("applications/<int:pk>/", views.application_detail, name="application_detail"),
    path("applications/<int:pk>/edit/", views.application_edit, name="application_edit"),
    path("applications/<int:pk>/submit/", views.application_submit, name="application_submit"),
    path("applications/<int:pk>/withdraw/", views.application_withdraw, name="application_withdraw"),
    
    
    path("staff/dashboard/", views.staff_dashboard, name="staff_dashboard"),

    path("staff/applications/pending/", views.staff_application_pending, name="staff_application_pending"),
    path("staff/applications/<int:pk>/", views.staff_application_detail, name="staff_application_detail"),
    path("staff/applications/<int:pk>/approve/", views.staff_application_approve, name="staff_application_approve"),
    path("staff/applications/<int:pk>/reject/", views.staff_application_reject, name="staff_application_reject"),


]