"""End-to-end smoke test driving the whole line through the Flask test client.
Run: python smoke_test.py  (uses a throwaway DB)."""
import os, tempfile, json
from werkzeug.datastructures import MultiDict

os.environ["FORGE_DB"] = os.path.join(tempfile.mkdtemp(), "test.db")

import app as appmod
from factory import store

client = appmod.app.test_client()


def submit(cid, key, data):
    return client.post(f"/cycle/{cid}/node/{key}/submit", data=data,
                       follow_redirects=False)


# new cycle
r = client.post("/cycle/new", data={"title": "t", "topic": "es1nifs"})
cid = r.headers["Location"].rsplit("/", 1)[-1]
print("cycle", cid)

# collect -> process -> pose -> predict
client.get(f"/cycle/{cid}/node/collect")
submit(cid, "collect", {"title": "Aurora paper", "notes": "n"})
paper = store.list_items(cid, "DownloadedPaper")[0]["id"]

client.get(f"/cycle/{cid}/node/process")
submit(cid, "process", {"summary": "s", "parent": paper})
sp = store.list_items(cid, "StructuredPaper")[0]["id"]

client.get(f"/cycle/{cid}/node/pose")
submit(cid, "pose", {"question": "q?", "parent": sp})
q = store.list_items(cid, "PosedQuestion")[0]["id"]

# Execute must be blocked before a locked prediction exists
assert not store.has_locked_prediction(cid)
client.get(f"/cycle/{cid}/node/execute")
blocked = submit(cid, "execute", {"result": "r", "parent": ""})
assert blocked.status_code == 400, "execute should be blocked w/o locked prediction"
print("execute correctly blocked before prediction freeze")

# predict (locks)
client.get(f"/cycle/{cid}/node/predict")
submit(cid, "predict", {"prediction": "p", "parent": q})
pred = store.list_items(cid, "Prediction")[0]
assert pred["locked"] == 1 and pred["locked_ms"], "prediction must freeze on submit"
print("prediction frozen at", store.iso(pred["locked_ms"]))

# append-only: prediction cannot be mutated
try:
    db = store.get_db()
    db.execute("UPDATE items SET content='x' WHERE id=?", (pred["id"],))
    db.commit()
    raise SystemExit("FAIL: UPDATE was allowed")
except Exception as e:
    print("append-only enforced:", str(e).splitlines()[0])
finally:
    db.close()

# plan -> execute (now allowed; confirmatory since prediction predates result)
client.get(f"/cycle/{cid}/node/plan")
submit(cid, "plan", {"approach": "a", "units": "u1\nu2", "parent": pred["id"]})
plan = store.list_items(cid, "Plan")[0]["id"]

client.get(f"/cycle/{cid}/node/execute")
client.post(f"/cycle/{cid}/node/execute/submit", data=MultiDict(
    [("result", "r2"), ("parent", plan), ("parent", pred["id"])]))
res = store.list_items(cid, "Result")[-1]
assert res["extra"]["result_mode"] == "confirmatory", res["extra"]
print("result mode:", res["extra"]["result_mode"])

# QC sendback then pass
client.get(f"/cycle/{cid}/node/qc")
client.post(f"/cycle/{cid}/node/qc/submit", data={
    "result_id": res["id"], "classification": "defect",
    "decision": "sendback", "target_node": "plan"})
assert store.sendback_count(cid, res["id"]) == 1
client.post(f"/cycle/{cid}/node/qc/submit", data={
    "result_id": res["id"], "classification": "discovery",
    "decision": "pass", "verdict_notes": "ok"})
vr = store.list_items(cid, "VerifiedResult")[0]
assert vr["parent_ids"] == [res["id"]]
print("QC: 1 sendback then pass ->", vr["id"])

# return belt: new question from the verified result
client.get(f"/cycle/{cid}/node/pose")
submit(cid, "pose", {"question": "q2?", "parent": vr["id"]})
evs = [e for e in store.list_events(cid) if e["event_type"] == "return_belt"]
assert evs, "return belt event should be logged"
print("return belt closed:", evs[0]["item_id"])

# paper fragment
client.get(f"/cycle/{cid}/node/paper")
submit(cid, "paper", {"text": "fragment", "parent": vr["id"]})

# chat logging
client.post(f"/cycle/{cid}/node/pose/chat",
            data={"who": "llm", "message": "pasted reply"})
assert store.chat_log(cid, "pose"), "chat must be logged"

# dwell + export
dwell = store.dwell_by_node(cid)
assert dwell, "dwell should be recorded"
print("dwell nodes:", list(dwell.keys()))

exp = client.get(f"/cycle/{cid}/export.json")
data = json.loads(exp.data)
assert data["cycle"]["id"] == cid
assert len(data["items"]) >= 8
print("export ok: %d items, %d events" % (len(data["items"]), len(data["events"])))

# every page renders
for path in ["/", f"/cycle/{cid}", f"/cycle/{cid}/log",
             f"/cycle/{cid}/item/{res['id']}"]:
    assert client.get(path).status_code == 200, path
for n in ["collect","process","pose","predict","plan","execute","qc","paper"]:
    assert client.get(f"/cycle/{cid}/node/{n}").status_code == 200, n
print("all pages render 200")
print("\nALL CHECKS PASSED")
