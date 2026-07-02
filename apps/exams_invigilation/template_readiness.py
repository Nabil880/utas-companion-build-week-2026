"""Readiness checks for invigilation DOCX templates (Phase 1 — no generation)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from django.conf import settings

ACTUAL_TEMPLATE_FILES = {
    "swap_docx": "Invigilation_Duty_SWAP_FORM_Template.docx",
    "replacement_docx": "Invigilation_Duty_REPLACEMENT_FORM_Template.docx",
    "placeholder_contract": "UTAS_Invigilation_Duty_Form_Placeholder_Contract.json",
}

EXPECTED_SHARED_PLACEHOLDERS = (
    "date_filed",
    "requester_name",
    "requester_duty_date",
    "requester_duty_time",
    "requester_room_index_no",
    "requester_course_code",
    "requester_course_title",
)

EXPECTED_SWAP_PLACEHOLDERS = (
    "swap_invigilator_name",
    "swap_duty_date",
    "swap_duty_time",
    "swap_room_index_no",
    "swap_course_code",
    "swap_course_title",
    "swap_reason",
)

EXPECTED_REPLACEMENT_PLACEHOLDERS = (
    "replacement_invigilator_name",
    "replacement_reason",
)

EXPECTED_SIGNATURE_PLACEHOLDERS = (
    "requester_signature",
    "swap_invigilator_signature",
    "replacement_invigilator_signature",
    "head_of_section_signature",
    "final_exam_coordinator_signature",
)


@dataclass
class TemplateReadinessReport:
    templates_dir: str
    files_found: dict[str, bool] = field(default_factory=dict)
    missing_placeholders: list[str] = field(default_factory=list)
    ok: bool = False
    messages: list[str] = field(default_factory=list)


def get_templates_dir() -> Path:
    return Path(settings.MEDIA_ROOT) / "invigilation_templates"


def inspect_template_readiness() -> TemplateReadinessReport:
    import json

    templates_dir = get_templates_dir()
    report = TemplateReadinessReport(templates_dir=str(templates_dir))
    for key, filename in ACTUAL_TEMPLATE_FILES.items():
        path = templates_dir / filename
        report.files_found[filename] = path.is_file()
        if not path.is_file():
            report.messages.append(f"Missing template file: {filename}")

    contract_path = templates_dir / ACTUAL_TEMPLATE_FILES["placeholder_contract"]
    if contract_path.is_file():
        try:
            payload = json.loads(contract_path.read_text(encoding="utf-8"))
            templates = payload.get("templates", {})
            for template_key, placeholders in (
                ("invigilation_duty_swap_form", EXPECTED_SWAP_PLACEHOLDERS),
                ("invigilation_duty_replacement_form", EXPECTED_REPLACEMENT_PLACEHOLDERS),
            ):
                block = templates.get(template_key, {})
                for placeholder in EXPECTED_SHARED_PLACEHOLDERS:
                    if placeholder not in block.get("placeholders", {}):
                        report.missing_placeholders.append(f"{template_key}.{placeholder}")
                for placeholder in placeholders:
                    if placeholder not in block.get("placeholders", {}):
                        report.missing_placeholders.append(f"{template_key}.{placeholder}")
                for placeholder in EXPECTED_SIGNATURE_PLACEHOLDERS:
                    if placeholder not in block.get("signature_placeholders", {}):
                        report.missing_placeholders.append(f"{template_key}.{placeholder}")
        except Exception as exc:
            report.messages.append(f"Could not read placeholder contract: {exc}")
    else:
        report.messages.append("Placeholder contract JSON is missing.")

    report.ok = all(report.files_found.values()) and not report.missing_placeholders
    return report
