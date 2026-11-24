import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ("console", "0004_chatmessage_moved"),
        ("notices", "0006_remove_draft_status"),
        ("roster", "0005_teacher_monitor_roles"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.CreateModel(
                    name="ChatMessage",
                    fields=[
                        (
                            "id",
                            models.BigAutoField(
                                auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                            ),
                        ),
                        ("text", models.TextField()),
                        ("created_at", models.DateTimeField(auto_now_add=True)),
                        ("is_request", models.BooleanField(default=False)),
                        ("assistant_reply", models.TextField(blank=True)),
                        ("processing_until", models.DateTimeField(blank=True, null=True)),
                        ("draft", models.JSONField(default=dict)),
                        ("request_id", models.UUIDField()),
                        (
                            "author",
                            models.ForeignKey(
                                on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL
                            ),
                        ),
                        (
                            "classroom",
                            models.ForeignKey(
                                on_delete=django.db.models.deletion.CASCADE, to="roster.classroom"
                            ),
                        ),
                        (
                            "notice",
                            models.OneToOneField(
                                blank=True,
                                null=True,
                                on_delete=django.db.models.deletion.PROTECT,
                                to="notices.notice",
                            ),
                        ),
                    ],
                    options={
                        "db_table": "console_chatmessage",
                        "indexes": [
                            models.Index(fields=["classroom", "id"], name="console_cha_classro_c873ee_idx")
                        ],
                        "constraints": [
                            models.UniqueConstraint(
                                fields=("author", "request_id"), name="unique_chat_submission"
                            )
                        ],
                    },
                ),
            ],
            database_operations=[],
        ),
    ]
