-- qbot#49: the supermarket chains' public price files, kept once the Owner turns them on in
-- Settings → Shopping. A chain is listed only while they are on.
CREATE TABLE grocery_chains (
    chain TEXT PRIMARY KEY,
    store TEXT,
    store_name TEXT,
    items INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT,
    tried_at TEXT,
    problem TEXT
);

CREATE TABLE grocery_products (
    chain TEXT NOT NULL REFERENCES grocery_chains (chain) ON DELETE CASCADE,
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    maker TEXT NOT NULL DEFAULT '',
    size TEXT NOT NULL DEFAULT '',
    weighted INTEGER NOT NULL DEFAULT 0,
    price REAL NOT NULL,
    PRIMARY KEY (chain, code)
);

CREATE INDEX grocery_products_code ON grocery_products (code);
