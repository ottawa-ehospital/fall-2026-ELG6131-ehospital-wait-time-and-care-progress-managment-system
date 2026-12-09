"""
Offline tests for the care agent: eHospital is faked (conftest.py fails any
real call). See the root README for the command.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.environ.setdefault("JWT_SECRET", "x" * 40)  # the scheduler's data layer checks it at import

import agent  # noqa: E402

NOW = datetime.now(timezone.utc)
FAMILY = {"id": 1, "fname": "Makayla", "lname": "Mcclure", "specialization": "General Medicine"}
OTHER_GP = {"id": 11, "fname": "Maria", "lname": "Rosales", "specialization": "General Medicine"}


def slot(doctor_id, hours_ahead):
    t = NOW + timedelta(hours=hours_ahead)
    return {"id": doctor_id * 1000 + hours_ahead, "doctor_id": doctor_id, "start_time": t.isoformat()}


@pytest.fixture
def world(monkeypatch, tmp_path):
    w = {"rows": [], "booked": [], "created": [], "appointments": [], "free": {1: [slot(1, 20)], 11: [slot(11, 3)]}}
    monkeypatch.setattr(agent, "STATE_FILE", str(tmp_path / "state.json"))
    monkeypatch.setattr(agent, "new_feedback", lambda after: [r for r in w["rows"] if r["feedback_id"] > after])
    monkeypatch.setattr(agent.db, "get_family_doctor", lambda pid: FAMILY)
    monkeypatch.setattr(agent.db, "get_doctors_by_specialty", lambda s: [FAMILY, OTHER_GP])
    monkeypatch.setattr(agent.db, "get_next_available_slots",
                        lambda ids, days_ahead: [s for d in ids for s in w["free"].get(d, [])])
    monkeypatch.setattr(agent.db, "find_matching_appointments", lambda pid, role: w["appointments"])

    def book(pid, sid):
        w["booked"].append((pid, sid))
        return {"appointment_id": 99, "doctor_id": sid // 1000}

    monkeypatch.setattr(agent.db, "book_slot", book)
    monkeypatch.setattr(agent.eh, "create", lambda table, row: w["created"].append((table, row)))
    monkeypatch.setattr(agent.db, "patient_email", lambda pid: None)  # email is tested in the scheduler
    return w


def urgent(fid, pid=7, session="chat-1", urgent_flag=True):
    return {"feedback_id": fid, "patientId": pid, "sessionId": session, "urgent": urgent_flag,
            "summary": "The patient reports **blurry vision** and **palpitations**."}


def test_books_the_family_doctor_once_per_chat_and_tells_both(world):
    state = {"last_feedback_id": 0, "handled": []}
    world["rows"] = [urgent(1), urgent(2), urgent(3, urgent_flag=False)]  # two urgent rows, one chat
    agent.run_once(state)
    assert world["booked"] == [(7, 1020)]  # family doctor, 20 h away (within 2 days)
    tables = [t for t, _ in world["created"]]
    assert tables == ["doctor_tasks", "message_doctor_to_pat"]
    task, msg = world["created"][0][1], world["created"][1][1]
    assert task["doctor_id"] == 1 and "URGENT" in task["description"] and task["status"] == "Pending"
    assert msg["patient_id"] == 7 and msg["is_urgent"] == 1 and "call 911 now" in msg["message"]
    assert state["last_feedback_id"] == 3


def test_non_urgent_and_other_chats(world):
    state = {"last_feedback_id": 0, "handled": []}
    world["rows"] = [urgent(1, urgent_flag=False), urgent(2, session="chat-2")]
    agent.run_once(state)
    assert len(world["booked"]) == 1  # only the urgent one
    agent.run_once(state)
    assert len(world["booked"]) == 1  # nothing new: already seen


def test_busy_family_doctor_falls_back_to_the_soonest_gp(world):
    world["free"][1] = [slot(1, 24 * 5)]  # family doctor only in 5 days
    world["rows"] = [urgent(1)]
    agent.run_once({"last_feedback_id": 0, "handled": []})
    assert world["booked"] == [(7, 11003)]


def test_slots_too_soon_to_reach_are_skipped(world):
    world["free"][1] = [{"id": 5, "doctor_id": 1, "start_time": (NOW + timedelta(minutes=20)).isoformat()}, slot(1, 30)]
    world["free"][11] = []  # only the family doctor, to test the 1-hour minimum
    world["rows"] = [urgent(1)]
    agent.run_once({"last_feedback_id": 0, "handled": []})
    assert world["booked"] == [(7, 1030)]


def test_an_appointment_within_two_days_is_kept_not_doubled(world):
    world["appointments"] = [{"appointment_time": (NOW + timedelta(hours=26)).isoformat(), "doctor_id": 1,
                              "doctors_registration": FAMILY}]
    world["rows"] = [urgent(1)]
    agent.run_once({"last_feedback_id": 0, "handled": []})
    assert not world["booked"]
    assert "please keep your appointment" in world["created"][1][1]["message"]


def test_a_failed_booking_is_retried_not_dropped(world, monkeypatch):
    calls = []

    def flaky(pid, sid):
        calls.append(sid)
        if len(calls) == 1:
            raise agent.eh.EHospitalError(500, "down")
        return {"appointment_id": 1, "doctor_id": 1}

    monkeypatch.setattr(agent.db, "book_slot", flaky)
    state = {"last_feedback_id": 0, "handled": []}
    world["rows"] = [urgent(1)]
    agent.run_once(state)
    assert state["last_feedback_id"] == 0 and state["handled"] == []  # not advanced
    agent.run_once(state)
    assert len(calls) == 2 and state["last_feedback_id"] == 1


def test_a_failed_message_keeps_the_booking(world, monkeypatch):
    def down(table, row):
        raise agent.eh.EHospitalError(500, "down")

    monkeypatch.setattr(agent.eh, "create", down)
    state = {"last_feedback_id": 0, "handled": []}
    world["rows"] = [urgent(1)]
    agent.run_once(state)
    assert world["booked"] and state["last_feedback_id"] == 1  # booked once, not retried


def test_no_slot_tells_the_patient_to_get_help_now_and_the_doctor_to_call(world):
    world["free"] = {}
    world["rows"] = [urgent(1)]
    agent.run_once({"last_feedback_id": 0, "handled": []})
    assert not world["booked"]
    (t1, task), (t2, msg) = world["created"]
    assert t1 == "doctor_tasks" and task["doctor_id"] == 1 and "call patient 7 today" in task["description"]
    assert t2 == "message_doctor_to_pat" and msg["message"].startswith(agent.db.CARE_MESSAGE_PREFIX)
    assert "call 911" in msg["message"] and "doctor's office right away" in msg["message"]


def test_patient_messages_carry_the_prefix_the_apps_show(world):
    world["rows"] = [urgent(1)]
    agent.run_once({"last_feedback_id": 0, "handled": []})
    assert world["created"][1][1]["message"].startswith(agent.db.CARE_MESSAGE_PREFIX)


# ── Bugs found in the 2026-10-02 live test ───────────────────────────────

def test_friday_evening_keeps_the_family_doctor_for_a_small_gain(world):
    # Family doctor Monday 9:30, another GP Monday 9:00: the 30 minutes isn't worth switching doctors
    world["free"] = {1: [slot(1, 64)], 11: [slot(11, 63)]}
    world["rows"] = [urgent(1)]
    agent.run_once({"last_feedback_id": 0, "handled": []})
    assert world["booked"] == [(7, 1064)]


def test_never_books_over_the_patients_own_appointment(world):
    clash = NOW + timedelta(hours=20)
    world["appointments"] = [{"appointment_time": (clash + timedelta(days=9)).isoformat(), "doctor_id": 5,
                              "doctors_registration": FAMILY}, {"appointment_time": clash.isoformat(), "doctor_id": 5,
                                                                "doctors_registration": FAMILY}]
    world["appointments"].sort(key=lambda a: a["appointment_time"])
    world["free"] = {1: [{"id": 1, "doctor_id": 1, "start_time": clash.isoformat()}, slot(1, 30)], 11: []}
    world["rows"] = [urgent(1)]
    agent.run_once({"last_feedback_id": 0, "handled": []})
    # The 20 h appointment already covers it (a new one wouldn't be a day sooner): nothing booked over it
    assert not world["booked"]


def test_a_monday_appointment_isnt_rebooked_on_friday(world):
    # The patient already has Monday 9:00; the soonest new slot is Monday 9:30
    world["appointments"] = [{"appointment_time": (NOW + timedelta(hours=64)).isoformat(), "doctor_id": 1,
                              "doctors_registration": FAMILY}]
    world["free"] = {1: [slot(1, 65)], 11: [slot(11, 65)]}
    world["rows"] = [urgent(1)]
    agent.run_once({"last_feedback_id": 0, "handled": []})
    assert not world["booked"] and "please keep your appointment" in world["created"][1][1]["message"]


def test_a_case_that_keeps_failing_stops_blocking_the_rest(world, monkeypatch):
    def refuse(pid, sid):
        raise agent.db.BookingError("You already have an appointment at that time.")
    monkeypatch.setattr(agent.db, "book_slot", refuse)
    state = {"last_feedback_id": 0, "handled": []}
    world["rows"] = [urgent(1), urgent(2, pid=8, session="other")]
    for _ in range(agent.MAX_ATTEMPTS):
        agent.run_once(state)
    # Gave up on patient 7 with the no-slot notices, then moved on to patient 8
    assert any("doctor's office right away" in row.get("message", "") for _, row in world["created"])
    assert state["last_feedback_id"] == 1 and "8:other" in state["attempts"]


def test_an_unexpected_error_is_retried_not_dropped(world, monkeypatch):
    # 2026-10-07: a raw network timeout escaped and the case stayed marked handled, never retried
    calls = []

    def flaky(pid, sid):
        calls.append(sid)
        if len(calls) == 1:
            raise TimeoutError("handshake timed out")
        return {"appointment_id": 1, "doctor_id": 1}

    monkeypatch.setattr(agent.db, "book_slot", flaky)
    state = {"last_feedback_id": 0, "handled": []}
    world["rows"] = [urgent(1)]
    agent.run_once(state)
    assert state["handled"] == [] and state["last_feedback_id"] == 0
    agent.run_once(state)
    assert len(calls) == 2 and state["last_feedback_id"] == 1


# ── Care-plan reminders ──────────────────────────────────────────────────
from datetime import date  # noqa: E402

TODAY = date(2026, 11, 20)


@pytest.fixture
def plans(monkeypatch):
    p = {"store": [], "sent": [], "booked_after": set()}

    def items(kind, patient_id=None, doctor_id=None, status=None, due_by=None):
        return [i for i in p["store"] if i["kind"] == kind and (status is None or i["status"] == status)
                and (due_by is None or (i["due"] and i["due"] <= due_by))]

    monkeypatch.setattr(agent.care_plan, "items", items)
    monkeypatch.setattr(agent.care_plan, "update_item", lambda item, **c: item.update(c) or item)
    monkeypatch.setattr(agent.db, "notify_patient",
                        lambda pid, did, text, subject="", urgent=False: p["sent"].append((pid, subject, text)))
    monkeypatch.setattr(agent.db, "get_doctor_by_id", lambda i: FAMILY)
    monkeypatch.setattr(agent.db, "clinic_today", lambda: TODAY)
    monkeypatch.setattr(agent.db, "has_appointment_after", lambda pid, did, after: pid in p["booked_after"])
    return p


def item(i, kind, pid, due, **f):
    return {"id": i, "kind": kind, "patient_id": pid, "doctorId": 1, "due": due, "status": "open", **f}


def test_a_due_task_is_reminded_once(plans):
    plans["store"] += [item(1, "task", 7, TODAY, text="Walk daily"), item(2, "task", 7, TODAY + timedelta(days=3), text="Later")]
    agent.run_reminders()
    agent.run_reminders()
    assert [(pid, s) for pid, s, _ in plans["sent"]] == [(7, "Task reminder")] and "Walk daily" in plans["sent"][0][2]


def test_a_booked_follow_up_is_closed_and_an_unbooked_one_reminded(plans):
    after = "2026-11-17T23:59:00+00:00"
    plans["store"] += [item(1, "follow_up", 7, TODAY, after=after), item(2, "follow_up", 8, TODAY, after=after),
                       item(3, "follow_up", 9, TODAY + timedelta(days=5), after=after)]
    plans["booked_after"].add(7)
    agent.run_reminders()
    assert plans["store"][0]["status"] == "done"  # patient 7 booked: nothing sent
    assert [(pid, s) for pid, s, _ in plans["sent"]] == [(8, "Follow-up reminder")]  # 9 isn't due yet
    assert "book my follow-up" in plans["sent"][0][2]


def test_a_questionnaire_is_sent_on_its_day_only(plans):
    plans["store"] += [item(1, "questionnaire", 7, TODAY, notified=False),
                       item(2, "questionnaire", 8, TODAY + timedelta(days=2), notified=False),
                       item(3, "questionnaire", 9, TODAY - timedelta(days=1), notified=True)]
    agent.run_reminders()
    assert [(pid, s) for pid, s, _ in plans["sent"]] == [(7, "A follow-up questionnaire from your doctor")]
    assert "patient ID (7)" in plans["sent"][0][2] and plans["store"][0]["notified"] is True
