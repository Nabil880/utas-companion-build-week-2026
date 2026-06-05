"""Report certificate DOCX template files under MEDIA_ROOT (Phase 3C)."""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.certificates.certificate_template_readiness import iter_template_inventory


class Command(BaseCommand):
    help = (
        "Check certificate Word templates in MEDIA_ROOT/certificates/templates/ "
        "(existence, .docx extension, python-docx readability)."
    )

    def handle(self, *args, **options):
        verbosity = options["verbosity"]
        any_problem = False
        for row in iter_template_inventory():
            status_parts = []
            if not row.exists:
                status_parts.append("missing")
                any_problem = True
            elif not row.extension_ok:
                status_parts.append("bad_extension")
                any_problem = True
            elif not row.readable:
                status_parts.append("unreadable")
                any_problem = True
            else:
                status_parts.append("ok")

            status = "/".join(status_parts)
            line = (
                f"{row.key}\t{row.filename}\t"
                f"found={'yes' if row.exists else 'no'}\t"
                f"readable={'yes' if row.readable else 'no'}\t"
                f"status={status}"
            )
            if row.readable and row.placeholder_hint:
                line += f"\tplaceholder_hint={row.placeholder_hint}"
            self.stdout.write(line)
            if verbosity >= 2:
                self.stdout.write(f"  path={row.path}")

        if any_problem:
            self.stderr.write(self.style.ERROR("One or more certificate templates need attention."))
            raise SystemExit(1)
        if verbosity >= 1:
            self.stdout.write(self.style.SUCCESS("All certificate templates are present and readable."))
