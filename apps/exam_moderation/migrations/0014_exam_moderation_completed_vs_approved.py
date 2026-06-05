# Generated manually for workflow semantics: MODERATION_COMPLETED = with PC;
# MODERATION_APPROVED = fully approved. Remaps legacy MODERATOR_ACCEPTED / MODERATION_COMPLETED.

from django.db import migrations, models
from django.db.models import F


def forwards_remap_statuses(apps, schema_editor):
    ExamModerationRequest = apps.get_model("exam_moderation", "ExamModerationRequest")
    WorkflowInstance = apps.get_model("workflows", "WorkflowInstance")
    Task = apps.get_model("workflows", "Task")

    # Legacy MODERATION_COMPLETED meant PC had signed Step 5 (fully approved).
    ExamModerationRequest.objects.filter(status="MODERATION_COMPLETED").update(
        status="MODERATION_APPROVED"
    )
    # Legacy MODERATOR_ACCEPTED meant moderator sent work to PC.
    ExamModerationRequest.objects.filter(status="MODERATOR_ACCEPTED").update(
        status="MODERATION_COMPLETED"
    )

    # Moderator-side completion must not carry a final-approval timestamp.
    ExamModerationRequest.objects.filter(
        status="MODERATION_COMPLETED",
        moderation_form_pc_signature__isnull=True,
    ).update(approved_at=None)

    ExamModerationRequest.objects.filter(
        status="MODERATION_APPROVED",
        approved_at__isnull=True,
        moderation_form_pc_signed_at__isnull=False,
    ).update(approved_at=F("moderation_form_pc_signed_at"))

    # Re-open workflow / PC task when the package is with the PC but workflow was wrongly closed.
    for req in ExamModerationRequest.objects.filter(
        status="MODERATION_COMPLETED",
        moderation_form_pc_signature__isnull=True,
    ).select_related("workflow"):
        wf = req.workflow
        if not wf:
            continue
        if wf.status == "COMPLETED":
            wf.status = "IN_PROGRESS"
            wf.save(update_fields=["status"])
        Task.objects.filter(
            workflow_id=wf.id,
            task_type="EXAM_MODERATION_PC_REVIEW",
            status="DONE",
        ).update(status="TODO", completed_at=None)


class Migration(migrations.Migration):

    dependencies = [
        ("exam_moderation", "0013_pc_tos_approved_signature"),
        ("workflows", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(forwards_remap_statuses, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="exammoderationrequest",
            name="status",
            field=models.CharField(
                choices=[
                    ("DRAFT", "Draft"),
                    (
                        "SUBMITTED_TO_PROGRAM_COORDINATOR",
                        "Submitted to Program Coordinator",
                    ),
                    ("MODERATOR_ASSIGNED", "Moderator Assigned"),
                    ("AWAITING_MAPPING_MATRIX", "Awaiting Mapping Matrix"),
                    ("RETURNED_FOR_REVISION", "Returned for Revision"),
                    (
                        "MODERATION_COMPLETED",
                        "Moderation completed — with Program Coordinator",
                    ),
                    ("MODERATION_APPROVED", "Moderation approved"),
                    ("CANCELLED", "Cancelled"),
                ],
                default="DRAFT",
                max_length=32,
            ),
        ),
    ]
