"""
Tests for the eHospital data layer (ehospital_db.py). The API is replaced
with fakes (see conftest.py), so nothing reaches the shared database.
"""
import json
from datetime import datetime, timedelta, timezone

import bcrypt
import pytest

import ehospital_db as db

TZ = db.CLINIC_TZ
NOW = datetime.now(timezone.utc)
# A Tuesday two weeks out, 10:00 clinic time
_d = (NOW + timedelta(days=14)).astimezone(TZ).date()
TUE = _d + timedelta(days=(1 - _d.weekday()) % 7)
TEN = datetime.combine(TUE, datetime.min.time(), TZ).replace(hour=10)


def test_slot_ids_round_trip_and_reject_non_clinic_times():
    sid = db.slot_id(7, TEN)
    assert db._decode_slot(sid) == (7, TEN.astimezone(timezone.utc))
    saturday = TEN + timedelta(days=4)
    assert db._decode_slot(db.slot_id(7, saturday)) is None          # weekend
    assert db._decode_slot(db.slot_id(7, TEN.replace(hour=8))) is None  # before opening
    assert db._decode_slot(db.slot_id(7, TEN.replace(hour=17))) is None  # at closing
    assert db._decode_slot("not a number") is None


def test_clinic_slots_cover_weekday_hours_only():
    start = datetime.combine(TUE, datetime.min.time(), TZ)
    slots = db._clinic_slots(start, start + timedelta(days=7))
    assert len(slots) == 5 * 16  # five weekdays, 9:00-17:00 in half hours
    local = [s.astimezone(TZ) for s in slots]
    assert local[0].hour == 9 and local[-1].strftime("%H:%M") == "16:30" and all(t.weekday() < 5 for t in local)


def _fake_booked(monkeypatch, appts):
    # appts: (doctor_id, local datetime, patient name)
    monkeypatch.setattr(db.eh, "select", lambda sql, **p: [
        {"doctor_id": d, "datetime": t.astimezone(timezone.utc).isoformat(), "patient": n} for d, t, n in appts])


def test_booked_and_overlapping_times_are_not_offered(monkeypatch):
    # Another team's 10:15 appointment overlaps both 10:00 and 10:30
    _fake_booked(monkeypatch, [(7, TEN, "A B"), (7, TEN.replace(hour=11, minute=15), "C D")])
    day = datetime.combine(TUE, datetime.min.time(), TZ)
    slots = db.get_next_available_slots([7, 8], start_iso=day.isoformat(), end_iso=(day + timedelta(days=1)).isoformat())
    free7 = {datetime.fromisoformat(s["start_time"]).astimezone(TZ).strftime("%H:%M") for s in slots if s["doctor_id"] == 7}
    assert "10:00" not in free7 and "11:00" not in free7 and "11:30" not in free7 and "10:30" in free7
    assert sum(1 for s in slots if s["doctor_id"] == 8) == 16  # the other doctor is untouched


def test_slots_never_past_or_beyond_the_booking_window(monkeypatch):
    _fake_booked(monkeypatch, [])
    far = NOW + timedelta(days=db.BOOKING_DAYS + 10)
    assert db.get_next_available_slots([7], start_iso=far.isoformat(), end_iso=(far + timedelta(days=3)).isoformat()) == []
    past = NOW - timedelta(days=3)
    slots = db.get_next_available_slots([7], start_iso=past.isoformat(), end_iso=NOW.isoformat())
    assert slots == []


def test_booking_refuses_taken_and_past_slots(monkeypatch):
    monkeypatch.setattr(db, "get_segment", lambda sid: {"id": sid, "doctor_id": 7, "start_time": TEN.isoformat(), "status": 1})
    with pytest.raises(db.BookingError, match="just taken"):
        db.book_slot(11, 1)
    past = NOW - timedelta(hours=1)
    monkeypatch.setattr(db, "get_segment", lambda sid: {"id": sid, "doctor_id": 7, "start_time": past.isoformat(), "status": 0})
    with pytest.raises(db.BookingError, match="already passed"):
        db.book_slot(11, 1)


def test_booking_inserts_a_scheduled_appointment(monkeypatch):
    monkeypatch.setattr(db, "get_segment", lambda sid: {"id": sid, "doctor_id": 7, "start_time": TEN.isoformat(), "status": 0})
    monkeypatch.setattr(db.eh, "select", lambda sql, **p: [])  # the patient has nothing at that time
    created = []
    monkeypatch.setattr(db.eh, "create", lambda t, row: created.append((t, row)) or {"appointment_id": 5, **row})
    appt = db.book_slot(11, 1)
    assert created == [("appointments", {"patient_id": 11, "doctor_id": 7, "datetime": db.eh.to_db(TEN), "status": "Scheduled"})]
    assert appt["appointment_id"] == 5 and appt["doctor_id"] == 7


def test_cancel_only_scheduled_appointments(monkeypatch):
    rows = {1: {"status": "Scheduled", "doctor_id": 3, "patient_id": 9, "datetime": "2030-01-07T14:30:00.000Z"},
            2: {"status": "Completed"}}
    updates, created = [], []
    monkeypatch.setattr(db.eh, "get_row", lambda t, i: rows.get(i))
    monkeypatch.setattr(db.eh, "update", lambda t, i, d: updates.append((i, d)))
    monkeypatch.setattr(db.eh, "create", lambda t, row: created.append((t, row)))
    monkeypatch.setattr(db, "get_doctor_by_id", lambda i: {"fname": "Ana", "lname": "Lee"})
    monkeypatch.setattr(db, "patient_email", lambda pid: None)
    assert db.cancel_appointment(1, by_doctor=True) == (True, None)
    # eHospital's CHECK constraint allows only Scheduled / Completed / Cancelled
    assert updates == [(1, {"status": "Cancelled"})]
    (table, msg), = created
    assert table == "message_doctor_to_pat" and msg["patient_id"] == 9
    assert msg["message"].startswith(db.CARE_MESSAGE_PREFIX) and "cancelled by the clinic" in msg["message"]
    assert db.cancel_appointment(2) == (None, "CANCEL_APPOINTMENT_NOT_FOUND")
    assert db.cancel_appointment(3) == (None, "CANCEL_APPOINTMENT_NOT_FOUND")


