from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0004_account_activity_permission"),
        ("spots", "0015_reviewreply"),
    ]

    operations = [
        migrations.AddField(
            model_name="review",
            name="hidden_at",
            field=models.DateTimeField(blank=True, default=None, null=True),
        ),
        migrations.AddField(
            model_name="studyspot",
            name="listing_status",
            field=models.CharField(
                choices=[("pending", "Pending approval"), ("approved", "Approved")],
                db_default="approved",
                default="approved",
                max_length=8,
            ),
        ),
        migrations.AlterField(
            model_name="studyspot",
            name="listing_status",
            field=models.CharField(
                choices=[("pending", "Pending approval"), ("approved", "Approved")],
                db_default="pending",
                default="pending",
                max_length=8,
            ),
        ),
        migrations.AddConstraint(
            model_name="studyspot",
            constraint=models.CheckConstraint(
                condition=models.Q(("listing_status__in", ["pending", "approved"])),
                name="spots_listing_status_known",
            ),
        ),
    ]
