-- Disposable MySQL audit fixture with planted defects. Each comment names the rule it should trigger.
-- No foreign keys are declared anywhere: no-foreign-keys. categories is the clean control.
CREATE TABLE categories (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    UNIQUE KEY categories_name_uq (name),
    CONSTRAINT categories_name_nonempty CHECK (CHAR_LENGTH(name) > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE customers (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,            -- sequence-exhaustion (AUTO_INCREMENT below)
    email VARCHAR(255) NOT NULL,
    full_name VARCHAR(100),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP  -- mysql-timestamp-2038
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb3;                   -- legacy-utf8
ALTER TABLE customers AUTO_INCREMENT = 4000000000;

CREATE TABLE orders (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    customer_id BIGINT NOT NULL,                           -- missing-foreign-key, inconsistent-key-type
    customer_email VARCHAR(255),                           -- copied-parent-column
    total FLOAT NOT NULL,                                  -- float-money
    KEY orders_customer_idx (customer_id),
    KEY orders_customer_dup_idx (customer_id)              -- duplicate-index
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE audit_log (                                   -- no-primary-key, non-transactional-engine
    message TEXT,
    logged_at DATETIME
) ENGINE=MyISAM DEFAULT CHARSET=utf8mb4;

CREATE TABLE sessions (
    id CHAR(36) NOT NULL PRIMARY KEY,                      -- uuid-as-text
    customer_id INT UNSIGNED NOT NULL,                     -- missing-foreign-key
    expires_at TIMESTAMP NULL,                             -- mysql-timestamp-2038
    KEY sessions_customer_idx (customer_id),               -- redundant-index
    KEY sessions_customer_expiry_idx (customer_id, expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE products (
    id INT AUTO_INCREMENT PRIMARY KEY,
    category_id BIGINT NOT NULL,                           -- missing-foreign-key
    sku VARCHAR(40) NOT NULL,
    image1 VARCHAR(255), image2 VARCHAR(255), image3 VARCHAR(255),  -- repeating-group
    launched_on VARCHAR(10),                               -- temporal-as-text
    UNIQUE KEY products_sku_uq (sku),
    KEY products_category_idx (category_id),
    KEY products_launch_idx (launched_on) INVISIBLE        -- invisible-index
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

INSERT INTO categories (name) VALUES ('tees'), ('hoodies');
INSERT INTO customers (email, full_name) VALUES ('a@example.test', 'A'), ('b@example.test', 'B');
INSERT INTO orders (customer_id, customer_email, total)
SELECT id, email, 799 FROM customers;
INSERT INTO products (category_id, sku) VALUES (1, 'TEE-1'), (2, 'HOOD-1');
