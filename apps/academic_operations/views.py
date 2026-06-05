from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from apps.accounts.role_policy import user_may_manage_academic_operations

from .forms import (
    OperationsTaskForm,
    OperationsTaskTemplateForm,
    TemplateBatchForm,
)
from .models import OperationsTask, OperationsTaskTemplate
from . import services

FORBIDDEN_MSG = "You do not have access to academic operations task management."
FORBIDDEN_VIEW_MSG = "You do not have access to this task."


def _forbidden():
    return HttpResponseForbidden(FORBIDDEN_MSG)


def _forbidden_view():
    return HttpResponseForbidden(FORBIDDEN_VIEW_MSG)


@login_required
def notification_center(request: HttpRequest) -> HttpResponse:
    """Academic operations notification list (overdue, due soon, unread, other)."""
    if not services.get_staff_profile_for_user(request.user):
        return render(
            request,
            "academic_operations/notification_center.html",
            {
                "notif_ineligible": True,
                "notif": None,
            },
        )
    nfp = services.parse_notification_filter_params(request.GET)
    notif = services.build_academic_operations_notification_sections(
        request.user, reference_date=timezone.localdate()
    )
    notif = services.filter_notification_sections(
        notif,
        focus=nfp["focus"],
        require_ack=nfp["ack"],
        unread=nfp["unread"],
        priority=nfp["priority"],
        sort=nfp["sort"],
    )
    for key in ("overdue", "due_soon", "unread", "other"):
        for item in notif.get(key) or []:
            item["card_provenance"] = services.task_card_provenance_hints(
                item["task"]
            )
    return render(
        request,
        "academic_operations/notification_center.html",
        {
            "notif_ineligible": False,
            "notif": notif,
            "notif_filter": nfp,
            "notif_filters_active": services.filter_params_non_default(
                "notif", nfp
            ),
        },
    )


@login_required
def staff_board(request: HttpRequest) -> HttpResponse:
    """Trello-like time bucket board for all staff with a profile."""
    if not services.get_staff_profile_for_user(request.user):
        return render(
            request,
            "academic_operations/staff_board.html",
            {
                "board_ineligible": True,
                "board": None,
            },
        )
    bfp = services.parse_board_filter_params(request.GET)
    data = services.bucket_visible_tasks_for_user(request.user)
    data = services.filter_board_data(
        data,
        bucket=bfp["bucket"],
        require_ack=bfp["ack"],
        unread=bfp["unread"],
        scope=bfp["scope"],
        priority=bfp["priority"],
        sort=bfp["sort"],
    )
    cols = data["columns"]
    board_columns = [
        {"title": "This week", "entries": cols[services.BUCKET_THIS_WEEK]},
        {"title": "Next week", "entries": cols[services.BUCKET_NEXT_WEEK]},
        {"title": "Later", "entries": cols[services.BUCKET_LATER]},
        {"title": "Completed / closed", "entries": cols[services.BUCKET_COMPLETED]},
    ]
    for col in board_columns:
        for item in col["entries"]:
            item["card_provenance"] = services.task_card_provenance_hints(
                item["task"]
            )
    return render(
        request,
        "academic_operations/staff_board.html",
        {
            "board_ineligible": False,
            "board": data,
            "board_columns": board_columns,
            "board_filter": bfp,
            "board_filters_active": services.filter_params_non_default("board", bfp),
        },
    )


