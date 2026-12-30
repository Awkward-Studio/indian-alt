from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("contacts", "0011_review_seen_through")]
    operations = [
        migrations.AddField(
            model_name="directoryproposal",
            name="agent_meta",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
