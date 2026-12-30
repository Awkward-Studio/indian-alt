from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("contacts", "0009_unchanged_observations")]
    operations = [
        migrations.AddField(
            model_name="directoryproposal", name="resolution",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