@login_required
def staff_task_detail(request: HttpRequest, task_id: int) -> HttpResponse:
    task = get_object_or_404(
        OperationsTask.objects.select_related("source_template").prefetch_related(
            "updates__created_by"
        ),
        pk=task_id,
    )
    if not services.user_can_view_task(request.user, task):
        return _forbidden_view()
    if request.method == "POST":
        if "new_status" in request.POST:
            new_status = (request.POST.get("new_status") or "").strip()
            note = (request.POST.get("status_note") or "").strip() or None
            try:
                services.change_task_status(task, request.user, new_status, note=note)
                messages.success(request, "Task status updated.")
            except ValidationError as e:
                for m in e.messages:
                    messages.error(request, m)
            return redirect("academic_operations_task_detail", task_id=task.id)
        if "acknowledge" in request.POST:
            if task.requires_acknowledgement:
                services.record_task_acknowledgement_if_missing(request.user, task)
                messages.success(request, "Acknowledgement recorded.")
            return redirect("academic_operations_task_detail", task_id=task.id)
        if "post_update" in request.POST:
            body = (request.POST.get("update_body") or "").strip()
            if not body:
                messages.error(request, "Update text cannot be empty.")
            else:
                try:
                    services.create_task_update(task, request.user, body)
                    messages.success(request, "Update added.")
                except ValidationError as e:
                    for m in e.messages:
                        messages.error(request, m)
            return redirect("academic_operations_task_detail", task_id=task.id)
    services.record_task_read_if_missing(request.user, task)
    if task.scope_type == OperationsTask.SCOPE_DEPARTMENT:
        target = (task.target_department or "").strip() or "—"
    else:
        target = (task.target_unit or "").strip() or "—"
    status_options = services.task_status_change_options(task, request.user)
    return render(
        request,
        "academic_operations/staff_task_detail.html",
        {
            "task": task,
            "target_label": target,
            "is_read": services.get_task_read_state(request.user, task),
            "ack_state": services.get_task_ack_state(request.user, task),
            "is_overdue": task.is_overdue(),
            "provenance_rows": services.task_provenance_display_rows(task),
            "show_provenance": services.task_has_provenance_for_display(task),
            "task_updates": services.list_task_updates_for_user(request.user, task),
            "can_post_task_update": services.user_can_post_task_update(
                request.user, task
            ),
            "task_status_options": status_options,
            "can_change_task_status": bool(status_options),
        },
    )


@login_required
def manage_list(request: HttpRequest) -> HttpResponse:
    if not user_may_manage_academic_operations(request.user):
        return _forbidden()
    tasks = services.list_manageable_tasks_for_user(request.user, include_inactive=True)
    task_rows = [
        (t, services.task_status_change_options(t, request.user)) for t in tasks
    ]
    return render(
        request,
        "academic_operations/manage_list.html",
        {
            "task_rows": task_rows,
            "today": timezone.localdate(),
        },
    )


@login_required
def task_create(request: HttpRequest) -> HttpResponse:
    if not user_may_manage_academic_operations(request.user):
        return _forbidden()
    if request.method == "POST":
        form = OperationsTaskForm(request.user, data=request.POST)
        if form.is_valid():
            task = form.save(commit=False)
            task.created_by = request.user
            task.updated_by = request.user
            task.save()
            services.append_system_task_update(task, "Task created.")
            services.log_academic_operations_audit(
                request.user,
                "ACADEMIC_OPS_TASK_CREATED",
                "OperationsTask",
                task.pk,
                after=services.compact_operations_task_audit_fields(task),
            )
            messages.success(request, f"Task “{task.title}” created.")
            return redirect("academic_operations_manage")
    else:
        form = OperationsTaskForm(request.user)
    return render(
        request,
        "academic_operations/task_form.html",
        {
            "form": form,
            "heading": "New academic operations task",
            "submit_label": "Create task",
        },
    )


@login_required
def task_edit(request: HttpRequest, task_id: int) -> HttpResponse:
    if not user_may_manage_academic_operations(request.user):
        return _forbidden()
    task = get_object_or_404(OperationsTask, pk=task_id)
    if not services.user_can_manage_task(request.user, task):
        return _forbidden()
    if request.method == "POST":
        form = OperationsTaskForm(
            request.user, data=request.POST, instance=task
        )
        if form.is_valid():
            before_meta = services.compact_operations_task_audit_fields(task)
            t = form.save(commit=False)
            t.updated_by = request.user
            t.save()
            services.append_system_task_update(t, "Task details updated.")
            services.log_academic_operations_audit(
                request.user,
                "ACADEMIC_OPS_TASK_UPDATED",
                "OperationsTask",
                t.pk,
                before=before_meta,
                after=services.compact_operations_task_audit_fields(t),
            )
            messages.success(request, f"“{t.title}” updated.")
            return redirect("academic_operations_manage")
    else:
        form = OperationsTaskForm(request.user, instance=task)
    status_options = services.task_status_change_options(task, request.user)
    return render(
        request,
        "academic_operations/task_form.html",
        {
            "form": form,
            "heading": "Edit task",
            "task": task,
            "submit_label": "Save changes",
            "task_status_options": status_options,
            "can_change_task_status": bool(status_options),
        },
    )


