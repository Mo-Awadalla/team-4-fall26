import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0004_account_activity_permission"),
        ("board", "0002_report_reviewer"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="post",
            options={"ordering": ["-is_pinned", "-id"]},
        ),
        migrations.AlterModelOptions(
            name="report",
            options={
                "ordering": ["-id"],
                "permissions": [("view_chat_report", "Can view reported chat-message evidence")],
            },
        ),
        migrations.RemoveConstraint(
            model_name="report",
            name="board_report_stamp",
        ),
        migrations.RemoveConstraint(
            model_name="report",
            name="board_report_target_kind",
        ),
        migrations.AddField(
            model_name="comment",
            name="hidden_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="post",
            name="hidden_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="post",
            name="is_pinned",
            field=models.BooleanField(db_default=False, default=False),
        ),
        migrations.AddField(
            model_name="report",
            name="reporter_user",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="report",
            name="target_author_user",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AlterField(
            model_name="report",
            name="reporter_kind",
            field=models.CharField(
                choices=[
                    ("guest", "Guest"),
                    ("student", "Student"),
                    ("business", "Business"),
                    ("user", "User"),
                ],
                max_length=16,
            ),
        ),
        migrations.AlterField(
            model_name="report",
            name="target_author_kind",
            field=models.CharField(
                choices=[
                    ("guest", "Guest"),
                    ("student", "Student"),
                    ("business", "Business"),
                    ("account", "Account"),
                    ("user", "User"),
                ],
                max_length=16,
            ),
        ),
        migrations.AlterField(
            model_name="report",
            name="target_kind",
            field=models.CharField(
                choices=[
                    ("post", "Post"),
                    ("comment", "Comment"),
                    ("review", "Review"),
                    ("channel_message", "Channel message"),
                    ("direct_message", "Direct message"),
                ],
                max_length=16,
            ),
        ),
        migrations.AddIndex(
            model_name="post",
            index=models.Index(fields=["-is_pinned", "-id"], name="board_post_pin_page"),
        ),
        migrations.AddConstraint(
            model_name="report",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        models.Q(
                            models.Q(
                                ("reporter_account__isnull", True),
                                ("reporter_kind", "guest"),
                                models.Q(("reporter_guest_id", ""), _negated=True),
                            ),
                            models.Q(
                                ("reporter_guest_id", ""),
                                ("reporter_kind__in", ["student", "business"]),
                            ),
                            _connector="OR",
                        ),
                        models.Q(
                            ("reporter_kind", "guest"),
                            ("reporter_user__isnull", False),
                            _negated=True,
                        ),
                    ),
                    models.Q(
                        ("reporter_account__isnull", True),
                        ("reporter_guest_id", ""),
                        ("reporter_kind", "user"),
                    ),
                    _connector="OR",
                ),
                name="board_report_stamp",
            ),
        ),
        migrations.AddConstraint(
            model_name="report",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "target_kind__in",
                        ["post", "comment", "review", "channel_message", "direct_message"],
                    )
                ),
                name="board_report_target_kind",
            ),
        ),
        migrations.AddConstraint(
            model_name="report",
            constraint=models.UniqueConstraint(
                condition=models.Q(("reporter_user__isnull", False)),
                fields=("target_kind", "target_id", "reporter_user"),
                name="board_report_user_unique",
            ),
        ),
    ]
