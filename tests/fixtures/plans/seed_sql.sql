CREATE TABLE customers (id int PRIMARY KEY, email varchar(80) NOT NULL, name varchar(80), city varchar(40));
CREATE INDEX customers_email ON customers (email);
CREATE TABLE orders (id int PRIMARY KEY, customer_id int NOT NULL, tenant int NOT NULL, status varchar(20) NOT NULL, note varchar(80), total int NOT NULL,
  CONSTRAINT orders_customer FOREIGN KEY (customer_id) REFERENCES customers (id));
CREATE INDEX orders_customer ON orders (customer_id);
CREATE INDEX orders_status ON orders (status);
CREATE INDEX orders_tenant ON orders (tenant, total);
CREATE TABLE tags (id int PRIMARY KEY, order_id int NOT NULL, label varchar(20), CONSTRAINT tags_order FOREIGN KEY (order_id) REFERENCES orders (id));
CREATE TABLE codes (code varchar(10) NOT NULL, label varchar(20));
CREATE TABLE events (id int PRIMARY KEY, tenant int NOT NULL, kind varchar(10) NOT NULL, amount int NOT NULL);
CREATE INDEX events_tenant ON events (tenant);
INSERT INTO customers VALUES (1,'CANARY1@x.com','a','p'),(2,'CANARY2@x.com','b','q'),(3,'CANARY3@x.com','c','p'),(4,'d@x.com','d','q'),(5,'e@x.com','e','p');
INSERT INTO orders VALUES (1,1,1,'new','CANARY',10),(2,1,1,'new','x',20),(3,2,1,'paid','x',30),(4,3,2,'paid','y',40),(5,4,2,'sent','y',50),(6,1,2,'new','z',60),(7,2,3,'paid','z',70),(8,3,3,'new','z',80);
INSERT INTO tags VALUES (1,1,'a'),(2,1,'b'),(3,2,'a');
INSERT INTO codes VALUES ('a','one'),('b','two'),('c','three');
INSERT INTO events WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 900) SELECT i, i % 2, CASE WHEN i % 100 = 0 THEN 'rare' ELSE 'usual' END, i FROM n;
