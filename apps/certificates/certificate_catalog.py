"""
Category-driven certificate request configuration (guided creation UX).

Maps certificate type + category to visible fields, labels, validation rules, and DOCX template keys.

``template_slug`` is the primary key into ``certificate_docx.TEMPLATE_FILES``.
When ``template_slug_if_org_or_group_recipient`` is set, that slug is used if any
recipient has recipient_type Organization or Group. Resolution is implemented in
``resolve_docx_template_slug`` (used by ``certificate_docx.select_template_slug``).
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import CertificateRequest


@dataclass(frozen=True)
class CategoryEntry:
    """Configuration for one certificate category."""

    category: str  # CertificateRequest.Category value
    certificate_type: str  # CertificateRequest.CertificateType value
    display_label: str
    short_description: str
    template_slug: str
    required_request_fields: tuple[str, ...]
    optional_request_fields: tuple[str, ...]
    request_field_labels: dict[str, str]
    recipient_fields_visible: tuple[str, ...]
    required_recipient_fields: tuple[str, ...]
    recipient_field_labels: dict[str, str]
    helper_text: str
    template_slug_if_org_or_group_recipient: str | None = None

    def all_request_fields(self) -> tuple[str, ...]:
        return self.required_request_fields + self.optional_request_fields


def _e(**kwargs) -> CategoryEntry:
    return CategoryEntry(**kwargs)


Ct = CertificateRequest.CertificateType
Cg = CertificateRequest.Category

# Must match models.CertificateRequest.CertificateType values
CERTIFICATE_TYPE_SLUGS: dict[str, str] = {
    "appreciation": Ct.APPRECIATION,
    "participation": Ct.PARTICIPATION,
}

CERTIFICATE_TYPE_SLUG_REVERSE: dict[str, str] = {v: k for k, v in CERTIFICATE_TYPE_SLUGS.items()}


def category_slug_from_value(category_value: str) -> str:
    return str(category_value).lower()


def category_value_from_slug(slug: str) -> str | None:
    normalized = slug.strip().replace("-", "_").upper()
    for choice in CertificateRequest.Category:
        if choice.value == normalized:
            return choice.value
    return None


def cert_type_value_from_slug(slug: str) -> str | None:
    return CERTIFICATE_TYPE_SLUGS.get((slug or "").strip().lower())


CATEGORY_CATALOG: dict[str, CategoryEntry] = {
    Cg.BEST_PROJECT.value: _e(
        category=Cg.BEST_PROJECT.value,
        certificate_type=Ct.APPRECIATION.value,
        display_label="Best Project",
        short_description="Recognition for outstanding project work.",
        template_slug="best_project",
        required_request_fields=(
            "event_name",
            "certificate_date",
            "academic_year",
            "semester",
            "academic_level",
            "specialization",
            "project_title",
        ),
        optional_request_fields=("supporting_evidence",),
        request_field_labels={},
        recipient_fields_visible=(
            "title_prefix",
            "recipient_type",
            "full_name",
            "display_order",
        ),
        required_recipient_fields=("full_name", "recipient_type"),
        recipient_field_labels={},
        helper_text="Complete project and academic context; add the primary student recipient.",
    ),
    Cg.GUEST_SPEAKER.value: _e(
        category=Cg.GUEST_SPEAKER.value,
        certificate_type=Ct.APPRECIATION.value,
        display_label="Guest Speaker",
        short_description="Thanks someone who delivered a guest lecture or talk.",
        template_slug="guest_speaker",
        required_request_fields=(
            "event_name",
            "event_date",
            "certificate_date",
            "lecture_or_topic_title",
        ),
        optional_request_fields=("activity_type", "external_organization"),
        request_field_labels={
            "activity_type": "Audience / target group",
        },
        recipient_fields_visible=(
            "title_prefix",
            "full_name",
            "designation",
            "organization",
            "pronoun_style",
        ),
        required_recipient_fields=("full_name",),
        recipient_field_labels={},
        helper_text="Capture the talk title and event details; recipient can include title and affiliation.",
    ),
    Cg.SEMINAR_SPEAKER.value: _e(
        category=Cg.SEMINAR_SPEAKER.value,
        certificate_type=Ct.APPRECIATION.value,
        display_label="Seminar Speaker",
        short_description="Thanks someone who spoke at a seminar.",
        template_slug="guest_speaker",
        required_request_fields=(
            "event_name",
            "event_date",
            "certificate_date",
            "lecture_or_topic_title",
        ),
        optional_request_fields=("activity_type", "external_organization"),
        request_field_labels={
            "activity_type": "Audience / target group",
        },
        recipient_fields_visible=(
            "title_prefix",
            "full_name",
            "designation",
            "organization",
            "pronoun_style",
        ),
        required_recipient_fields=("full_name",),
        recipient_field_labels={},
        helper_text="Same fields as Guest Speaker; use for seminar contexts.",
    ),
    Cg.WORKSHOP_FACILITATOR.value: _e(
        category=Cg.WORKSHOP_FACILITATOR.value,
        certificate_type=Ct.APPRECIATION.value,
        display_label="Workshop Facilitator",
        short_description="Recognises facilitation of a workshop or hands-on session.",
        template_slug="flexible_appreciation",
        required_request_fields=("event_name", "event_date", "certificate_date"),
        optional_request_fields=("external_organization", "activity_type"),
        request_field_labels={
            "activity_type": "Workshop / contribution detail",
        },
        recipient_fields_visible=(
            "title_prefix",
            "full_name",
            "designation",
            "organization",
            "pronoun_style",
        ),
        required_recipient_fields=("full_name",),
        recipient_field_labels={},
        helper_text="Describe the workshop and any partner organisation if relevant.",
        template_slug_if_org_or_group_recipient="organization_visit",
    ),
    Cg.SPONSORSHIP.value: _e(
        category=Cg.SPONSORSHIP.value,
        certificate_type=Ct.APPRECIATION.value,
        display_label="Sponsorship / Event Support",
        short_description="Thanks sponsors or supporters of an event.",
        template_slug="flexible_appreciation",
        required_request_fields=("event_name", "event_date", "certificate_date"),
        optional_request_fields=("external_organization", "activity_type"),
        request_field_labels={
            "activity_type": "Support / sponsorship detail",
        },
        recipient_fields_visible=(
            "title_prefix",
            "full_name",
            "designation",
            "organization",
            "pronoun_style",
        ),
        required_recipient_fields=("full_name",),
        recipient_field_labels={},
        helper_text="Clarify what was sponsored or supported.",
        template_slug_if_org_or_group_recipient="organization_visit",
    ),
    Cg.PROGRAM_COORDINATION.value: _e(
        category=Cg.PROGRAM_COORDINATION.value,
        certificate_type=Ct.APPRECIATION.value,
        display_label="Program Coordination / Service",
        short_description="Recognises sustained coordination or service contribution.",
        template_slug="flexible_appreciation",
        required_request_fields=("certificate_date",),
        optional_request_fields=("event_name", "academic_year", "semester", "activity_type"),
        request_field_labels={
            "activity_type": "Service / coordination period or role",
        },
        recipient_fields_visible=(
            "title_prefix",
            "full_name",
            "designation",
            "organization",
            "pronoun_style",
        ),
        required_recipient_fields=("full_name",),
        recipient_field_labels={},
        helper_text="Event name is optional; describe the service or coordination in the detail field if useful.",
        template_slug_if_org_or_group_recipient="organization_visit",
    ),
    Cg.INDUSTRY_VISIT.value: _e(
        category=Cg.INDUSTRY_VISIT.value,
        certificate_type=Ct.APPRECIATION.value,
        display_label="Industry Visit / Company Support",
        short_description="Thanks an organisation for a visit or structured industry engagement.",
        template_slug="flexible_appreciation",
        required_request_fields=(
            "event_name",
            "event_date",
            "certificate_date",
            "external_organization",
        ),
        optional_request_fields=("activity_type",),
        request_field_labels={
            "activity_type": "Visit / contribution detail",
        },
        recipient_fields_visible=(
            "recipient_type",
            "full_name",
            "organization",
            "designation",
        ),
        required_recipient_fields=("recipient_type", "full_name"),
        recipient_field_labels={
            "full_name": "Organization / group name",
        },
        helper_text="Use organisation as the main named recipient where appropriate.",
        template_slug_if_org_or_group_recipient="organization_visit",
    ),
    Cg.EVENT_PARTICIPATION.value: _e(
        category=Cg.EVENT_PARTICIPATION.value,
        certificate_type=Ct.PARTICIPATION.value,
        display_label="Event Participation",
        short_description="Participation certificate for an event.",
        template_slug="event_participation",
        required_request_fields=("event_name", "event_date", "certificate_date"),
        optional_request_fields=("activity_type", "supporting_evidence"),
        request_field_labels={
            "activity_type": "Role / contribution detail",
        },
        recipient_fields_visible=(
            "title_prefix",
            "full_name",
            "role_in_activity",
            "display_order",
        ),
        required_recipient_fields=("full_name",),
        recipient_field_labels={},
        helper_text="Add each participant as a recipient row if issuing multiple certificates.",
    ),
    Cg.EVENT_ORGANIZATION.value: _e(
        category=Cg.EVENT_ORGANIZATION.value,
        certificate_type=Ct.PARTICIPATION.value,
        display_label="Event Organization",
        short_description="Recognises organising or hosting an event.",
        template_slug="flexible_appreciation",
        required_request_fields=("event_name", "event_date", "certificate_date"),
        optional_request_fields=("activity_type", "supporting_evidence"),
        request_field_labels={
            "activity_type": "Role / contribution detail",
        },
        recipient_fields_visible=(
            "recipient_type",
            "title_prefix",
            "full_name",
            "role_in_activity",
            "display_order",
        ),
        required_recipient_fields=("full_name",),
        recipient_field_labels={},
        helper_text="Use recipient type to distinguish individual organisers vs groups.",
        template_slug_if_org_or_group_recipient="organization_visit",
    ),
    Cg.PROJECT_EXHIBITION.value: _e(
        category=Cg.PROJECT_EXHIBITION.value,
        certificate_type=Ct.PARTICIPATION.value,
        display_label="Project Exhibition",
        short_description="Participation in a project exhibition or showcase.",
        template_slug="event_participation",
        required_request_fields=("event_name", "event_date", "certificate_date"),
        optional_request_fields=("activity_type", "supporting_evidence"),
        request_field_labels={
            "activity_type": "Role / contribution detail",
        },
        recipient_fields_visible=(
            "title_prefix",
            "full_name",
            "role_in_activity",
            "display_order",
        ),
        required_recipient_fields=("full_name",),
        recipient_field_labels={},
        helper_text="Describe the exhibition context and each participant's role if needed.",
    ),
}


APPRECIATION_CATEGORIES_ORDERED: tuple[str, ...] = (
    Cg.GUEST_SPEAKER.value,
    Cg.WORKSHOP_FACILITATOR.value,
    Cg.SEMINAR_SPEAKER.value,
    Cg.INDUSTRY_VISIT.value,
    Cg.SPONSORSHIP.value,
    Cg.PROGRAM_COORDINATION.value,
    Cg.BEST_PROJECT.value,
)

PARTICIPATION_CATEGORIES_ORDERED: tuple[str, ...] = (
    Cg.EVENT_PARTICIPATION.value,
    Cg.EVENT_ORGANIZATION.value,
    Cg.PROJECT_EXHIBITION.value,
)


def get_category_entry(category_value: str) -> CategoryEntry:
    key = getattr(category_value, "value", category_value)
    key = str(key)
    if key not in CATEGORY_CATALOG:
        raise KeyError(f"Unknown category: {category_value}")
    return CATEGORY_CATALOG[key]


def categories_for_certificate_type(certificate_type: str) -> list[CategoryEntry]:
    ct = getattr(certificate_type, "value", certificate_type)
    ct = str(ct)
    if ct == Ct.APPRECIATION.value:
        return [CATEGORY_CATALOG[k] for k in APPRECIATION_CATEGORIES_ORDERED]
    if ct == Ct.PARTICIPATION.value:
        return [CATEGORY_CATALOG[k] for k in PARTICIPATION_CATEGORIES_ORDERED]
    return []


def category_matches_certificate_type(category_value: str, certificate_type: str) -> bool:
    try:
        entry = get_category_entry(category_value)
        ct = getattr(certificate_type, "value", certificate_type)
        return entry.certificate_type == str(ct)
    except KeyError:
        return False


def creation_page_heading(entry: CategoryEntry) -> str:
    return f"New {entry.display_label} certificate"


def request_field_is_filled(req: CertificateRequest, field_name: str) -> bool:
    val = getattr(req, field_name, None)
    if val is None:
        return False
    if hasattr(val, "strip"):
        return bool(str(val).strip())
    return True


def validate_request_fields_for_submit(req: CertificateRequest) -> list[str]:
    """Return human-readable errors for missing required request fields (catalog-driven)."""
    errors: list[str] = []
    if not req.category:
        return errors
    try:
        entry = get_category_entry(req.category)
    except KeyError:
        errors.append("This category is not recognised.")
        return errors
    req_ct = getattr(req.certificate_type, "value", req.certificate_type)
    if req.certificate_type and str(req_ct) != entry.certificate_type:
        errors.append("Certificate type does not match this category.")
        return errors
    labels = {
        **{f: f.replace("_", " ").title() for f in entry.required_request_fields},
        **entry.request_field_labels,
    }
    for fname in entry.required_request_fields:
        if not request_field_is_filled(req, fname):
            label = labels.get(fname, fname.replace("_", " ").title())
            errors.append(f"{label} is required.")
    return errors


def validate_recipients_for_submit(req: CertificateRequest) -> list[str]:
    errors: list[str] = []
    if not req.category:
        return errors
    try:
        entry = get_category_entry(req.category)
    except KeyError:
        return errors
    qs = req.recipients.all()
    if not qs.exists():
        errors.append("Add at least one recipient before submitting.")
        return errors
    for r in qs:
        for fname in entry.required_recipient_fields:
            val = getattr(r, fname, None)
            if fname == "recipient_type":
                if not (val or "").strip():
                    errors.append("Each recipient must have a recipient type selected.")
                    return errors
            elif fname == "full_name":
                if not (val or "").strip():
                    label = entry.recipient_field_labels.get("full_name", "Full name")
                    errors.append(f"Each recipient must have {label.lower()}.")
                    return errors
    return errors


def validate_type_category_pair(certificate_type: str, category_value: str) -> bool:
    if not certificate_type or not category_value:
        return False
    try:
        entry = get_category_entry(category_value)
        ct = getattr(certificate_type, "value", certificate_type)
        return entry.certificate_type == str(ct)
    except KeyError:
        return False


def _has_org_or_group_recipient(req: CertificateRequest) -> bool:
    from .models import CertificateRecipient

    if not getattr(req, "pk", None):
        return False
    return req.recipients.filter(
        recipient_type__in=[
            CertificateRecipient.RecipientType.ORGANIZATION,
            CertificateRecipient.RecipientType.GROUP,
        ]
    ).exists()


def _legacy_fallback_docx_slug(req: CertificateRequest) -> str:
    """When category is missing or unknown — match historic behaviour."""
    if _has_org_or_group_recipient(req):
        return "organization_visit"
    return "flexible_appreciation"


def resolve_docx_template_slug(req: CertificateRequest) -> str:
    """
    Resolve the DOCX template key for ``certificate_docx.TEMPLATE_FILES``.

    Primary mapping is ``CategoryEntry.template_slug``. When
    ``template_slug_if_org_or_group_recipient`` is set and at least one recipient
    is Organization or Group, that slug overrides the base slug.
    """
    if not req.category:
        return _legacy_fallback_docx_slug(req)

    try:
        entry = get_category_entry(req.category)
    except KeyError:
        return _legacy_fallback_docx_slug(req)

    if (
        entry.template_slug_if_org_or_group_recipient
        and _has_org_or_group_recipient(req)
    ):
        return entry.template_slug_if_org_or_group_recipient
    return entry.template_slug
