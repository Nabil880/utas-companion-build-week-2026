from django.core.management.base import BaseCommand

from apps.exams_invigilation.template_readiness import inspect_template_readiness


class Command(BaseCommand):
    help = "Check invigilation swap/replacement template readiness (Phase 1 — no DOCX generation)."

    def handle(self, *args, **options):
        report = inspect_template_readiness()
        self.stdout.write(f"Templates directory: {report.templates_dir}")
        for filename, found in report.files_found.items():
            status = "OK" if found else "MISSING"
            self.stdout.write(f"  [{status}] {filename}")
        if report.missing_placeholders:
            self.stdout.write("Missing placeholders:")
            for item in report.missing_placeholders:
                self.stdout.write(f"  - {item}")
        for message in report.messages:
            self.stdout.write(message)
        if report.ok:
            self.stdout.write(self.style.SUCCESS("Invigilation templates are ready."))
        else:
            self.stdout.write(self.style.WARNING("Invigilation templates need attention."))
