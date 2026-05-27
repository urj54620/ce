from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render

from .forms import RoleApplicationForm
from .models import Role, RoleApplication
from django.views.decorators.http import require_POST


from .forms import RoleApplicationForm, RegisterForm


def register_view(request):

    if request.user.is_authenticated:
        return redirect("cms:entry_router")

    if request.method == "POST":
        form = RegisterForm(request.POST)

        if form.is_valid():
            user = form.save()

            login(request, user)

            messages.success(request, "Account created successfully.")

            return redirect("cms:application_home")

    else:
        form = RegisterForm()

    return render(request, "cms/register.html", {
        "form": form
    })

def _has_member(user):
    return user.is_authenticated and hasattr(user, "cms_member")


def landing(request):
    roles = Role.objects.filter(is_active=True).order_by("rank", "name")
    return render(
        request,
        "cms/landing.html",
        {
            "roles": roles,
            "has_member": _has_member(request.user),
        },
    )


def login_view(request):
    if request.user.is_authenticated:
        if _has_member(request.user):
            return redirect("cms:staff_dashboard")
        return redirect("cms:application_home")

    if request.method == "POST":
        username = (request.POST.get("username") or "").strip()
        password = request.POST.get("password") or ""

        user = authenticate(request, username=username, password=password)

        if user is not None:
            login(request, user)
            if _has_member(user):
                return redirect("cms:staff_dashboard")
            return redirect("cms:application_home")

        messages.error(request, "Invalid username or password.")

    return render(
        request,
        "cms/login.html",
        {
            "has_member": False,
        },
    )


def logout_view(request):
    if request.method == "POST":
        logout(request)
        messages.success(request, "You have been logged out.")
    return redirect("cms:landing")


@login_required
def entry_router(request):
    if _has_member(request.user):
        return redirect("cms:staff_dashboard")
    return redirect("cms:application_home")


@login_required
def application_home(request):
    if _has_member(request.user):
        return redirect("cms:staff_dashboard")

    applications = (
        request.user.role_applications
        .select_related("requested_role")
        .order_by("-created_at")
    )
    return render(
        request,
        "cms/application_home.html",
        {
            "applications": applications,
            "has_member": False,
        },
    )


@login_required
def application_list(request):
    if _has_member(request.user):
        return redirect("cms:staff_dashboard")

    applications = (
        request.user.role_applications
        .select_related("requested_role")
        .order_by("-created_at")
    )
    return render(
        request,
        "cms/application_list.html",
        {
            "applications": applications,
            "has_member": False,
        },
    )


@login_required
def application_create(request):
    if _has_member(request.user):
        return redirect("cms:staff_dashboard")

    if request.method == "POST":
        form = RoleApplicationForm(request.POST)
        if form.is_valid():
            app = form.save(commit=False)
            app.user = request.user
            app.status = RoleApplication.Status.DRAFT
            app.save()
            messages.success(request, "Application draft created.")
            return redirect("cms:application_detail", pk=app.pk)
    else:
        form = RoleApplicationForm()

    return render(
        request,
        "cms/application_form.html",
        {
            "form": form,
            "page_title": "Apply for a Role",
            "is_create": True,
            "has_member": False,
        },
    )


@login_required
def application_detail(request, pk):
    if _has_member(request.user):
        return redirect("cms:staff_dashboard")

    app = get_object_or_404(
        RoleApplication.objects.select_related("requested_role"),
        pk=pk,
        user=request.user,
    )

    return render(
        request,
        "cms/application_detail.html",
        {
            "app": app,
            "has_member": False,
        },
    )


