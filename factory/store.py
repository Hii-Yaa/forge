"""Data access for the empty factory.

Everything here either INSERTs a row or reads rows. Nothing updates or deletes —
the DB triggers would abort it anyway. Derived state (was a result discarded? how
many times was it sent back?) is computed from the append-only event log, never
by mutating a status column.
"""

import json
import os
import sqlite3
import time
import uuid

from . import nodes

DB_PATH = os.environ.get(
    "FORGE_DB",
    os.path.join(os.path.dirname(os.path.dirname(__file__)), "factory.db"),
)
SCHEMA_PATH = os.path.join(os.path.dirname(__file__), "schema.sql")


def now_ms():
    return int(time.time() * 1000)


def iso(ms):
    if ms is None:
        return None
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(ms / 1000)) + \
        f".{int(ms % 1000):03d}"


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    with open(SCHEMA_PATH) as f:
        sql = f.read()
    conn = get_db()
    conn.executescript(sql)
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Row -> dict helpers
# ---------------------------------------------------------------------------

def _item_dict(row):
    if row is None:
        return None
    d = dict(row)
    d["content"] = json.loads(d["content"])
    d["parent_ids"] = json.loads(d["parent_ids"])
    d["tags"] = json.loads(d["tags"]) if d["tags"] else []
    d["extra"] = json.loads(d["extra"]) if d["extra"] else {}
    d["created_iso"] = iso(d["created_ms"])
    d["locked_iso"] = iso(d["locked_ms"])
    return d


def _event_dict(row):
    d = dict(row)
    d["payload"] = json.loads(d["payload"]) if d["payload"] else {}
    d["created_iso"] = iso(d["created_ms"])
    return d


# ---------------------------------------------------------------------------
# Cycles
# ---------------------------------------------------------------------------

def create_cycle(title, topic):
    cid = uuid.uuid4().hex[:12]
    conn = get_db()
    conn.execute(
        "INSERT INTO cycles (id, title, topic, created_ms) VALUES (?,?,?,?)",
        (cid, title, topic, now_ms()),
    )
    conn.commit()
    conn.close()
    return cid


def list_cycles():
    conn = get_db()
    rows = conn.execute("SELECT * FROM cycles ORDER BY created_ms DESC").fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d["created_iso"] = iso(d["created_ms"])
        out.append(d)
    return out


def get_cycle(cid):
    conn = get_db()
    r = conn.execute("SELECT * FROM cycles WHERE id=?", (cid,)).fetchone()
    conn.close()
    if r is None:
        return None
    d = dict(r)
    d["created_iso"] = iso(d["created_ms"])
    return d


# ---------------------------------------------------------------------------
# Items
# ---------------------------------------------------------------------------

