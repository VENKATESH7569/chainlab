-- chainlab local index. Everything here comes from your own node.
-- Amounts are stored as exact integer strings in the chain's smallest unit,
-- because wei-scale totals do not fit comfortably in SQLite's 64-bit INTEGER.

CREATE TABLE IF NOT EXISTS chains (
    chain TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    network TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    first_height INTEGER,
    last_height INTEGER,
    finality_depth INTEGER,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS blocks (
    chain TEXT NOT NULL,
    height INTEGER NOT NULL,
    hash TEXT NOT NULL,
    parent_hash TEXT,
    timestamp INTEGER,
    tx_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (chain, height)
);

CREATE TABLE IF NOT EXISTS transactions (
    chain TEXT NOT NULL,
    txid TEXT NOT NULL,
    height INTEGER,
    block_time INTEGER,
    from_address TEXT,
    to_address TEXT,
    value TEXT NOT NULL DEFAULT '0',
    fee TEXT,
    status TEXT NOT NULL DEFAULT 'confirmed',
    PRIMARY KEY (chain, txid)
);

CREATE INDEX IF NOT EXISTS idx_transactions_from ON transactions (chain, from_address, height);
CREATE INDEX IF NOT EXISTS idx_transactions_to ON transactions (chain, to_address, height);
CREATE INDEX IF NOT EXISTS idx_transactions_height ON transactions (chain, height);

-- Bitcoin and Solana transactions have several outputs; EVM ones do not use this.
CREATE TABLE IF NOT EXISTS transaction_outputs (
    chain TEXT NOT NULL,
    txid TEXT NOT NULL,
    vout INTEGER NOT NULL,
    address TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (chain, txid, vout)
);

CREATE INDEX IF NOT EXISTS idx_outputs_address ON transaction_outputs (chain, address);

CREATE TABLE IF NOT EXISTS addresses (
    chain TEXT NOT NULL,
    address TEXT NOT NULL,
    first_height INTEGER,
    last_height INTEGER,
    PRIMARY KEY (chain, address)
);

CREATE TABLE IF NOT EXISTS balance_snapshots (
    chain TEXT NOT NULL,
    address TEXT NOT NULL,
    height INTEGER NOT NULL,
    balance TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    PRIMARY KEY (chain, address, height)
);

CREATE TABLE IF NOT EXISTS token_transfers (
    chain TEXT NOT NULL,
    txid TEXT NOT NULL,
    log_index INTEGER NOT NULL,
    token TEXT NOT NULL,
    from_address TEXT,
    to_address TEXT,
    amount TEXT NOT NULL,
    height INTEGER,
    PRIMARY KEY (chain, txid, log_index)
);

CREATE INDEX IF NOT EXISTS idx_token_transfers_token ON token_transfers (chain, token);

CREATE TABLE IF NOT EXISTS contract_logs (
    chain TEXT NOT NULL,
    txid TEXT NOT NULL,
    log_index INTEGER NOT NULL,
    address TEXT NOT NULL,
    topic0 TEXT,
    topic1 TEXT,
    topic2 TEXT,
    topic3 TEXT,
    data TEXT,
    height INTEGER,
    PRIMARY KEY (chain, txid, log_index)
);

CREATE INDEX IF NOT EXISTS idx_logs_address ON contract_logs (chain, address, height);
CREATE INDEX IF NOT EXISTS idx_logs_topic0 ON contract_logs (chain, topic0);

CREATE TABLE IF NOT EXISTS index_state (
    chain TEXT PRIMARY KEY,
    last_height INTEGER,
    last_hash TEXT,
    finalized_height INTEGER,
    updated_at TEXT
);

-- Every time the node's chain disagreed with what the index had stored: the
-- height it happened at, both hashes, and how deep below the tip it was. A
-- reorg the index corrected is evidence, not an error to hide.
CREATE TABLE IF NOT EXISTS reorg_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chain TEXT NOT NULL,
    height INTEGER NOT NULL,
    old_hash TEXT NOT NULL,
    new_hash TEXT NOT NULL,
    depth INTEGER NOT NULL,
    detected_at TEXT NOT NULL
);

-- Address activity: how much an address sent and received, in transaction counts.
CREATE VIEW IF NOT EXISTS v_address_activity AS
SELECT chain, address,
       SUM(sent) AS sent_count,
       SUM(received) AS received_count,
       MIN(height) AS first_height,
       MAX(height) AS last_height
FROM (
    SELECT chain, from_address AS address, 1 AS sent, 0 AS received, height
    FROM transactions WHERE from_address IS NOT NULL
    UNION ALL
    SELECT chain, to_address AS address, 0 AS sent, 1 AS received, height
    FROM transactions WHERE to_address IS NOT NULL
    UNION ALL
    SELECT chain, address, 0 AS sent, 1 AS received, NULL AS height
    FROM transaction_outputs
) GROUP BY chain, address;

-- Transactions per day, straight from the local index.
CREATE VIEW IF NOT EXISTS v_daily_transaction_counts AS
SELECT chain,
       date(block_time, 'unixepoch') AS day,
       COUNT(*) AS tx_count
FROM transactions
WHERE block_time IS NOT NULL
GROUP BY chain, day;
