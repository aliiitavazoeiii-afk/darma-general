from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [("core", "0027_tailor_delivery_history_v158")]
    operations = [
        migrations.AddField(model_name="saleline", name="report_edit_data",
                            field=models.JSONField(default=dict, blank=True)),
    ]
