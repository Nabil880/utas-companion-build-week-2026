from django.contrib import admin
from .models import WorkflowInstance, Task, AuditLog

@admin.register(WorkflowInstance)
class WorkflowInstanceAdmin(admin.ModelAdmin):
    list_display = ("id", "workflow_type", "status", "created_by", "created_at")
    list_filter = ("workflow_type", "status")
    search_fields = ("id",)

@admin.register(Task)
class TaskAdmin(admin.ModelAdmin):
    list_display = ("id", "title", "task_type", "status", "assigned_to", "workflow")
    list_filter = ("status", "task_type")
    search_fields = ("title",)

@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("id", "action", "entity_type", "entity_id", "actor", "created_at")
    list_filter = ("action", "entity_type")
    search_fields = ("entity_id",)
