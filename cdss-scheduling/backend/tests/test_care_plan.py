"""care_plan.py storage and the doctor's-patient lookups, with eHospital faked."""
import json
from datetime import date, datetime, timezone

import care_plan
import ehospital_db as db


def test_items_round_trip_through_outcome_measures(monkeypatch):
    rows = []
    monkeypatch.setattr(care_plan.eh, "create", lambda t, row: rows.append({"measure_id": len(rows) + 1, **row}) or rows[-1])
    item_id = care_plan.add_item(21, 1, "task", date(2026, 11, 30), text="Walk daily")
    row = rows[0]
    assert item_id == 1 and row["assessment_date"] == "2026-11-30" and row["patient_id"] == 21
    assert row["notes"].startswith('{"source": "ehospital-project", "kind": "task"')

    queries = []
    def select(sql, **p):
        queries.append((sql, p))
        return [rows[0], {"measure_id": 9, "patient_id": 21, "assessment_date": None, "notes": "not json"}]
    monkeypatch.setattr(care_plan.eh, "select", select)
    (t,) = care_plan.items("task", patient_id=21, status="open")
    assert t["id"] == 1 and t["text"] == "Walk daily" and t["due"] == date(2026, 11, 30) and t["doctorId"] == 1
    assert queries[0][1]["p"] == '{"source": "ehospital-project", "kind": "task"%' and queries[0][1]["pid"] == 21
    assert care_plan.items("task", status="done") == []

    saved = []
    monkeypatch.setattr(care_plan.eh, "update", lambda tbl, i, d: saved.append((tbl, i, json.loads(d["notes"]))))
    care_plan.update_item(t, status="done")
    (tbl, i, body), = saved
    assert tbl == "patients_outcome_measure" and i == 1 and body["status"] == "done" and "id" not in body


def test_find_doctor_patients_matches_every_word(monkeypatch):
    monkeypatch.setattr(db.eh, "select", lambda sql, **p: [
        {"patient_id": 1, "name": "Mrs. Amber Fox DDS"}, {"patient_id": 2, "name": "Amber Lee"}, {"patient_id": 3, "name": "Tom Fox"}])
    assert [p["id"] for p in db.find_doctor_patients(1, "Amber Fox")] == [1]
    assert [p["id"] for p in db.find_doctor_patients(1, "amber")] == [1, 2]
    assert [p["id"] for p in db.find_doctor_patients(1, "Fox's")] == [1, 3]
    assert db.find_doctor_patients(1, "") == []


def test_reference_appointment_prefers_the_next_one(monkeypatch):
    past, nxt, later = "2026-01-05T14:00:00.000Z", "2099-01-05T14:00:00.000Z", "2099-02-05T14:00:00.000Z"
    monkeypatch.setattr(db.eh, "select", lambda sql, **p: [{"datetime": past}, {"datetime": nxt}, {"datetime": later}])
    assert db.reference_appointment(1, 1) == datetime(2099, 1, 5, 14, tzinfo=timezone.utc)
    monkeypatch.setattr(db.eh, "select", lambda sql, **p: [{"datetime": past}])
    assert db.reference_appointment(1, 1) == datetime(2026, 1, 5, 14, tzinfo=timezone.utc)
