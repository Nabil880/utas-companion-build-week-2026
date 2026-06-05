"""
Auth backends: DB only. Staff with no password yet can log in with empty password (first-time),
then must set their own password. Config codes are not used for login.
"""
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend

from .utas_branches import UtasBranch

User = get_user_model()


class StaffProfileBackend(ModelBackend):
    """
    For staff (User + StaffProfile) with no usable password: allow first-time login
    with empty password only. They are then redirected to set their own password.
    Config codes are not accepted.
    """

    def authenticate(self, request, username=None, password=None, **kwargs):
        if not username:
            return None
        username = username.strip()
        password = (password or "").strip()

        try:
            user = User.objects.select_related("staff_profile").get(username__iexact=username)
        except User.DoesNotExist:
            return None
        if user.has_usable_password():
            return None  # ModelBackend handles it

        profile = getattr(user, "staff_profile", None)
        if not profile:
            # User exists but no StaffProfile – create from config so they can log in once
            from .staff_config import get_staff_by_username
            staff = get_staff_by_username(username)
            if staff and password == "":
                from .models import StaffProfile
                StaffProfile.objects.get_or_create(
                    user=user,
                    defaults={
                        "name": (staff.get("name") or "").strip() or username,
                        "email": (staff.get("email") or "").strip() or user.email,
                        "branch": UtasBranch.MUSCAT,
                        "unit": (staff.get("unit") or "").strip(),
                        "designation": (staff.get("designation") or "").strip(),
                        "initial_code": "",  # not used for auth
                    },
                )
                return user
            return None

        # First-time login: empty password only
        if password == "":
            return user
        return None


class StaffConfigBackend(ModelBackend):
    """
    Fallback: user not in DB yet but in config – create User + StaffProfile with no password,
    accept empty password once so they can set their own. Config codes are not used.
    """
    def authenticate(self, request, username=None, password=None, **kwargs):
        from .staff_config import get_staff_by_username
        if not username or (password or "").strip() != "":
            return None
        username = username.strip()
        staff = get_staff_by_username(username)
        if not staff:
            return None

        try:
            user = User.objects.get(username__iexact=username)
        except User.DoesNotExist:
            name = (staff.get("name") or "").strip()
            parts = name.split(None, 1)
            first_name = parts[0] if parts else ""
            last_name = parts[1] if len(parts) > 1 else ""
            user = User(
                username=username,
                email=(staff.get("email") or "").strip(),
                first_name=first_name,
                last_name=last_name,
            )
            user.set_unusable_password()
            user.save()
            from .models import StaffProfile
            StaffProfile.objects.get_or_create(
                user=user,
                defaults={
                    "name": name or username,
                    "email": user.email,
                    "branch": UtasBranch.MUSCAT,
                    "unit": (staff.get("unit") or "").strip(),
                    "designation": (staff.get("designation") or "").strip(),
                    "initial_code": "",
                },
            )
            return user
        if user.has_usable_password():
            return None
        return user
