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
    ElasticMovement = apps.get_model("core", "ElasticMovement")
    pending = []
    for row in ElasticMovement.objects.using(db).filter(kind="transfer", applied=True).select_related("elastic").iterator(chunk_size=500):
        pending.append(History(source="legacy_elastic", reference=f"legacy-elastic:{row.pk}",
            event="legacy_delivery", kind="elastic", material_key="", color="نامشخص",
            variant=row.elastic.name, before_qty=None, after_qty=row.qty_kg, delta=row.qty_kg,
            note=row.note or "", business_date=row.date, recorded_at=row.created_at))
        if len(pending) >= 500:
            History.objects.using(db).bulk_create(pending)
            pending.clear()
    if pending:
        History.objects.using(db).bulk_create(pending)

# The old /materials/ route and legacy production-batch path still exist.
# Only audit actual handoff transitions; consumption does not count as a handoff.
SQL = """
CREATE FUNCTION darma_legacy_roll_handoff_v158() RETURNS trigger LANGUAGE plpgsql AS $v158$
DECLARE
    rec record; oldq numeric; newq numeric; evt text; prevcode text := ''; prevnote text := '';
    old_loc text; new_loc text; current_color text; t timestamptz := clock_timestamp();
BEGIN
    IF TG_OP='DELETE' THEN rec:=OLD; ELSE rec:=NEW; END IF;
    IF TG_OP<>'INSERT' THEN old_loc:=OLD.location; prevcode:=OLD.code; prevnote:=OLD.note; END IF;
    IF TG_OP<>'DELETE' THEN new_loc:=NEW.location; END IF;
    IF new_loc='pedram' AND (old_loc IS NULL OR old_loc='warehouse') THEN
        evt:='delivery'; oldq:=0; newq:=rec.weight_kg;
    ELSIF old_loc='pedram' AND (new_loc IS NULL OR new_loc='warehouse') THEN
        evt:='delete'; oldq:=OLD.weight_kg; newq:=0;
    ELSIF old_loc='pedram' AND new_loc='pedram' THEN
        IF NEW.weight_kg=OLD.weight_kg AND NEW.code=OLD.code AND NEW.note=OLD.note AND NEW.color_id=OLD.color_id THEN RETURN NEW; END IF;
        evt:='edit'; oldq:=OLD.weight_kg; newq:=NEW.weight_kg;
    ELSE
        IF TG_OP='DELETE' THEN RETURN OLD; ELSE RETURN NEW; END IF;
    END IF;
    SELECT name INTO current_color FROM core_color WHERE id=rec.color_id;
    INSERT INTO core_tailordeliveryhistory
        (source,reference,event,tailor,kind,material_key,color,fabric_code,previous_code,variant,unit,
        before_qty,after_qty,delta,note,previous_note,business_date,recorded_at)
    VALUES('legacy_roll','legacy-roll:'||rec.id,evt,'خیاط / پدرام (محل مشترک)','fabric','',
        COALESCE(current_color,'نامشخص'),rec.code,prevcode,'','کیلو',oldq,newq,newq-oldq,
        rec.note,prevnote,(t AT TIME ZONE 'Asia/Tehran')::date,t);
    IF TG_OP='DELETE' THEN RETURN OLD; ELSE RETURN NEW; END IF;
END; $v158$;
CREATE TRIGGER darma_legacy_roll_handoff_v158 AFTER INSERT OR UPDATE OR DELETE ON core_fabricroll
FOR EACH ROW EXECUTE FUNCTION darma_legacy_roll_handoff_v158();

CREATE FUNCTION darma_legacy_elastic_handoff_v158() RETURNS trigger LANGUAGE plpgsql AS $v158$
DECLARE
    rec record; oldq numeric := 0; newq numeric := 0; evt text;
    was_transfer boolean := false; is_transfer boolean := false;
    prevnote text := ''; variant_name text; t timestamptz := clock_timestamp();
BEGIN
    IF TG_OP='DELETE' THEN rec:=OLD; ELSE rec:=NEW; END IF;
    IF TG_OP<>'INSERT' THEN was_transfer:=OLD.kind='transfer' AND OLD.applied; prevnote:=OLD.note; IF was_transfer THEN oldq:=OLD.qty_kg; END IF; END IF;
    IF TG_OP<>'DELETE' THEN is_transfer:=NEW.kind='transfer' AND NEW.applied; IF is_transfer THEN newq:=NEW.qty_kg; END IF; END IF;
    IF is_transfer AND NOT was_transfer THEN evt:='delivery';
    ELSIF was_transfer AND NOT is_transfer THEN evt:='delete';
    ELSIF was_transfer AND is_transfer THEN
        IF NEW.qty_kg=OLD.qty_kg AND NEW.note=OLD.note AND NEW.date=OLD.date AND NEW.elastic_id=OLD.elastic_id THEN RETURN NEW; END IF;
        evt:='edit';
    ELSE
        IF TG_OP='DELETE' THEN RETURN OLD; ELSE RETURN NEW; END IF;
    END IF;
    SELECT name INTO variant_name FROM core_elasticbalance WHERE id=rec.elastic_id;
    INSERT INTO core_tailordeliveryhistory
        (source,reference,event,tailor,kind,material_key,color,fabric_code,previous_code,variant,unit,
        before_qty,after_qty,delta,note,previous_note,business_date,recorded_at)
    VALUES('legacy_elastic','legacy-elastic:'||rec.id,evt,'خیاط / پدرام (محل مشترک)','elastic','','نامشخص','','',
        COALESCE(variant_name,''),'کیلو',oldq,newq,newq-oldq,rec.note,prevnote,rec.date,t);
    IF TG_OP='DELETE' THEN RETURN OLD; ELSE RETURN NEW; END IF;
END; $v158$;
CREATE TRIGGER darma_legacy_elastic_handoff_v158 AFTER INSERT OR UPDATE OR DELETE ON core_elasticmovement
FOR EACH ROW EXECUTE FUNCTION darma_legacy_elastic_handoff_v158();
"""
REVERSE = """
DROP TRIGGER IF EXISTS darma_legacy_roll_handoff_v158 ON core_fabricroll;
DROP TRIGGER IF EXISTS darma_legacy_elastic_handoff_v158 ON core_elasticmovement;
DROP FUNCTION IF EXISTS darma_legacy_roll_handoff_v158();
DROP FUNCTION IF EXISTS darma_legacy_elastic_handoff_v158();
"""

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
        migrations.RunSQL(SQL, REVERSE),
    ]
