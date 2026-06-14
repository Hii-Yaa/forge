"""空の工場 (Empty Factory) — Flask harness.

Run:  python app.py   (then open http://127.0.0.1:5050)

The app never generates research content. Each route either shows a human a
node, records what they typed, or reports what has been logged. That is all.
"""

from flask import (Flask, abort, redirect, render_template,
                   request, send_file, url_for, Response)
import io
import json

from factory import nodes, store

app = Flask(__name__)
store.init_db()


# ---------------------------------------------------------------------------
# Form parsing
# ---------------------------------------------------------------------------

def parse_content(field_specs, form):
    content = {}
    for name, _label, kind, _req in field_specs:
        raw = form.get(name, "").strip()
        if kind == "list":
            content[name] = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        else:
            content[name] = raw
    return content


def parse_tags(form):
    raw = form.get("tags", "").strip()
    return [t.strip() for t in raw.split(",") if t.strip()]


# ---------------------------------------------------------------------------
# Cycles
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return render_template("index.html", cycles=store.list_cycles())


@app.route("/cycle/new", methods=["POST"])
def cycle_new():
    title = request.form.get("title", "").strip() or "untitled cycle"
    topic = request.form.get("topic", "").strip()
    cid = store.create_cycle(title, topic)
    store.log_event(cid, None, "cycle_created", payload={"title": title, "topic": topic})
    return redirect(url_for("cycle", cid=cid))


@app.route("/cycle/<cid>")
def cycle(cid):
    c = store.get_cycle(cid)
    if not c:
        abort(404)
    items = store.list_items(cid)
    # group by type, annotate result mode / discard / sendback for display
    by_type = {}
    for it in items:
        by_type.setdefault(it["type"], []).append(it)

    result_status = {}
    for r in by_type.get("Result", []):
        result_status[r["id"]] = {
            "sendbacks": store.sendback_count(cid, r["id"]),
            "discarded": store.is_discarded(cid, r["id"]),
            "mode": r["extra"].get("result_mode"),
        }

    dwell = store.dwell_by_node(cid)
    warnings = []
    for rid, st in result_status.items():
        if st["sendbacks"] > nodes.SENDBACK_LIMIT:
            warnings.append(f"Result {rid} は {st['sendbacks']} 回差し戻されました"
                            f"（上限 {nodes.SENDBACK_LIMIT}）。")

    return render_template(
        "cycle.html", cycle=c, nodes=nodes.NODES, by_type=by_type,
        item_types=nodes.ITEM_TYPES, result_status=result_status,
        dwell=dwell, warnings=warnings, locked_pred=store.has_locked_prediction(cid),
    )


# ---------------------------------------------------------------------------
# Node screen
# ---------------------------------------------------------------------------

def _node_or_404(key):
    n = nodes.NODE_BY_KEY.get(key)
    if not n:
        abort(404)
    return n


@app.route("/cycle/<cid>/node/<key>")
def node(cid, key):
    c = store.get_cycle(cid)
    if not c:
        abort(404)
    n = _node_or_404(key)
    store.log_event(cid, key, "enter_node")

    parents = store.list_items_of_types(cid, n["parent_types"]) if n["parent_types"] else []
    # for the QC node, parents are Results not yet discarded
    if n.get("is_qc"):
        parents = [p for p in parents if not store.is_discarded(cid, p["id"])]

    blocker = None
    if n.get("requires_locked_prediction") and not store.has_locked_prediction(cid):
        blocker = "凍結された Prediction がありません。先に 予想 ノードで予想を提出してください。"

    out_fields = nodes.ITEM_TYPES[n["output_type"]]["fields"]
    chat = store.chat_log(cid, key)

    return render_template(
        "node.html", cycle=c, node=n, parents=parents, blocker=blocker,
        out_fields=out_fields, out_label=nodes.ITEM_TYPES[n["output_type"]]["label"],
        chat=chat, item_types=nodes.ITEM_TYPES, all_nodes=nodes.NODES,
    )


@app.route("/cycle/<cid>/node/<key>/chat", methods=["POST"])
def node_chat(cid, key):
    _node_or_404(key)
    msg = request.form.get("message", "").strip()
    who = request.form.get("who", "me").strip() or "me"
    if msg:
        store.log_event(cid, key, "chat",
                        payload={"who": who, "text": msg},
                        dwell_ms=store.dwell_since_enter(cid, key))
    return redirect(url_for("node", cid=cid, key=key) + "#chat")


