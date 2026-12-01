from django.db import migrations, models

def copy_existing(apps, schema_editor):
    db = schema_editor.connection.alias
    History = apps.get_model("core", "TailorDeliveryHistory")
    Allocation = apps.get_model("core", "MaterialReportFabricTransfer")
    pending = []
    for row in Allocation.objects.using(db).select_related("block", "source").iterator(chunk_size=500):
        block = row.block
        raw = (block.input_data or {}).get(row.material_key) or {}
        if not isinstance(raw, dict):
            raw = {}
        pending.append(History(source="sheet", reference=f"sheet:{block.pk}:allocation:{row.pk}",
            event="legacy", kind="fabric", material_key=row.material_key, color=row.source.title,
            fabric_code=str(raw.get("fabric_code") or "")[:160], unit=row.source.unit,
            before_qty=None, after_qty=row.quantity, delta=None,
            note=block.note or "", business_date=block.date, recorded_at=None))
        if len(pending) >= 500:
            History.objects.using(db).bulk_create(pending)
            pending.clear()
    if pending:
        History.objects.using(db).bulk_create(pending)

class Migration(migrations.Migration):
    dependencies = [("core", "0026_inventory_history_v157")]
    operations = [
        migrations.CreateModel(name="TailorDeliveryHistory", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("source", models.CharField(max_length=24)),
            ("reference", models.CharField(max_length=120, db_index=True)),
            ("event", models.CharField(max_length=24)),
            ("tailor", models.CharField(max_length=80, default="خیاط / پدرام (محل مشترک)")),
            ("kind", models.CharField(max_length=20, db_index=True)),
            ("material_key", models.CharField(max_length=40, blank=True)),
            ("color", models.CharField(max_length=120)),
            ("fabric_code", models.CharField(max_length=160, blank=True)),
            ("previous_code", models.CharField(max_length=160, blank=True)),
            ("variant", models.CharField(max_length=20, blank=True)),
            ("unit", models.CharField(max_length=20, default="کیلو")),
            ("before_qty", models.DecimalField(max_digits=14, decimal_places=3, null=True)),
            ("after_qty", models.DecimalField(max_digits=14, decimal_places=3)),
            ("delta", models.DecimalField(max_digits=14, decimal_places=3, null=True)),
            ("note", models.TextField(blank=True)),
            ("previous_note", models.TextField(blank=True)),
            ("business_date", models.DateField(db_index=True)),
            ("recorded_at", models.DateTimeField(null=True, db_index=True)),
        ], options={"ordering": ["-id"]}),
        migrations.RunPython(copy_existing, migrations.RunPython.noop),
    ]
