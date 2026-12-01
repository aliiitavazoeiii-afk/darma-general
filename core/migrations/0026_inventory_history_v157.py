from django.db import migrations, models

SQL = """
LOCK TABLE core_stockbalance, core_inventorymovement IN SHARE ROW EXCLUSIVE MODE;
INSERT INTO core_inventoryhistoryevent
(source,event,kind,object_id,brand,size,color,location,old_value,new_value,reference,occurred_at,original_at)
SELECT 'movement','legacy',m.movement_type,m.id,b.name,s.name,c.name,l.key,NULL,m.delta,m.reference,m.created_at,m.created_at
FROM core_inventorymovement m JOIN core_brand b ON b.id=m.brand_id
JOIN core_size s ON s.id=m.size_id JOIN core_color c ON c.id=m.color_id JOIN core_stocklocation l ON l.id=m.location_id;
CREATE FUNCTION darma_inventory_audit_v157() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    rec record; ov integer; nv integer; src text; k text; ref text; orig timestamptz;
BEGIN
    IF TG_OP='DELETE' THEN rec:=OLD; ELSE rec:=NEW; END IF;
    IF TG_TABLE_NAME='core_inventorymovement' THEN
        src:='movement'; k:=rec.movement_type; ref:=rec.reference; orig:=rec.created_at;
        IF TG_OP<>'INSERT' THEN ov:=OLD.delta; END IF;
        IF TG_OP<>'DELETE' THEN nv:=NEW.delta; END IF;
        IF TG_OP='UPDATE' AND NEW IS NOT DISTINCT FROM OLD THEN RETURN NEW; END IF;
    ELSE
        src:='balance'; k:='balance'; ref:=''; orig:=NULL;
        IF TG_OP<>'INSERT' THEN ov:=OLD.qty; END IF;
        IF TG_OP<>'DELETE' THEN nv:=NEW.qty; END IF;
        IF TG_OP='UPDATE' AND NEW IS NOT DISTINCT FROM OLD THEN RETURN NEW; END IF;
        IF TG_OP='INSERT' AND nv=0 THEN RETURN NEW; END IF;
    END IF;
    INSERT INTO core_inventoryhistoryevent
    (source,event,kind,object_id,brand,size,color,location,old_value,new_value,reference,occurred_at,original_at)
    VALUES(src,lower(TG_OP),k,rec.id,
    COALESCE((SELECT name FROM core_brand WHERE id=rec.brand_id),'#'||rec.brand_id),
    COALESCE((SELECT name FROM core_size WHERE id=rec.size_id),'#'||rec.size_id),
    COALESCE((SELECT name FROM core_color WHERE id=rec.color_id),'#'||rec.color_id),
    COALESCE((SELECT key FROM core_stocklocation WHERE id=rec.location_id),'#'||rec.location_id),
    ov,nv,ref,clock_timestamp(),orig);
    IF TG_OP='DELETE' THEN RETURN OLD; ELSE RETURN NEW; END IF;
END; $$;
CREATE TRIGGER darma_movement_audit_v157 AFTER INSERT OR UPDATE OR DELETE ON core_inventorymovement
FOR EACH ROW EXECUTE FUNCTION darma_inventory_audit_v157();
CREATE TRIGGER darma_balance_audit_v157 AFTER INSERT OR UPDATE OR DELETE ON core_stockbalance
FOR EACH ROW EXECUTE FUNCTION darma_inventory_audit_v157();
"""
REVERSE = """
DROP TRIGGER IF EXISTS darma_movement_audit_v157 ON core_inventorymovement;
DROP TRIGGER IF EXISTS darma_balance_audit_v157 ON core_stockbalance;
DROP FUNCTION IF EXISTS darma_inventory_audit_v157();
"""

class Migration(migrations.Migration):
    dependencies = [("core", "0025_tapsi_receipts_auto_fabric_v147")]
    operations = [
        migrations.CreateModel(
            name="InventoryHistoryEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("source", models.CharField(max_length=12, db_index=True)),
                ("event", models.CharField(max_length=12)),
                ("kind", models.CharField(max_length=20, db_index=True)),
                ("object_id", models.BigIntegerField()),
                ("brand", models.CharField(max_length=50)),
                ("size", models.CharField(max_length=20)),
                ("color", models.CharField(max_length=50)),
                ("location", models.CharField(max_length=20)),
                ("old_value", models.IntegerField(null=True)),
                ("new_value", models.IntegerField(null=True)),
                ("reference", models.CharField(max_length=120, blank=True)),
                ("occurred_at", models.DateTimeField(db_index=True)),
                ("original_at", models.DateTimeField(null=True)),
            ],
            options={"ordering": ["-occurred_at", "-id"]},
        ),
        migrations.RunSQL(SQL, REVERSE),
    ]
