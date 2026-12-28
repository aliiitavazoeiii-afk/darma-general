from django.db import migrations, models


def register_office(apps, schema_editor):
    StockLocation = apps.get_model("core", "StockLocation")
    # Register only a new physical location. Never move or duplicate balances.
    StockLocation.objects.using(schema_editor.connection.alias).get_or_create(
        key="office", defaults={"title": "دفتر"}
    )


class Migration(migrations.Migration):
    dependencies = [("core", "0028_daily_report_color_prices_v160")]
    operations = [
        migrations.AlterField(
            model_name="stocklocation", name="key",
            field=models.CharField(max_length=20, unique=True,
                choices=[("home", "خانه"), ("khorshid", "خورشید"), ("office", "دفتر")]),
        ),
        migrations.RunPython(register_office, migrations.RunPython.noop),
    ]
