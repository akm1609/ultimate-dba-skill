-- Disposable audit fixture with planted defects. Each comment names the rule it should trigger.
-- shop.categories and shop.coupons are clean controls and must produce no findings.
\set ON_ERROR_STOP on
CREATE SCHEMA shop;

CREATE TABLE shop.categories (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL UNIQUE,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE shop.coupons (
    id integer PRIMARY KEY,
    code text NOT NULL UNIQUE,
    percent_off numeric(5,2) NOT NULL CHECK (percent_off BETWEEN 0 AND 100)
);

CREATE TABLE shop.customers (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email text NOT NULL UNIQUE,
    name text,                                  -- never-null-column
    phone1 text, phone2 text, phone3 text,      -- repeating-group
    legacy_code text,                           -- always-null-column
    signup_source text NOT NULL,                -- low-cardinality-text
    created_at timestamp without time zone NOT NULL DEFAULT now()  -- timestamp-without-zone
);

CREATE TABLE shop.products (
    id serial PRIMARY KEY,                      -- sequence-exhaustion (setval below)
    category_id bigint NOT NULL REFERENCES shop.categories (id),  -- fk-missing-index
    sku text NOT NULL UNIQUE,
    price double precision NOT NULL             -- float-money
);

CREATE TABLE shop.orders (
    id bigint PRIMARY KEY,
    customer_id integer NOT NULL REFERENCES shop.customers (id),  -- fk-type-mismatch, fk-missing-index
    customer_email text,                        -- copied-parent-column
    coupon_id integer,                          -- missing-foreign-key
    status text NOT NULL,
    placed_on varchar(20)                       -- temporal-as-text
);
CREATE INDEX orders_status_idx ON shop.orders (status);           -- redundant-index
CREATE INDEX orders_status_id_idx ON shop.orders (status, id);

CREATE TABLE shop.order_items (                 -- no-primary-key
    order_id bigint NOT NULL REFERENCES shop.orders (id),
    product_id integer NOT NULL,
    quantity integer NOT NULL CHECK (quantity > 0),
    price numeric(12,2) NOT NULL                -- copied-parent-column (same name as products.price)
);
CREATE INDEX order_items_order_idx ON shop.order_items (order_id);
CREATE INDEX order_items_order_dup_idx ON shop.order_items (order_id);  -- duplicate-index
ALTER TABLE shop.order_items ADD CONSTRAINT order_items_product_fk
    FOREIGN KEY (product_id) REFERENCES shop.products (id) NOT VALID;  -- fk-not-validated

CREATE TABLE shop.returns (
    id bigint PRIMARY KEY,
    customer_id text NOT NULL,                  -- inconsistent-key-type, missing-foreign-key
    reason text
);

CREATE TABLE shop.events (
    id varchar(36) PRIMARY KEY,                 -- uuid-as-text
    kind text NOT NULL,
    occurred_at timestamptz NOT NULL
);

INSERT INTO shop.categories (name) VALUES ('tees'), ('hoodies');
INSERT INTO shop.coupons VALUES (1, 'WELCOME', 10);
INSERT INTO shop.customers (email, name, signup_source)
SELECT 'user' || n || '@example.test', 'User ' || n, (ARRAY['web', 'app', 'store'])[1 + n % 3]
FROM generate_series(1, 12000) AS n;
INSERT INTO shop.products (category_id, sku, price) VALUES (1, 'TEE-1', 799), (2, 'HOOD-1', 1499);
INSERT INTO shop.orders
SELECT n, 1 + n % 12000, 'user' || (1 + n % 12000) || '@example.test', NULL, 'placed', '2026-12-01'
FROM generate_series(1, 2000) AS n;
INSERT INTO shop.order_items SELECT n, 1, 1, 799 FROM generate_series(1, 2000) AS n;
SELECT setval('shop.products_id_seq', 2000000000);
-- Duplicate kinds make the harness's CREATE UNIQUE INDEX CONCURRENTLY fail: invalid-index.
INSERT INTO shop.events VALUES (gen_random_uuid()::text, 'view', now()), (gen_random_uuid()::text, 'view', now());

CREATE TABLE shop.event_tags (
    event_id varchar(36) NOT NULL,              -- missing-foreign-key, uuid-as-text
    tag text NOT NULL,
    PRIMARY KEY (event_id, tag)
);