def test_patient_cancel_sends_no_clinic_message(monkeypatch):
    monkeypatch.setattr(db.eh, "get_row", lambda t, i: {"status": "Scheduled", "doctor_id": 3, "patient_id": 9,
                                                         "datetime": "2030-01-07T14:30:00.000Z"})
    monkeypatch.setattr(db.eh, "update", lambda t, i, d: None)
    created = []
    monkeypatch.setattr(db.eh, "create", lambda t, row: created.append(t))
    assert db.cancel_appointment(1) == (True, None) and not created


def test_appointment_rows_map_to_the_chat_shape():
    a = db._appointment({"appointment_id": 1, "patient_id": 2, "doctor_id": 3, "datetime": "2030-01-07T14:30:00.000Z",
                         "status": "Cancelled", "doctor_name": "Dr. Robert Thomas II", "specialty": "Neurology",
                         "patient_name": "Jane Doe"})
    assert a["status"] == -1
    assert a["doctors_registration"] == {"id": 3, "fname": "Robert", "lname": "Thomas II", "specialization": "Neurology"}


def _account(monkeypatch, username, role, status, password="DemoPass2026!"):
    hashed = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()
    monkeypatch.setattr(db, "_account", lambda e: {"user_id": 1, "username": username, "password_hash": hashed,
                                                    "role": role, "status": status})
    monkeypatch.setattr(db, "get_user_by_uuid_and_role", lambda u, r: {"id": 4, "fname": "A", "lname": "B"})


def test_only_this_apps_active_accounts_log_in(monkeypatch):
    _account(monkeypatch, "cdss-patient-4", "patient", "active")
    data, err = db.login_user("a@b.c", "DemoPass2026!")
    assert err is None and data["user"]["id"] == 4 and data["user"]["role"] == "patient"
    assert db.login_user("a@b.c", "wrong password")[1] == "Invalid credentials"

    _account(monkeypatch, "ccook", "patient", "active")  # another team's account
    assert db.login_user("a@b.c", "DemoPass2026!")[1] == "Invalid credentials"
    _account(monkeypatch, "cdss-doctor-4", "patient", "active")  # role doesn't match the username
    assert db.login_user("a@b.c", "DemoPass2026!")[1] == "Invalid credentials"
    _account(monkeypatch, "cdss-doctor-4", "doctor", "inactive")  # awaiting verification
    assert "verify" in db.login_user("a@b.c", "DemoPass2026!")[1]


def test_feedback_is_stored_as_tagged_json(monkeypatch):
    created = []
    monkeypatch.setattr(db.eh, "create", lambda t, row: created.append(row))
    db.save_feedback(11, "dizzy", "The patient reports **dizziness**.", "symptom", None, "s1")
    row = created[0]
    assert row["feedback_message"].startswith(db._FEEDBACK_PREFIX)
    body = json.loads(row["feedback_message"])
    assert body["patientId"] == 11 and body["sessionId"] == "s1" and body["isSevere"] is None
    assert row["alert_required"] == 1  # not assessed still needs a human look

    monkeypatch.setattr(db.eh, "select", lambda sql, **p: [
        {"feedback_message": row["feedback_message"], "created_time": "2026-10-01T10:00:00.000Z"},
        {"feedback_message": "{not json", "created_time": "2026-10-01T09:00:00.000Z"}])
    assert db.get_session_feedback(11, "s1") == [{"original_message": "dizzy", "is_severe": None}]
    assert db.get_session_feedback(11, "other") == []


def test_care_messages_are_taken_once_and_marked_read(monkeypatch):
    monkeypatch.setattr(db.eh, "select", lambda sql, **p: [{"message_id": 4, "message": db.CARE_MESSAGE_PREFIX + "Booked."}])
    updates = []
    monkeypatch.setattr(db.eh, "update", lambda t, i, d: updates.append((t, i, d["status"])))
    assert db.take_care_messages(7) == [db.CARE_MESSAGE_PREFIX + "Booked."]
    assert updates == [("message_doctor_to_pat", 4, "read")]


def test_schedule_leaves_out_free_slots_that_have_passed(monkeypatch):
    monkeypatch.setattr(db, "_booked", lambda ids, s, e: [])
    start = NOW - timedelta(days=3)
    slots = db.get_doctor_schedule(7, start, NOW + timedelta(days=3))
    assert slots and all(datetime.fromisoformat(s["start_time"]) >= NOW for s in slots)


def test_network_failures_become_ehospital_errors(monkeypatch):
    import httpx

    class Down:
        def request(self, *a, **k):
            raise httpx.ConnectTimeout("_ssl.c:1064: The handshake operation timed out")

    monkeypatch.setattr(db.eh, "_client", Down())
    # A raw httpx error used to escape: a 500 in the apps, a dropped case in the care agent
    with pytest.raises(db.EHospitalError) as e:
        db.eh.select("SELECT 1")
    assert e.value.status == 503


def test_a_missing_database_address_is_a_clear_error(monkeypatch):
    # The address lives only in .env (it isn't in the public repository)
    monkeypatch.setattr(db.eh, "API_URL", "")
    with pytest.raises(db.EHospitalError) as e:
        db.eh.select("SELECT 1")
    assert e.value.status == 503 and "EHOSPITAL_API_URL" in e.value.detail
