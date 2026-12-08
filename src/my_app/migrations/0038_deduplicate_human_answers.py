from django.db import migrations
from django.db.models import Exists, OuterRef, Q


def keep_latest_human_answers(apps, schema_editor):
    for model_name in (
        "L1HumanAnswer",
        "L2HumanAnswer",
        "ParameterHumanAnswer",
    ):
        model = apps.get_model("my_app", model_name)
        answers = model.objects.using(schema_editor.connection.alias)
        newer_answers = answers.filter(
            citation_id=OuterRef("citation_id"),
            question_id=OuterRef("question_id"),
        ).filter(
            Q(updated_at__gt=OuterRef("updated_at"))
            | Q(updated_at=OuterRef("updated_at"), pk__gt=OuterRef("pk"))
        )
        answers.filter(Exists(newer_answers)).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("my_app", "0037_phase2citationworkflowrequest_overwrite_existing_l2"),
    ]

    operations = [
        migrations.RunPython(
            keep_latest_human_answers, migrations.RunPython.noop
        ),
    ]
