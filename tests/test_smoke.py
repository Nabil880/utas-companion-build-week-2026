"""
Smoke: Django boots cleanly and critical named routes resolve.
"""

from django.core.management import call_command
from django.test import SimpleTestCase
from django.urls import NoReverseMatch, reverse


class SmokeTests(SimpleTestCase):
    def test_management_check_passes(self):
        call_command("check", verbosity=0)

    def test_key_named_routes_resolve(self):
        names = [
            "dashboard_home",
            "login",
            "logout",
            "cdp_list",
            "exam_moderation_list",
            "final_results_list",
            "workflow_detail",
            "task_detail",
            "admin:index",
        ]
        for name in names:
            with self.subTest(name=name):
                kwargs = {}
                if name == "workflow_detail":
                    kwargs = {"workflow_id": 1}
                elif name == "task_detail":
                    kwargs = {"task_id": 1}
                try:
                    path = reverse(name, kwargs=kwargs)
                except NoReverseMatch as e:
                    self.fail(f"reverse({name!r}) failed: {e}")
                self.assertTrue(path.startswith("/"), msg=f"{name} -> {path}")
