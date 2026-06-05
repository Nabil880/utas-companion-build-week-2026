from __future__ import annotations

from celery import shared_task
from django.utils import timezone

from apps.platform_ai.errors import PlatformAIError

from .ai_cancel import is_profile_ai_cancelled
from .ai_jobs import (
    mark_advising_ai_job_failed_cancelled,
    mark_advising_ai_job_failed_exception,
    mark_advising_ai_job_failed_platform,
    promote_advising_ai_job_running,
    resolve_advising_ai_job,
)
from .ai_services import AdvisingAIRateLimited
from .models import AdvisingAIJob, AdvisingStudentProfile
from .services import analyze_student_profile


@shared_task(
    bind=True,
    autoretry_for=(AdvisingAIRateLimited,),
    retry_backoff=True,
    retry_jitter=True,
    retry_kwargs={"max_retries": 6},
)
def analyze_advising_profile_task(self, profile_id: int, job_id: int | None = None) -> None:
    task_uuid = self.request.id or ""
    job = resolve_advising_ai_job(profile_id=profile_id, job_id=job_id)
    if job is None:
        return
    try:
        try:
            profile = AdvisingStudentProfile.objects.select_related("latest_transcript_artifact").get(pk=profile_id)
        except AdvisingStudentProfile.DoesNotExist:
            return

        if is_profile_ai_cancelled(profile_id):
            mark_advising_ai_job_failed_cancelled(job)
            return

        job = promote_advising_ai_job_running(job.pk, celery_task_id=task_uuid) or job

        if profile.analysis_status != "RUNNING":
            profile.analysis_status = "RUNNING"
            profile.save(update_fields=["analysis_status", "updated_at"])

        analyze_student_profile(profile, job=job)
    except PlatformAIError as exc:
        job = AdvisingAIJob.objects.filter(pk=job.pk).first() if job else None
        if job is not None:
            mark_advising_ai_job_failed_platform(job, exc)
        profile = AdvisingStudentProfile.objects.filter(pk=profile_id).first()
        if profile:
            profile.analysis_status = "ERROR"
            profile.analysis_json = {
                **(profile.analysis_json or {}),
                "summary": exc.user_message or "AI advising analysis could not be completed.",
                "insight_summary": exc.user_message or "AI advising analysis could not be completed.",
            }
            profile.analysis_ran_at = profile.analysis_ran_at or timezone.now()
            profile.save(update_fields=["analysis_status", "analysis_json", "analysis_ran_at", "updated_at"])
    except AdvisingAIRateLimited:
        raise
    except Exception as exc:
        job = AdvisingAIJob.objects.filter(pk=job.pk).first() if job else None
        if job is not None:
            mark_advising_ai_job_failed_exception(job, exc)
        profile = AdvisingStudentProfile.objects.filter(pk=profile_id).first()
        if profile and profile.analysis_status not in {"READY", "NOT_CONFIGURED"}:
            profile.analysis_status = "ERROR"
            profile.analysis_json = {
                **(profile.analysis_json or {}),
                "summary": "AI advising analysis could not be completed.",
                "insight_summary": "AI advising analysis could not be completed.",
            }
            profile.analysis_ran_at = profile.analysis_ran_at or timezone.now()
            profile.save(update_fields=["analysis_status", "analysis_json", "analysis_ran_at", "updated_at"])
    finally:
        AdvisingStudentProfile.objects.filter(pk=profile_id, analysis_celery_task_id=task_uuid).update(
            analysis_celery_task_id=""
        )
