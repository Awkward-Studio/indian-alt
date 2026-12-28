from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("industry_knowledge", "0008_retain_industry_merge_aliases")]
    operations = [
        migrations.AddField(
            model_name="industry", name="market_figures",
            field=models.JSONField(default=list, blank=True),
        ),
    ]
