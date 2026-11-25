from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("accounts", "0003_merge_0002_favourite_0002_studentprofile")]

    operations = [
        migrations.AlterModelOptions(
            name="account",
            options={
                "permissions": [("change_account_activity", "Can suspend and reactivate accounts")]
            },
        ),
    ]
