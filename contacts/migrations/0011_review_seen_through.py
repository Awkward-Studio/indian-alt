from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("contacts", "0010_directory_resolution")]
    operations = [
        migrations.AddField(
            model_name="directoryproposal", name="seen_through",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