def create_item(cycle_id, item_type, node, content, parent_ids,
                validity_scope="", tags=None, lock=False, extra=None):
    iid = uuid.uuid4().hex[:12]
    ms = now_ms()
    conn = get_db()
    conn.execute(
        """INSERT INTO items
           (id, cycle_id, type, content, parent_ids, produced_by_node,
            validity_scope, tags, locked, locked_ms, extra, created_ms)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            iid, cycle_id, item_type, json.dumps(content, ensure_ascii=False),
            json.dumps(parent_ids), node, validity_scope,
            json.dumps(tags or [], ensure_ascii=False),
            1 if lock else 0, ms if lock else None,
            json.dumps(extra or {}, ensure_ascii=False), ms,
        ),
    )
    conn.commit()
    conn.close()
    return iid


def get_item(iid):
    conn = get_db()
    r = conn.execute("SELECT * FROM items WHERE id=?", (iid,)).fetchone()
    conn.close()
    return _item_dict(r)


def list_items(cycle_id, item_type=None):
    conn = get_db()
    if item_type:
        rows = conn.execute(
            "SELECT * FROM items WHERE cycle_id=? AND type=? ORDER BY created_ms",
            (cycle_id, item_type),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM items WHERE cycle_id=? ORDER BY created_ms",
            (cycle_id,),
        ).fetchall()
    conn.close()
    return [_item_dict(r) for r in rows]


def list_items_of_types(cycle_id, types):
    out = []
    for t in types:
        out.extend(list_items(cycle_id, t))
    out.sort(key=lambda i: i["created_ms"])
    return out


def has_locked_prediction(cycle_id):
    conn = get_db()
    r = conn.execute(
        "SELECT COUNT(*) c FROM items WHERE cycle_id=? AND type='Prediction' AND locked=1",
        (cycle_id,),
    ).fetchone()
    conn.close()
    return r["c"] > 0


# ---------------------------------------------------------------------------
# Events (append-only log)
# ---------------------------------------------------------------------------

def log_event(cycle_id, node, event_type, item_id=None, payload=None, dwell_ms=None):
    conn = get_db()
    conn.execute(
        """INSERT INTO events
           (cycle_id, node, event_type, item_id, payload, dwell_ms, created_ms)
           VALUES (?,?,?,?,?,?,?)""",
        (
            cycle_id, node, event_type, item_id,
            json.dumps(payload or {}, ensure_ascii=False), dwell_ms, now_ms(),
        ),
    )
    conn.commit()
    conn.close()


def list_events(cycle_id, node=None):
    conn = get_db()
    if node:
        rows = conn.execute(
            "SELECT * FROM events WHERE cycle_id=? AND node=? ORDER BY id",
            (cycle_id, node),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM events WHERE cycle_id=? ORDER BY id",
            (cycle_id,),
        ).fetchall()
    conn.close()
    return [_event_dict(r) for r in rows]


def chat_log(cycle_id, node):
    return [e for e in list_events(cycle_id, node) if e["event_type"] == "chat"]


# ---------------------------------------------------------------------------
# Dwell time: time spent focused in a node, measured from the most recent
# enter_node event to the action that ends it (a submit / chat / decision).
# ---------------------------------------------------------------------------

def last_enter_ms(cycle_id, node):
    conn = get_db()
    r = conn.execute(
        """SELECT created_ms FROM events
           WHERE cycle_id=? AND node=? AND event_type='enter_node'
           ORDER BY id DESC LIMIT 1""",
        (cycle_id, node),
    ).fetchone()
    conn.close()
    return r["created_ms"] if r else None


def dwell_since_enter(cycle_id, node):
    enter = last_enter_ms(cycle_id, node)
    if enter is None:
        return None
    return now_ms() - enter


def dwell_by_node(cycle_id):
    """Sum dwell_ms recorded on submit/decision events, grouped by node."""
    conn = get_db()
    rows = conn.execute(
        """SELECT node, SUM(dwell_ms) total, COUNT(dwell_ms) n
           FROM events WHERE cycle_id=? AND dwell_ms IS NOT NULL
           GROUP BY node""",
        (cycle_id,),
    ).fetchall()
    conn.close()
    return {r["node"]: {"total_ms": r["total"], "n": r["n"]} for r in rows}


# ---------------------------------------------------------------------------
# QC helpers
# ---------------------------------------------------------------------------

def sendback_count(cycle_id, result_id):
    """How many times this specific Result has been bounced back."""
    conn = get_db()
    rows = conn.execute(
        "SELECT payload FROM events WHERE cycle_id=? AND event_type='qc_sendback'",
        (cycle_id,),
    ).fetchall()
    conn.close()
    n = 0
    for r in rows:
        p = json.loads(r["payload"]) if r["payload"] else {}
        if p.get("result_id") == result_id:
            n += 1
    return n


def is_discarded(cycle_id, result_id):
    conn = get_db()
    rows = conn.execute(
        "SELECT payload FROM events WHERE cycle_id=? AND event_type='qc_discard'",
        (cycle_id,),
    ).fetchall()
    conn.close()
    for r in rows:
        p = json.loads(r["payload"]) if r["payload"] else {}
        if p.get("result_id") == result_id:
            return True
    return False


# ---------------------------------------------------------------------------
# confirmatory / exploratory: derived purely from timestamps.
# A result is confirmatory w.r.t. a prediction iff the prediction was frozen
# BEFORE the result existed. If no parent prediction predates it -> exploratory.
# ---------------------------------------------------------------------------

def result_mode(parent_predictions, result_created_ms):
    for p in parent_predictions:
        if p.get("locked") and p.get("locked_ms") is not None \
                and p["locked_ms"] <= result_created_ms:
            return "confirmatory"
    return "exploratory"


# ---------------------------------------------------------------------------
# Export one cycle as JSON (held-out eval material).
# ---------------------------------------------------------------------------

def export_cycle(cycle_id):
    cycle = get_cycle(cycle_id)
    items = list_items(cycle_id)
    events = list_events(cycle_id)
    dwell = dwell_by_node(cycle_id)
    log_event(cycle_id, None, "export", payload={"item_count": len(items),
                                                 "event_count": len(events)})
    return {
        "cycle": cycle,
        "items": items,
        "events": events,
        "dwell_by_node": dwell,
        "exported_iso": iso(now_ms()),
    }
