from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("exam_moderation", "0015_course_moderator_assignment"),
    ]

    operations = [
        migrations.DeleteModel(name="PcExamPaperViewRequest"),
        migrations.DeleteModel(name="ModeratorExamPaperViewRequest"),
    ]