@login_required
def task_change_status(request: HttpRequest, task_id: int) -> HttpResponse:
    if request.method != "POST":
        return redirect("academic_operations_manage")
    if not user_may_manage_academic_operations(request.user):
        return _forbidden()
    task = get_object_or_404(OperationsTask, pk=task_id)
    if not services.user_can_manage_task(request.user, task):
        return _forbidden()
    new_status = (request.POST.get("new_status") or "").strip()
    note = (request.POST.get("status_note") or "").strip() or None
    next_key = (request.POST.get("next") or "").strip()
    try:
        services.change_task_status(task, request.user, new_status, note=note)
        messages.success(request, "Task status updated.")
    except ValidationError as e:
        for m in e.messages:
            messages.error(request, m)
    if next_key == "detail":
        return redirect("academic_operations_task_detail", task_id=task.id)
    return redirect("academic_operations_manage")


@login_required
def task_deactivate(request: HttpRequest, task_id: int) -> HttpResponse:
    if not user_may_manage_academic_operations(request.user):
        return _forbidden()
    task = get_object_or_404(OperationsTask, pk=task_id)
    if not services.user_can_manage_task(request.user, task):
        return _forbidden()
    if request.method == "POST":
        before_meta = services.compact_operations_task_audit_fields(task)
        task.is_active = False
        task.updated_by = request.user
        # Full save so auto_now on updated_at applies (avoids a partially missed auto field).
        task.save()
        services.append_system_task_update(task, "Task deactivated.")
        services.log_academic_operations_audit(
            request.user,
            "ACADEMIC_OPS_TASK_DEACTIVATED",
            "OperationsTask",
            task.pk,
            before=before_meta,
            after=services.compact_operations_task_audit_fields(task),
        )
        messages.info(request, f"“{task.title}” deactivated (soft).")
        return redirect("academic_operations_manage")
    return render(
        request,
        "academic_operations/task_deactivate_confirm.html",
        {"task": task},
    )


# --- Reusable task templates (coordinators) ---------------------------------


@login_required
def template_list(request: HttpRequest) -> HttpResponse:
    if not user_may_manage_academic_operations(request.user):
        return _forbidden()
    return render(
        request,
        "academic_operations/template_list.html",
        {
            "templates": services.list_manageable_templates_for_user(
                request.user, include_inactive=True
            ),
        },
    )


@login_required
def template_create(request: HttpRequest) -> HttpResponse:
    if not user_may_manage_academic_operations(request.user):
        return _forbidden()
    if request.method == "POST":
        form = OperationsTaskTemplateForm(request.user, data=request.POST)
        if form.is_valid():
            inst = form.save(commit=False)
            inst.created_by = request.user
            inst.updated_by = request.user
            inst.save()
            services.log_academic_operations_audit(
                request.user,
                "ACADEMIC_OPS_TEMPLATE_CREATED",
                "OperationsTaskTemplate",
                inst.pk,
                after=services.compact_operations_task_template_audit_fields(inst),
            )
            messages.success(
                request, f"Template “{inst.title}” saved. Use batch generation to create tasks."
            )
            return redirect("academic_operations_template_list")
    else:
        form = OperationsTaskTemplateForm(request.user)
    return render(
        request,
        "academic_operations/template_form.html",
        {
            "form": form,
            "heading": "New task template",
            "submit_label": "Save template",
        },
    )


