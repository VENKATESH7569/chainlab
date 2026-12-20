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

-- Tokens seen in the logs, and what each one says it is. The registry is
-- filled by asking the contract (ERC-165, symbol, decimals), not by guessing
-- from the transfer shape, because a shape cannot tell an unindexed ERC-721
-- from an ERC-20.
CREATE TABLE IF NOT EXISTS tokens (
    chain TEXT NOT NULL,
    address TEXT NOT NULL,
    standard TEXT NOT NULL,
    symbol TEXT,
    name TEXT,
    decimals INTEGER,
    total_supply TEXT,
    source TEXT NOT NULL DEFAULT 'node',
    first_height INTEGER,
    last_height INTEGER,
    updated_at TEXT,
    PRIMARY KEY (chain, address)
);

-- One row per movement. An ERC-1155 TransferBatch is several rows sharing a
-- log, which is what sub_index separates. token_id is the NFT id or the
-- ERC-1155 id; for a fungible token it is NULL and amount carries the value.
CREATE TABLE IF NOT EXISTS token_transfers (
    chain TEXT NOT NULL,
    txid TEXT NOT NULL,
    log_index INTEGER NOT NULL,
    sub_index INTEGER NOT NULL DEFAULT 0,
    token TEXT NOT NULL,
    standard TEXT NOT NULL DEFAULT 'erc20',
    token_id TEXT,
    from_address TEXT,
    to_address TEXT,
    amount TEXT NOT NULL,
    height INTEGER,
    block_time INTEGER,
    PRIMARY KEY (chain, txid, log_index, sub_index)
);

CREATE INDEX IF NOT EXISTS idx_token_transfers_token ON token_transfers (chain, token, height);
CREATE INDEX IF NOT EXISTS idx_token_transfers_from ON token_transfers (chain, from_address);
CREATE INDEX IF NOT EXISTS idx_token_transfers_to ON token_transfers (chain, to_address);
CREATE INDEX IF NOT EXISTS idx_token_transfers_nft ON token_transfers (chain, token, token_id);

-- Transfers with the token's own metadata alongside, for anything that shows
-- a human a number: the index stores integers, the registry supplies decimals.
DROP VIEW IF EXISTS v_token_transfers;
CREATE VIEW v_token_transfers AS
SELECT t.chain, t.txid, t.log_index, t.sub_index, t.token, t.standard, t.token_id,
       t.from_address, t.to_address, t.amount, t.height, t.block_time,
       k.symbol, k.decimals, k.name
FROM token_transfers t
LEFT JOIN tokens k ON k.chain = t.chain AND k.address = t.token;

-- Who owns an NFT now: the newest transfer of that token id wins. Burns send to
-- the zero address, so the view reports them as the zero address rather than
-- pretending the previous owner still holds it.
DROP VIEW IF EXISTS v_nft_owners;
CREATE VIEW v_nft_owners AS
SELECT t.chain, t.token, t.token_id, t.to_address AS owner, t.height, t.txid
FROM token_transfers t
JOIN (
    SELECT chain, token, token_id,
           MAX(height * 1000000 + log_index * 100 + sub_index) AS rank
    FROM token_transfers
    WHERE standard = 'erc721' AND token_id IS NOT NULL
    GROUP BY chain, token, token_id
) newest
  ON newest.chain = t.chain
 AND newest.token = t.token
 AND newest.token_id = t.token_id
 AND newest.rank = t.height * 1000000 + t.log_index * 100 + t.sub_index;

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

-- Address activity: how many transactions an address sent and received.
-- A Bitcoin or Solana receipt shows up both as the transaction's to_address
-- and as an output row, and one transaction can pay the same address twice,
-- so the counts are of distinct transactions, not of rows.
DROP VIEW IF EXISTS v_address_activity;
CREATE VIEW v_address_activity AS
SELECT chain, address,
       COUNT(DISTINCT CASE WHEN role = 'sent' THEN txid END) AS sent_count,
       COUNT(DISTINCT CASE WHEN role = 'received' THEN txid END) AS received_count,
       MIN(height) AS first_height,
       MAX(height) AS last_height
FROM (
    SELECT chain, from_address AS address, txid, 'sent' AS role, height
    FROM transactions WHERE from_address IS NOT NULL
    UNION ALL
    SELECT chain, to_address AS address, txid, 'received' AS role, height
    FROM transactions WHERE to_address IS NOT NULL
    UNION ALL
    SELECT o.chain, o.address, o.txid, 'received' AS role, t.height
    FROM transaction_outputs o
    LEFT JOIN transactions t ON t.chain = o.chain AND t.txid = o.txid
    WHERE o.address IS NOT NULL
) GROUP BY chain, address;

-- Transactions per day, straight from the local index.
DROP VIEW IF EXISTS v_daily_transaction_counts;
CREATE VIEW v_daily_transaction_counts AS
SELECT chain,
       date(block_time, 'unixepoch') AS day,
       COUNT(*) AS tx_count
FROM transactions
WHERE block_time IS NOT NULL
GROUP BY chain, day;