@app.route("/cycle/<cid>/node/<key>/submit", methods=["POST"])
def node_submit(cid, key):
    c = store.get_cycle(cid)
    if not c:
        abort(404)
    n = _node_or_404(key)
    dwell = store.dwell_since_enter(cid, key)

    if n.get("is_qc"):
        return _qc_submit(cid, n, dwell)

    if n.get("requires_locked_prediction") and not store.has_locked_prediction(cid):
        abort(400, "凍結された Prediction がありません。")

    parent_ids = request.form.getlist("parent")
    content = parse_content(nodes.ITEM_TYPES[n["output_type"]]["fields"], request.form)
    validity = request.form.get("validity_scope", "").strip()
    tags = parse_tags(request.form)

    extra = {}
    if n["output_type"] == "Result":
        preds = [store.get_item(pid) for pid in parent_ids]
        preds = [p for p in preds if p and p["type"] == "Prediction"]
        extra["result_mode"] = store.result_mode(preds, store.now_ms())

    iid = store.create_item(
        cid, n["output_type"], key, content, parent_ids,
        validity_scope=validity, tags=tags,
        lock=bool(n.get("locks")), extra=extra,
    )

    # the return belt: spawning a question from a Result/VerifiedResult.
    is_return = n["key"] == "pose" and any(
        (store.get_item(pid) or {}).get("type") in ("Result", "VerifiedResult")
        for pid in parent_ids
    )
    store.log_event(cid, key, "return_belt" if is_return else "submit",
                    item_id=iid,
                    payload={"output_type": n["output_type"], "parent_ids": parent_ids,
                             "tags": tags, "extra": extra},
                    dwell_ms=dwell)
    return redirect(url_for("item_view", cid=cid, iid=iid))


def _qc_submit(cid, n, dwell):
    result_id = request.form.get("result_id", "").strip()
    result = store.get_item(result_id)
    if not result or result["type"] != "Result":
        abort(400, "QC 対象の Result を選択してください。")

    classification = request.form.get("classification", "")   # defect | discovery
    decision = request.form.get("decision", "")               # pass | sendback | discard
    notes = request.form.get("verdict_notes", "").strip()
    tags = parse_tags(request.form)
    base_payload = {"result_id": result_id, "classification": classification,
                    "notes": notes, "tags": tags}

    if decision == "pass":
        iid = store.create_item(
            cid, "VerifiedResult", n["key"], {"verdict_notes": notes},
            [result_id], validity_scope=request.form.get("validity_scope", "").strip(),
            tags=tags, extra={"classification": classification},
        )
        store.log_event(cid, n["key"], "qc_pass", item_id=iid,
                        payload=base_payload, dwell_ms=dwell)
        return redirect(url_for("item_view", cid=cid, iid=iid))

    if decision == "sendback":
        target = request.form.get("target_node", "").strip()
        base_payload["target_node"] = target
        store.log_event(cid, n["key"], "qc_sendback", item_id=result_id,
                        payload=base_payload, dwell_ms=dwell)
        return redirect(url_for("node", cid=cid, key=target) if target
                        else url_for("cycle", cid=cid))

    if decision == "discard":
        store.log_event(cid, n["key"], "qc_discard", item_id=result_id,
                        payload=base_payload, dwell_ms=dwell)
        return redirect(url_for("cycle", cid=cid))

    abort(400, "決定（通す／差し戻し／廃棄）を選んでください。")


# ---------------------------------------------------------------------------
# Items / log / export
# ---------------------------------------------------------------------------

@app.route("/cycle/<cid>/item/<iid>")
def item_view(cid, iid):
    it = store.get_item(iid)
    if not it or it["cycle_id"] != cid:
        abort(404)
    parents = [store.get_item(p) for p in it["parent_ids"]]
    parents = [p for p in parents if p]
    children = [c for c in store.list_items(cid) if iid in c["parent_ids"]]
    spec = nodes.ITEM_TYPES.get(it["type"], {})
    return render_template("item.html", cycle=store.get_cycle(cid), item=it,
                           parents=parents, children=children, spec=spec)


@app.route("/cycle/<cid>/log")
def log_view(cid):
    c = store.get_cycle(cid)
    if not c:
        abort(404)
    return render_template("log.html", cycle=c, events=store.list_events(cid))


@app.route("/cycle/<cid>/export.json")
def export(cid):
    if not store.get_cycle(cid):
        abort(404)
    data = store.export_cycle(cid)
    buf = io.BytesIO(json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))
    return send_file(buf, mimetype="application/json", as_attachment=True,
                     download_name=f"cycle_{cid}.json")


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5050, debug=True)
