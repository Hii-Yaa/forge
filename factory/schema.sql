-- 空の工場 (Empty Factory) — schema.
--
-- Two append-only tables: `items` (typed research artifacts) and `events`
-- (everything that ever happened). Append-only is enforced at the DB level by
-- triggers that abort UPDATE/DELETE. The only mutation a row ever sees is the
-- INSERT that creates it. The Prediction "freeze" is therefore trivial: locked
-- is set at insert time and can never change.

CREATE TABLE IF NOT EXISTS cycles (
    id         TEXT PRIMARY KEY,
    title      TEXT NOT NULL,
    topic      TEXT,
    created_ms INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS items (
    id               TEXT PRIMARY KEY,
    cycle_id         TEXT NOT NULL,
    type             TEXT NOT NULL,
    content          TEXT NOT NULL,            -- JSON {field: value}
    parent_ids       TEXT NOT NULL,            -- JSON array of item ids
    produced_by_node TEXT NOT NULL,
    validity_scope   TEXT,                     -- free text: under what target/assumptions is this valid
    tags             TEXT,                     -- JSON array
    locked           INTEGER NOT NULL DEFAULT 0,
    locked_ms        INTEGER,                  -- frozen-at timestamp (Prediction)
    extra            TEXT,                     -- JSON, type-specific (e.g. result_mode)
    created_ms       INTEGER NOT NULL,
    FOREIGN KEY (cycle_id) REFERENCES cycles(id)
);

CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id   TEXT,
    node       TEXT,
    event_type TEXT NOT NULL,                  -- enter_node | chat | submit | rerun | qc_pass | qc_sendback | qc_discard | return_belt | export
    item_id    TEXT,                           -- item this event produced/concerns, if any
    payload    TEXT,                           -- JSON, free-form
    dwell_ms   INTEGER,                        -- focused time in node when this is a submit
    created_ms INTEGER NOT NULL,
    FOREIGN KEY (cycle_id) REFERENCES cycles(id)
);

CREATE INDEX IF NOT EXISTS idx_items_cycle  ON items(cycle_id);
CREATE INDEX IF NOT EXISTS idx_items_type   ON items(type);
CREATE INDEX IF NOT EXISTS idx_events_cycle ON events(cycle_id);
CREATE INDEX IF NOT EXISTS idx_events_node  ON events(cycle_id, node);

-- Append-only enforcement. The log is the ground truth; it must not be rewritten.
CREATE TRIGGER IF NOT EXISTS items_no_update
    BEFORE UPDATE ON items
BEGIN
    SELECT RAISE(ABORT, 'items is append-only: UPDATE is forbidden');
END;

CREATE TRIGGER IF NOT EXISTS items_no_delete
    BEFORE DELETE ON items
BEGIN
    SELECT RAISE(ABORT, 'items is append-only: DELETE is forbidden');
END;

CREATE TRIGGER IF NOT EXISTS events_no_update
    BEFORE UPDATE ON events
BEGIN
    SELECT RAISE(ABORT, 'events is append-only: UPDATE is forbidden');
END;

CREATE TRIGGER IF NOT EXISTS events_no_delete
    BEFORE DELETE ON events
BEGIN
    SELECT RAISE(ABORT, 'events is append-only: DELETE is forbidden');
END;
