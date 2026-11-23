from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("console", "0003_chatmessage_assistant_reply_and_more"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.DeleteModel(name="chatmessage"),
            ],
            database_operations=[],
        ),
    ]