@login_required
def template_edit(request: HttpRequest, template_id: int) -> HttpResponse:
    if not user_may_manage_academic_operations(request.user):
        return _forbidden()
    tmpl = get_object_or_404(OperationsTaskTemplate, pk=template_id)
    if not services.user_can_manage_template(request.user, tmpl):
        return _forbidden()
    if request.method == "POST":
        form = OperationsTaskTemplateForm(
            request.user, data=request.POST, instance=tmpl
        )
        if form.is_valid():
            before_meta = services.compact_operations_task_template_audit_fields(tmpl)
            inst = form.save(commit=False)
            inst.updated_by = request.user
            inst.save()
            services.log_academic_operations_audit(
                request.user,
                "ACADEMIC_OPS_TEMPLATE_UPDATED",
                "OperationsTaskTemplate",
                inst.pk,
                before=before_meta,
                after=services.compact_operations_task_template_audit_fields(inst),
            )
            messages.success(request, f"“{inst.title}” updated.")
            return redirect("academic_operations_template_list")
    else:
        form = OperationsTaskTemplateForm(request.user, instance=tmpl)
    return render(
        request,
        "academic_operations/template_form.html",
        {
            "form": form,
            "heading": "Edit task template",
            "template": tmpl,
            "submit_label": "Save changes",
        },
    )


@login_required
def template_deactivate(
    request: HttpRequest, template_id: int
) -> HttpResponse:
    if not user_may_manage_academic_operations(request.user):
        return _forbidden()
    tmpl = get_object_or_404(OperationsTaskTemplate, pk=template_id)
    if not services.user_can_manage_template(request.user, tmpl):
        return _forbidden()
    if request.method == "POST":
        before_meta = services.compact_operations_task_template_audit_fields(tmpl)
        tmpl.is_active = False
        tmpl.updated_by = request.user
        tmpl.save()
        services.log_academic_operations_audit(
            request.user,
            "ACADEMIC_OPS_TEMPLATE_DEACTIVATED",
            "OperationsTaskTemplate",
            tmpl.pk,
            before=before_meta,
            after=services.compact_operations_task_template_audit_fields(tmpl),
        )
        messages.info(request, f"Template “{tmpl.title}” deactivated (soft).")
        return redirect("academic_operations_template_list")
    return render(
        request,
        "academic_operations/template_deactivate_confirm.html",
        {"template": tmpl},
    )


@login_required
def template_batch_generate(request: HttpRequest) -> HttpResponse:
    if not user_may_manage_academic_operations(request.user):
        return _forbidden()
    if request.method == "POST":
        form = TemplateBatchForm(request.user, data=request.POST)
        if form.is_valid():
            tids = [t.id for t in form.cleaned_data["template_ids"]]
            cd = form.cleaned_data
            try:
                res = services.generate_tasks_from_templates_safely(
                    tids,
                    request.user,
                    base_date=cd.get("base_date"),
                    mode="offset_based",
                    generation_mode=cd["generation_mode"],
                    academic_term=cd.get("academic_term"),
                    term_start_date=cd.get("term_start_date"),
                    academic_week_number=cd.get("academic_week_number"),
                )
            except ValidationError as e:
                for m in e.messages:
                    messages.error(request, m)
            else:
                n = int(res.get("created_count") or 0)
                skipped = int(res.get("skipped_count") or 0)
                messages.success(
                    request,
                    f"Created {n} task{'s' if n != 1 else ''} from template(s)."
                    + (f" Skipped {skipped} duplicate{'s' if skipped != 1 else ''}." if skipped else ""),
                )
                if skipped:
                    rows = res.get("skipped_reasons") or res.get("skipped") or []
                    titles = []
                    for r in rows:
                        t = (r or {}).get("template_title")
                        if t:
                            titles.append(str(t).strip())
                    titles = [t for t in titles if t]
                    max_show = 6
                    shown = titles[:max_show]
                    more = max(0, len(titles) - len(shown))
                    msg = "Skipped duplicates: " + ", ".join(shown)
                    if more:
                        msg += f", and {more} more"
                    msg += "."
                    messages.warning(request, msg)
                return redirect("academic_operations_manage")
    else:
        form = TemplateBatchForm(
            request.user, initial={"base_date": timezone.localdate()}
        )
    preview = services.list_manageable_templates_for_user(
        request.user, include_inactive=False
    )
    return render(
        request,
        "academic_operations/template_batch_generate.html",
        {
            "form": form,
            "active_template_count": preview.count(),
        },
    )
