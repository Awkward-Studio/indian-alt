from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("contacts", "0012_directory_proposal_agent_meta"),
    ]

    operations = [
        migrations.AlterField(
            model_name="directoryproposal",
            name="field",
            field=models.CharField(
                choices=[
                    ("designation", "designation"),
                    ("education", "education"),
                    ("bank", "bank"),
                    ("email", "email"),
                    ("linkedin_url", "linkedin_url"),
                    ("location", "location"),
                ],
                max_length=20,
            ),
        ),
    ]