@login_required
def application_edit(request, pk):
    if _has_member(request.user):
        return redirect("cms:staff_dashboard")

    app = get_object_or_404(RoleApplication, pk=pk, user=request.user)

    if app.status != RoleApplication.Status.DRAFT:
        messages.error(request, "Only draft applications can be edited.")
        return redirect("cms:application_detail", pk=app.pk)

    if request.method == "POST":
        form = RoleApplicationForm(request.POST, instance=app)
        if form.is_valid():
            form.save()
            messages.success(request, "Application draft updated.")
            return redirect("cms:application_detail", pk=app.pk)
    else:
        form = RoleApplicationForm(instance=app)

    return render(
        request,
        "cms/application_form.html",
        {
            "form": form,
            "page_title": "Edit Application",
            "is_create": False,
            "app": app,
            "has_member": False,
        },
    )


@login_required
def application_submit(request, pk):
    if _has_member(request.user):
        return redirect("cms:staff_dashboard")

    app = get_object_or_404(RoleApplication, pk=pk, user=request.user)

    if request.method == "POST":
        try:
            app.submit()
            messages.success(request, "Application submitted successfully.")
        except ValidationError as e:
            messages.error(request, str(e))
        return redirect("cms:application_detail", pk=app.pk)

    return render(
        request,
        "cms/application_submit_confirm.html",
        {
            "app": app,
            "has_member": False,
        },
    )


@login_required
def application_withdraw(request, pk):
    if _has_member(request.user):
        return redirect("cms:staff_dashboard")

    app = get_object_or_404(RoleApplication, pk=pk, user=request.user)

    if request.method == "POST":
        try:
            app.withdraw()
            messages.success(request, "Application withdrawn.")
        except ValidationError as e:
            messages.error(request, str(e))
        return redirect("cms:application_detail", pk=app.pk)

    return render(
        request,
        "cms/application_withdraw_confirm.html",
        {
            "app": app,
            "has_member": False,
        },
    )


@login_required
def staff_dashboard(request):
    if not _has_member(request.user):
        messages.error(request, "You are not an approved CMS member.")
        return redirect("cms:application_home")

    member = request.user.cms_member
    return render(
        request,
        "cms/staff_dashboard.html",
        {
            "member": member,
            "has_member": True,
        },
    )


@login_required
def staff_application_pending(request):
    if not _has_member(request.user):
        messages.error(request, "You are not an approved CMS member.")
        return redirect("cms:application_home")

    applications = (
        RoleApplication.objects
        .select_related("user", "requested_role")
        .filter(status=RoleApplication.Status.SUBMITTED)
        .order_by("submitted_at", "created_at")
    )

    return render(
        request,
        "cms/staff_application_pending.html",
        {
            "applications": applications,
            "has_member": True,
        },
    )


@login_required
def staff_application_detail(request, pk):
    if not _has_member(request.user):
        messages.error(request, "You are not an approved CMS member.")
        return redirect("cms:application_home")

    app = get_object_or_404(
        RoleApplication.objects.select_related("user", "requested_role"),
        pk=pk,
    )

    return render(
        request,
        "cms/staff_application_detail.html",
        {
            "app": app,
            "has_member": True,
        },
    )


@login_required
@require_POST
def staff_application_approve(request, pk):
    if not _has_member(request.user):
        messages.error(request, "You are not an approved CMS member.")
        return redirect("cms:application_home")

    app = get_object_or_404(RoleApplication, pk=pk)

    note = (request.POST.get("decision_note") or "").strip()

    try:
        app.approve(reviewer_user=request.user, note=note)
        messages.success(request, "Application approved and member created.")
    except ValidationError as e:
        messages.error(request, str(e))

    return redirect("cms:staff_application_pending")


@login_required
@require_POST
def staff_application_reject(request, pk):
    if not _has_member(request.user):
        messages.error(request, "You are not an approved CMS member.")
        return redirect("cms:application_home")

    app = get_object_or_404(RoleApplication, pk=pk)

    note = (request.POST.get("decision_note") or "").strip()

    try:
        app.reject(reviewer_user=request.user, note=note)
        messages.success(request, "Application rejected.")
    except ValidationError as e:
        messages.error(request, str(e))

    return redirect("cms:staff_application_pending")