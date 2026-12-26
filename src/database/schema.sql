CREATE TABLE IF NOT EXISTS source_snapshots (
    merchant_id TEXT NOT NULL,
    snapshot_version INTEGER NOT NULL,
    snapshot_digest TEXT NOT NULL,
    semantic_digest TEXT NOT NULL,
    base_version INTEGER,
    payload_json TEXT NOT NULL,
    created_at TEXT,
    PRIMARY KEY (merchant_id, snapshot_version)
);

CREATE TABLE IF NOT EXISTS intake_receipts (
    receipt_id TEXT NOT NULL,
    merchant_id TEXT NOT NULL,
    artifact_sha256 TEXT,
    received_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS intake_receipt_artifact
    ON intake_receipts (merchant_id, receipt_id, COALESCE(artifact_sha256, ''));

CREATE TABLE IF NOT EXISTS evidence_refs (
    evidence_id TEXT PRIMARY KEY NOT NULL,
    merchant_id TEXT NOT NULL,
    binding_id TEXT NOT NULL,
    target_ref TEXT NOT NULL,
    artifact_sha256 TEXT NOT NULL,
    purpose TEXT NOT NULL,
    received_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS financial_releases (
    release_id TEXT PRIMARY KEY NOT NULL,
    merchant_id TEXT NOT NULL,
    run_mode TEXT NOT NULL,
    may_activate INTEGER NOT NULL CHECK (may_activate IN (0, 1)),
    as_of TEXT NOT NULL,
    snapshot_digest TEXT NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS active_release (
    merchant_id TEXT PRIMARY KEY NOT NULL,
    release_id TEXT NOT NULL,
    revision INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS outbox (
    event_id TEXT PRIMARY KEY NOT NULL,
    event TEXT NOT NULL,
    merchant_id TEXT NOT NULL,
    subject_refs_json TEXT NOT NULL,
    attributes_json TEXT NOT NULL,
    committed_at TEXT
);

-- Presentation view model per merchant (C13 projection of a release), served to the frontend through the backend.
CREATE TABLE IF NOT EXISTS ui_views (
    merchant_id TEXT NOT NULL,
    release_id TEXT NOT NULL,
    snapshot_digest TEXT NOT NULL,
    engine_version TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (merchant_id, release_id)
);

-- Sign-in identities and their current store assignments.
CREATE TABLE IF NOT EXISTS accounts (
    account_id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL,
    email TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS account_merchants (
    account_id TEXT NOT NULL,
    merchant_id TEXT NOT NULL,
    access TEXT NOT NULL CHECK (access IN ('owner', 'manager', 'accountant', 'importer')),
    position INTEGER NOT NULL,
    PRIMARY KEY (account_id, merchant_id)
);

CREATE TABLE IF NOT EXISTS store_access_versions (
    owner_id TEXT PRIMARY KEY NOT NULL,
    version INTEGER NOT NULL CHECK (version >= 0)
);

-- Contact details edited in the app. Source snapshots stay untouched; this only overrides what is displayed.
CREATE TABLE IF NOT EXISTS merchant_contacts (
    merchant_id TEXT PRIMARY KEY NOT NULL,
    contact_email TEXT NOT NULL,
    address TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS artifacts (
    merchant_id TEXT NOT NULL,
    zone TEXT NOT NULL,
    kind TEXT NOT NULL,
    artifact_key TEXT NOT NULL,
    version INTEGER NOT NULL,
    digest TEXT NOT NULL,
    author TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    supersedes INTEGER,
    PRIMARY KEY (merchant_id, zone, kind, artifact_key, version)
);

CREATE TABLE IF NOT EXISTS active_pointers (
    merchant_id TEXT NOT NULL,
    zone TEXT NOT NULL,
    kind TEXT NOT NULL,
    artifact_key TEXT NOT NULL,
    version INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    PRIMARY KEY (merchant_id, zone, kind, artifact_key),
    FOREIGN KEY (merchant_id, zone, kind, artifact_key, version)
        REFERENCES artifacts (merchant_id, zone, kind, artifact_key, version)
);

CREATE TABLE IF NOT EXISTS audit_log (
    audit_id TEXT PRIMARY KEY NOT NULL,
    merchant_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    subject_ref TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    at TEXT NOT NULL
);

-- Each audit row is sealed with the seal before it, so an edited, removed or inserted row breaks the chain.
CREATE TABLE IF NOT EXISTS audit_chain (
    seq INTEGER PRIMARY KEY NOT NULL,
    audit_id TEXT UNIQUE NOT NULL,
    digest TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS audit_log_keep BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'the audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_log_stay BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'the audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_chain_keep BEFORE UPDATE ON audit_chain
BEGIN SELECT RAISE(ABORT, 'the audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_chain_stay BEFORE DELETE ON audit_chain
BEGIN SELECT RAISE(ABORT, 'the audit log is append-only'); END;

CREATE INDEX IF NOT EXISTS audit_merchant ON audit_log (merchant_id, subject_ref);
CREATE INDEX IF NOT EXISTS outbox_merchant ON outbox (merchant_id, event);
