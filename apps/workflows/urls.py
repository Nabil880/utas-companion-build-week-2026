from django.urls import path
from . import views

urlpatterns = [
    path("create-demo/", views.create_demo_workflow, name="create_demo_workflow"),
    path("<int:workflow_id>/", views.workflow_detail, name="workflow_detail"),
    path("tasks/<int:task_id>/", views.task_detail, name="task_detail"),
]
