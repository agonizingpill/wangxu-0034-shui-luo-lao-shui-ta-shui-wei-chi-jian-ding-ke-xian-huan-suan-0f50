"""Extend the tape smoke test: late pass, conflict withdrawal and reopen."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.environ.get("SMOKE_EXTRA_PATH"):
    sys.path.insert(0, os.environ["SMOKE_EXTRA_PATH"])

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402

client = TestClient(main.app)


def token(name):
    response = client.post("/auth/login", json={"username": name, "password": "pw-" + name})
    assert response.status_code == 200, response.text
    return {"Authorization": "Bearer " + response.json()["access_token"]}


admin = token("admin2")
opa = token("op_a")
opb = token("op_b")

first = client.post("/paper-tapes/ROLL-1/solve", headers=admin)
assert first.status_code == 409, first.text  # already solved, no changes yet
print("second solve without change:", first.status_code, first.json()["detail"])

# A late pass from a third reader arrives after the roll was solved.
late = client.post("/paper-tapes/ROLL-1/passes", headers=token("viewer2"), json={"pass_ref": "PASS-LATE"})
print("register late pass:", late.status_code)
if late.status_code == 403:
    print("viewer cannot transcribe; use an operator instead")
    late = client.post("/paper-tapes/ROLL-1/passes", headers=opa, json={"pass_ref": "PASS-LATE"})
    late_reader = opa
else:
    late_reader = token("viewer2")
assert late.status_code == 201, late.text

# The late reader claims stroke 3 is 250.0, which contradicts both earlier passes
# (they said 248.0) — that is a same-stroke conflict.
client.post(
    "/paper-tapes/ROLL-1/passes/PASS-LATE/entries/3/candidates",
    headers=late_reader, json={"tick": 250.0, "confidence": 0.97},
)
client.post(
    "/paper-tapes/ROLL-1/passes/PASS-LATE/entries/4/candidates",
    headers=late_reader, json={"tick": 248.5, "confidence": 0.9},
)
client.post(
    "/paper-tapes/ROLL-1/passes/PASS-LATE/entries/5/candidates",
    headers=late_reader, json={"tick": 249.0, "confidence": 0.9},
)
sync = client.post("/paper-tapes/ROLL-1/passes/PASS-LATE/sync", headers=late_reader)
assert sync.status_code == 200, sync.text

status_after = client.get("/paper-tapes/ROLL-1", headers=admin).json()["roll"]["status"]
print("roll status after late candidates:", status_after)

withdrawn = client.post("/paper-tapes/ROLL-1/solve", headers=admin)
print("solve after late pass:", withdrawn.status_code)
body = withdrawn.json()
print(json.dumps({"status": body["status"], "detail": body["detail"], "report": body["report"]},
                 ensure_ascii=False, indent=2, default=str)[:1200])

report = client.get("/paper-tapes/ROLL-1", headers=admin).json()
print("current resolutions:", len(report["resolutions"]), "withdrawn rows:", len(report["withdrawn"]))

# Raw strokes are untouched.
print("raw strokes:", [entry["handwriting"] for entry in report["entries"]])

reopened = client.post("/paper-tapes/ROLL-1/reopen", headers=admin)
print("reopen:", reopened.status_code, reopened.json()["status"] if reopened.status_code == 200 else reopened.text)
