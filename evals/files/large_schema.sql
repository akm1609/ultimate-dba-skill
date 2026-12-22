-- Source of snapshot_large_postgresql19.json: 120 tables in 10 modules with a few planted defects.
-- Rebuild: load into a disposable PostgreSQL 19 database, ANALYZE, then run assets/audit/snapshot_postgresql.sql.
CREATE SCHEMA core;
DO $$
DECLARE
  modules text[] := ARRAY['catalog','sales','billing','shipping','returns','loyalty','marketing','support','warehouse','identity'];
  parts text[] := ARRAY['account','item','event','rule','batch','note','policy','channel','region','task','report','setting'];
  m text; p text; parent text;
BEGIN
  FOREACH m IN ARRAY modules LOOP
    parent := NULL;
    FOREACH p IN ARRAY parts LOOP
      EXECUTE format('CREATE TABLE core.%I (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, name text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now())', m || '_' || p || 's');
      IF parent IS NOT NULL THEN
        EXECUTE format('ALTER TABLE core.%I ADD COLUMN %I bigint NOT NULL REFERENCES core.%I (id)', m || '_' || p || 's', parent, parent || 's');
        EXECUTE format('CREATE INDEX ON core.%I (%I)', m || '_' || p || 's', parent);
        -- keep a readable reference name
        EXECUTE format('ALTER TABLE core.%I RENAME COLUMN %I TO %I', m || '_' || p || 's', parent, parent || '_id');
      END IF;
      parent := m || '_' || p;
    END LOOP;
  END LOOP;
END $$;
-- Planted
ALTER TABLE core.billing_items ADD COLUMN sales_item_id bigint NOT NULL;
CREATE INDEX ON core.billing_items (sales_item_id);
ALTER TABLE core.billing_items ADD CONSTRAINT billing_items_sales_item_fk FOREIGN KEY (sales_item_id) REFERENCES core.sales_items (id) NOT ENFORCED;
ALTER TABLE core.shipping_events ADD COLUMN sales_account_id integer NOT NULL REFERENCES core.sales_accounts (id);
CREATE INDEX ON core.shipping_events (sales_account_id);
CREATE TABLE core.support_messages (id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY, body text NOT NULL, created_at timestamptz NOT NULL DEFAULT now());
ALTER TABLE core.returns_batchs ADD COLUMN refund_amount double precision NOT NULL DEFAULT 0;
ALTER TABLE core.loyalty_events ADD COLUMN identity_account_id bigint NOT NULL;
ALTER TABLE core.warehouse_tasks ADD COLUMN catalog_item_id bigint NOT NULL REFERENCES core.catalog_items (id) ON DELETE CASCADE;
-- Deliberate: the price paid is a snapshot, not a stale copy
ALTER TABLE core.catalog_items ADD COLUMN unit_price numeric(12,2) NOT NULL DEFAULT 0;
ALTER TABLE core.sales_items ADD COLUMN catalog_item_id bigint NOT NULL REFERENCES core.catalog_items (id), ADD COLUMN unit_price numeric(12,2) NOT NULL DEFAULT 0;
CREATE INDEX ON core.sales_items (catalog_item_id);
INSERT INTO core.support_messages (body) SELECT 'm' FROM generate_series(1, 500);
SELECT setval(pg_get_serial_sequence('core.support_messages', 'id'), 1997000000);
