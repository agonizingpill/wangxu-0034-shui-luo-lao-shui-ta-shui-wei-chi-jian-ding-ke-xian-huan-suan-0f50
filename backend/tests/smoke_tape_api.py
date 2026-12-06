"""End-to-end exercise of the paper-tape API against a throwaway database."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.environ.get("SMOKE_EXTRA_PATH"):
    sys.path.insert(0, os.environ["SMOKE_EXTRA_PATH"])

from fastapi.testclient import TestClient  # noqa: E402
from psycopg.types.json import Jsonb  # noqa: E402

from core.bootstrap import migrate  # noqa: E402
from domain.calibration_jobs import run_model  # noqa: E402
from core.db import transaction  # noqa: E402
from core.passwords import encode_password  # noqa: E402
import main  # noqa: E402

migrate()
with transaction() as conn:
    for name in ("admin2", "op_a", "op_b", "viewer2"):
        conn.execute(
            "INSERT INTO users(username,password,role) VALUES (%s,%s,%s) "
            "ON CONFLICT(username) DO UPDATE SET password=excluded.password",
            (name, encode_password("pw-" + name), "admin" if name == "admin2" else "operator"),
        )

client = TestClient(main.app)


def token(name, password=None):
    response = client.post("/auth/login", json={"username": name, "password": password or "pw-" + name})
    assert response.status_code == 200, response.text
    return {"Authorization": "Bearer " + response.json()["access_token"]}


admin = token("admin2")
opa = token("op_a")
opb = token("op_b")

# Establish an exchange for SHG-A on the demo tower so the tape has its curve.
with transaction() as conn:
    job = conn.execute(
        "INSERT INTO jobs(kind,payload,status) VALUES ('calibrate_level_scale',%s,'queued') RETURNING id",
        (Jsonb({"gauge": "SHG-A"}),),
    ).fetchone()
    result = run_model(conn, "SHG-A")
    conn.execute("UPDATE jobs SET status='succeeded', result=%s WHERE id=%s", (Jsonb(result), job["id"]))
    conn.execute(
        "UPDATE gauge_strips SET status='active' WHERE code='SHG-A'"
    )
    conn.execute(
        "INSERT INTO gauge_exchanges(tower,previous_gauge,gauge,calibration_job,seal_ref,installed_by) "
        "VALUES ('SHG-T01',NULL,'SHG-A',%s,'SEAL-1','admin2')",
        (job["id"],),
    )
    job_id = job["id"]

roll = client.post(
    "/towers/SHG-T01/paper-tapes",
    headers=admin,
    json={"code": "ROLL-1", "tower": "SHG-T01", "gauge": "SHG-A", "calibration_job": job_id, "note": "班后旧纸带"},
)
assert roll.status_code == 201, roll.text

base_ticks = [247.0, 247.5, 248.0, 248.5, 249.0]
for index, tick in enumerate(base_ticks, start=1):
    response = client.post(
        "/paper-tapes/ROLL-1/entries",
        headers=admin,
        json={"seq": index, "observed_at": f"2026-12-06T08:0{index}:00+08:00", "handwriting": f"{tick}?"},
    )
    assert response.status_code == 201, response.text

for who, ref in ((opa, "PASS-A"), (opb, "PASS-B")):
    response = client.post("/paper-tapes/ROLL-1/passes", headers=who, json={"pass_ref": ref})
    assert response.status_code == 201, response.text

# Both readers agree on the main tick for the first three strokes; pass B adds
# a short, sharper reading on stroke 4, and a late, still later stroke 5 only
# from pass A.
for seq, tick in zip((1, 2, 3), (247.0, 247.5, 248.0)):
    for who, ref in ((opa, "PASS-A"), (opb, "PASS-B")):
        client.post(
            f"/paper-tapes/ROLL-1/passes/{ref}/entries/{seq}/candidates",
            headers=who, json={"tick": tick, "confidence": 0.9},
        )
for tick, conf in ((248.5, 0.95), (253.0, 0.99)):
    client.post(
        "/paper-tapes/ROLL-1/passes/PASS-B/entries/4/candidates",
        headers=opb, json={"tick": tick, "confidence": conf},
    )
client.post(
    "/paper-tapes/ROLL-1/passes/PASS-A/entries/4/candidates",
    headers=opa, json={"tick": 248.5, "confidence": 0.6},
)
client.post(
    "/paper-tapes/ROLL-1/passes/PASS-A/entries/5/candidates",
    headers=opa, json={"tick": 249.0, "confidence": 0.9},
)
client.post(
    "/paper-tapes/ROLL-1/passes/PASS-B/entries/5/candidates",
    headers=opb, json={"tick": 249.0, "confidence": 0.8},
)

for who, ref in ((opa, "PASS-A"), (opb, "PASS-B")):
    response = client.post(f"/paper-tapes/ROLL-1/passes/{ref}/sync", headers=who)
    assert response.status_code == 200, response.text

solved = client.post("/paper-tapes/ROLL-1/solve", headers=admin)
print("SOLVE", solved.status_code)
print(json.dumps(solved.json(), ensure_ascii=False, indent=2, default=str))
report = client.get("/paper-tapes/ROLL-1", headers=admin)
print("REPORT", report.status_code, len(report.json()["resolutions"]))
