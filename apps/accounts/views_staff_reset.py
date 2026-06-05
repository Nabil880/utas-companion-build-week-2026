"""
Staff password reset: admin/staff can force a staff member to set password on next login
or set a temporary password. Staff list comes from the database (StaffProfile).
"""
import secrets
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required, user_passes_test
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages

from .models import StaffProfile
from .staff_config import get_staff_config_path, load_staff_roster

User = get_user_model()


def superuser_required(view_func):
    """Only superusers can manage staff passwords (reset/force set)."""
    return login_required(user_passes_test(lambda u: u.is_superuser)(view_func))


@superuser_required
def staff_password_reset_list(request):
    # Staff list from DB (StaffProfile)
    profiles = StaffProfile.objects.select_related("user").order_by("name")
    staff_list = [
        {
            "username": p.user.username,
            "name": p.name,
            "email": p.email,
            "has_user": True,
            "user": p.user,
            "has_usable_password": p.user.has_usable_password(),
            "searchable": " ".join([p.name or "", p.user.username or "", p.email or ""]).lower(),
        }
        for p in profiles
    ]
    config_path = get_staff_config_path()
    config_load_error = None
    if not profiles and config_path.exists():
        _, config_load_error = load_staff_roster()
    return render(request, "accounts/staff_password_reset.html", {
        "staff_list": staff_list,
        "config_path": config_path,
        "config_exists": config_path.exists(),
        "config_load_error": config_load_error,
    })


@superuser_required
def staff_password_reset_force(request, username):
    """Force user to set password on next login (set unusable password)."""
    user = get_object_or_404(User, username__iexact=username)
    user.set_unusable_password()
    user.save()
    messages.success(request, f"{user.get_full_name() or user.username} must set a password on next login.")
    return redirect("staff_password_reset")


@superuser_required
def staff_password_reset_set_temp(request, username):
    """Set a random temporary password and show it once."""
    user = get_object_or_404(User, username__iexact=username)
    temp = secrets.token_urlsafe(12)
    user.set_password(temp)
    user.save()
    messages.success(
        request,
        f"Temporary password for {user.get_full_name() or user.username}: {temp} (show this to the staff member; it won't be shown again).",
    )
    return redirect("staff_password_reset")
