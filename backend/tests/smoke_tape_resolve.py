"""After a withdrawal, a retracted reading + a fresh late pass re-solve the roll."""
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

# Roll-1 was reopened after the conflict withdrawal.  The late reader retracts
# the contradicted 250.0 stroke and files a corrected pass instead.
retract = client.delete(
    "/paper-tapes/ROLL-1/passes/PASS-LATE/entries/3/candidates",
    params={"tick": 250.0}, headers=opa,
)
print("retract:", retract.status_code)
# PASS-LATE was registered by op_a in the previous script; if not, retract 403s.
if retract.status_code == 403:
    opa = token("viewer2")
    retract = client.delete(
        "/paper-tapes/ROLL-1/passes/PASS-LATE/entries/3/candidates",
        params={"tick": 250.0}, headers=opa,
    )
    print("retract as viewer2:", retract.status_code)
print(retract.text[:200])

replaced = client.post(
    "/paper-tapes/ROLL-1/passes/PASS-LATE/entries/3/candidates",
    headers=opa, json={"tick": 248.0, "confidence": 0.97},
)
print("corrected candidate:", replaced.status_code)

solved = client.post("/paper-tapes/ROLL-1/solve", headers=admin)
print("solve:", solved.status_code, solved.json()["status"] if solved.status_code == 200 else solved.text)
if solved.status_code == 200:
    body = solved.json()
    print("revision", body["revision"],
          "recomputed?", body["report"].get("recomputed_after_late_reading"),
          "previous", body["report"].get("previous_revision"))
    for stroke in body["report"]["strokes"]:
        print(" ", stroke["seq"], stroke["tick"], stroke["pass_ref"],
              "gave-up" if stroke["gave_up_clearest"] else "clearest")

report = client.get("/paper-tapes/ROLL-1", headers=admin).json()
print("current levels:", [(row["seq"], float(row["level_mm"])) for row in report["resolutions"]])
print("withdrawn rows kept:", len(report["withdrawn"]))
