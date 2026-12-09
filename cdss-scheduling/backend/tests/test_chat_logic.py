"""
Tests for the chat logic. Database and LLM calls are replaced with fakes, so
these run offline (see the root README for the command).

They cover the bugs found in the 2026-09-25 review: every assertion here is a
behaviour that was once broken.
"""
import os
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import chatbot_services as cs  # noqa: E402
import specialties as sp  # noqa: E402
from ehospital_db import BookingError, slot_matches_time_with_tz  # noqa: E402

TZ = ZoneInfo("America/Toronto")
FAM = {"id": 1, "fname": "Amara", "lname": "Okafor", "specialization": sp.FAMILY_MEDICINE}
DERM = {"id": 6, "fname": "Marcus", "lname": "Chen", "specialization": "Dermatology"}
NEUROS = [{"id": 7, "fname": "Katie", "lname": "Miller", "specialization": "Neurology"},
          {"id": 8, "fname": "Ben", "lname": "Walker", "specialization": "Neurology"}]
PATIENT = {"id": 11, "role": "patient", "timezone": "America/Toronto"}
DOCTOR = {"id": 1, "role": "doctor", "timezone": "America/Toronto"}
TODAY = datetime.now(TZ).date()
NEXT_MON = TODAY + timedelta(days=(7 - TODAY.weekday()))


def ctx(msg="x", **extra):
    base = {"session_id": "s1", "timezone": "America/Toronto", "user_message": msg, "slot_mapping": {1: 42, 2: 43}}
    base.update(extra)
    return base


# Weekdays for 3 weeks from tomorrow, 09:00-16:30 every 30 min, one doctor per call
def _all_slots(doctor_id):
    out = []
    for d in range(1, 22):
        day = TODAY + timedelta(days=d)
        if day.weekday() < 5:
            for h in range(9, 17):
                for m in (0, 30):
                    t = datetime(day.year, day.month, day.day, h, m, tzinfo=TZ)
                    out.append({"id": len(out) + 100, "doctor_id": doctor_id, "start_time": t.isoformat()})
    return out


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    from dateutil.parser import parse
    state = {"booked": [], "cancelled": [], "mapping": None, "availability": [], "events": []}

    def fake_slots(doctor_ids, start_iso, end_iso, time_pref=None, user_tz=None, days_ahead=7):
        s, e = parse(start_iso), parse(end_iso)
        return [x for d in doctor_ids for x in _all_slots(d)
                if s <= parse(x["start_time"]) < e and slot_matches_time_with_tz(parse(x["start_time"]), time_pref, user_tz)]

    def fake_book(pid, sid, desc=""):
        state["booked"].append(sid)
        return {"appointment_id": 9, "doctor_id": 1,
                "appointment_time": datetime.combine(NEXT_MON, datetime.min.time(), TZ).replace(hour=10).isoformat()}

    monkeypatch.setattr(cs, "get_next_available_slots", fake_slots)
    monkeypatch.setattr(cs, "get_family_doctor", lambda pid: FAM)
    monkeypatch.setattr(cs, "get_doctors_by_specialty", lambda s: {"Dermatology": [DERM], "Neurology": NEUROS}.get(s, []))
    monkeypatch.setattr(cs, "get_doctor_by_id", lambda i: {1: FAM, 6: DERM}[i])
    monkeypatch.setattr(cs, "save_slot_mapping", lambda **k: state.__setitem__("mapping", k["mapping"]))
    monkeypatch.setattr(cs, "book_slot", fake_book)
    monkeypatch.setattr(cs, "cancel_appointment",
                        lambda aid, by_doctor=False: (state["cancelled"].append((aid, by_doctor)) or True, None))
    future = datetime.combine(NEXT_MON, datetime.min.time(), TZ).replace(hour=9)
    monkeypatch.setattr(cs, "get_segment", lambda sid: {"id": sid, "doctor_id": 1, "start_time": future.isoformat(), "status": 0})
    return state


def book(args, msg="x", **extra):
    return cs.handle_book_appointment(args, PATIENT, ctx(msg, **extra))


def dispatch(action, args=None, msg="x", user=PATIENT, **extra):
    return cs.handle_action_dispatch({"action": action, "arguments": args or {}}, user, ctx(msg, **extra))


# ── specialties ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,expected", [
    ("cardiologist", "Cardiology"), ("heart doctor", "Cardiology"), ("pediatrician", "Pediatrics"),
    ("my family doctor", "General Medicine"), ("GP", "General Medicine"), ("entire body", None),
    ("kidney doctor", None),  # "kid" matches whole words only
])
def test_normalize_specialty(raw, expected):
    assert sp.normalize_specialty(raw) == expected


@pytest.mark.parametrize("msg", [
    "I have chest pain right now", "I think I'm having a heart attack", "I'm short of breath",
    "I can’t breathe", "my face is drooping", "I want to end my life", "I took too many pills",
    "she passed out", "the worst headache of my life",
])
def test_red_flags_fire(msg):
    assert sp.has_red_flag(msg)


@pytest.mark.parametrize("msg", [
    "No chest pain, just a rash", "My dad had a stroke last year, I need neurology",
    "I had a seizure 2 years ago", "it's not urgent, the chest pain was last week",
    "book me a dermatologist",
])
def test_red_flags_do_not_fire(msg):
    assert not sp.has_red_flag(msg)


@pytest.mark.parametrize("msg,index,expected", [
    ("2", 2, True), ("option 2 please", 2, True), ("the second one", 2, True), ("two please", 2, True),
    ("the sixth one", 6, True), ("number six", 6, True),
    ("get me an appointment pls", 1, False), ("book me one", 1, False), ("what about Oct 2 instead", 2, False),
    ("anything at 2pm?", 2, False), ("in 3 weeks", 3, False), ("book me the first available", 1, False),
    ("I'd like a second opinion", 2, False), ("10:00 works", 1, False), ("slot 11", 1, False),
])
def test_slot_guard(msg, index, expected):
    assert sp.message_names_slot(msg, index) is expected


# ── confirmation ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("msg", ["yes", "Yes please, book it", "sure", "go ahead", "that's right", "sounds good", "ok"])
def test_plain_yes(msg):
    assert cs.confirmation_answer(msg) is True


@pytest.mark.parametrize("msg", ["no", "no thanks", "don't book it", "cancel", "wait"])
def test_plain_no_for_booking(msg):
    assert cs.confirmation_answer(msg) is False


@pytest.mark.parametrize("msg", ["Is that correct?", "ok, actually make it 3", "yes, 3 instead", "yes but on Friday",
                                 "sure, what about a cardiologist instead", "cancel my next appointment", "hmm", ""])
def test_not_a_plain_answer(msg):
    assert cs.confirmation_answer(msg) is None


def test_cancel_question_reads_cancel_as_yes():
    assert cs.confirmation_answer("yes, cancel it", question="cancel") is True
    assert cs.confirmation_answer("don't cancel", question="cancel") is False


# ── booking flow ─────────────────────────────────────────────────────────

def test_asks_kind_of_doctor_first():
    assert book({})["reply"] == sp.ASK_PROVIDER


def test_unsure_asks_body_area():
    assert book({"specialty": "unsure"})["reply"] == sp.ASK_BODY_AREA


def test_body_area_suggests_specialist_with_safety_net():
    r = book({"body_area": "skin"})
    assert "a Dermatology specialist" in r["reply"] and sp.SAFETY_NET in r["reply"]
    assert "When would you like" in r["reply"]


@pytest.mark.parametrize("area", ["urinary_reproductive", "mental_health", "breast", "lungs_breathing", "head",
                                  "eyes", "bones_joints_muscles"])  # no such specialists in eHospital
def test_first_line_areas_go_to_family_doctor(area):
    assert "starting with your family doctor" in book({"body_area": area})["reply"]


def test_dental_not_offered():
    assert book({"body_area": "dental"})["reply"] == sp.DENTAL_REPLY


def test_next_week_lists_days():
    r = book({"specialty": sp.FAMILY_MEDICINE, "preferred_date": NEXT_MON.isoformat(), "days_ahead": 7})
    assert "on these days" in r["reply"] and r["reply"].count("\n- ") == 5 and r["slots_reset"]


def test_specific_day_lists_times_and_saves_mapping(fakes):
    tue = NEXT_MON + timedelta(days=1)
    r = book({"specialty": sp.FAMILY_MEDICINE, "preferred_date": tue.isoformat()})
    assert "1. 09:00" in r["reply"] and len(r["available_slots"]) == 8 and fakes["mapping"]


def test_around_a_time_centres_on_it():
    tue = NEXT_MON + timedelta(days=1)
    r = book({"specialty": sp.FAMILY_MEDICINE, "preferred_date": tue.isoformat(), "preferred_time": "14:00"})
    assert "14:00" in r["reply"] and "1. 12:00" in r["reply"]


def test_earliest_with_todays_date_is_still_earliest():
    # The old prompt example sent preferred_date=today, which searched today only
    r = book({"specialty": sp.FAMILY_MEDICINE, "preferred_date": TODAY.isoformat(), "preferred_time": "any"})
    assert r["reply"].startswith("Earliest openings")


def test_past_date_is_called_out():
    r = book({"specialty": sp.FAMILY_MEDICINE, "preferred_date": (TODAY - timedelta(days=3)).isoformat()})
    assert "already passed" in r["reply"]


def test_beyond_schedule_says_how_far_it_goes():
    r = book({"specialty": sp.FAMILY_MEDICINE, "preferred_date": (TODAY + timedelta(days=40)).isoformat(), "days_ahead": 30})
    assert "open until" in r["reply"]


def test_vague_request_after_list_does_not_book(fakes):
    r = book({"slot_index": 1}, "get me an appointment pls")
    assert "Which slot" in r["reply"] and not fakes["booked"]


def test_picking_a_slot_asks_to_confirm(fakes):
    r = book({"slot_index": 2}, "2")
    assert "Shall I book it" in r["reply"] and r["pending_booking"]["segment_id"] == 43 and not fakes["booked"]


def test_past_slot_cannot_be_picked(monkeypatch):
    past = (datetime.now(TZ) - timedelta(hours=1)).isoformat()
    monkeypatch.setattr(cs, "get_segment", lambda sid: {"id": sid, "doctor_id": 1, "start_time": past, "status": 0})
    assert "already passed" in book({"slot_index": 1}, "1")["reply"]


def test_yes_books_no_does_not(fakes):
    pending = {"segment_id": 77}
    r = dispatch("general_chat", msg="yes", pending_booking=pending)
    # The patient learns their ID, for the feedback app after the visit
    assert "successfully booked" in r["reply"] and "Your patient ID is 11" in r["reply"]
    assert fakes["booked"] == [77]
    assert "haven't booked" in dispatch("general_chat", msg="no", pending_booking=pending)["reply"]
    assert fakes["booked"] == [77]


def test_voice_yes_needs_the_transcript_to_agree(fakes):
    pending = {"segment_id": 77}
    r = dispatch("general_chat", msg="yes", pending_booking=pending, input_mode="voice", transcript="hmm, maybe")
    assert not fakes["booked"] and "successfully booked" not in r["reply"]
    dispatch("general_chat", msg="yes", pending_booking=pending, input_mode="voice", transcript="Yes please.")
    assert fakes["booked"] == [77]


def test_booking_refusal_message_reaches_patient(monkeypatch):
    def refuse(*a):
        raise BookingError("You already have an appointment at that time. Please choose a different slot.")
    monkeypatch.setattr(cs, "book_slot", refuse)
    r = dispatch("general_chat", msg="yes", pending_booking={"segment_id": 77})
    assert "already have an appointment" in r["reply"]


# ── cancellation ─────────────────────────────────────────────────────────

APPTS = [
    {"appointment_id": 5, "patient_id": 21, "appointment_time": datetime.combine(NEXT_MON, datetime.min.time(), TZ).replace(hour=9).isoformat(),
     "status": 1, "doctors_registration": FAM, "patients_registration": {"fname": "Jane", "lname": "Doe"}},
    {"appointment_id": 6, "patient_id": 22, "appointment_time": datetime.combine(NEXT_MON, datetime.min.time(), TZ).replace(hour=9, minute=30).isoformat(),
     "status": 1, "doctors_registration": FAM, "patients_registration": {"fname": "John", "lname": "Roe"}},
    {"appointment_id": 7, "patient_id": 21, "appointment_time": datetime.combine(NEXT_MON + timedelta(days=7), datetime.min.time(), TZ).replace(hour=9).isoformat(),
     "status": 1, "doctors_registration": FAM, "patients_registration": {"fname": "Jane", "lname": "Doe"}},
]


@pytest.fixture
def appts(monkeypatch):
    def fake_find(user_id, role, target_date=None, user_tz=None):
        from dateutil.parser import parse
        return [a for a in APPTS if not target_date or parse(a["appointment_time"]).astimezone(user_tz).strftime("%Y-%m-%d") == target_date]
    monkeypatch.setattr(cs, "find_matching_appointments", fake_find)


def test_cancel_asks_to_confirm_first(fakes, appts):
    r = dispatch("cancel_appointment", {"target": "next"})
    assert "Shall I go ahead" in r["reply"] and r["pending_cancel"]["ids"] == [5] and not fakes["cancelled"]


def test_cancel_both_on_a_date_only_cancels_that_date(appts):
    r = dispatch("cancel_appointment", {"target": "all", "target_date": NEXT_MON.isoformat()})
    assert r["pending_cancel"]["ids"] == [5, 6]


def test_cancel_by_date_with_two_asks_which(appts):
    r = dispatch("cancel_appointment", {"target": "date", "target_date": NEXT_MON.isoformat()})
    assert "Which one" in r["reply"] and "pending_cancel" not in r


def test_cancel_preferred_date_is_used_as_the_date(appts):
    r = dispatch("cancel_appointment", {"preferred_date": (NEXT_MON + timedelta(days=7)).isoformat()})
    assert r["pending_cancel"]["ids"] == [7]


def test_cancel_time_is_normalised(appts):
    r = dispatch("cancel_appointment", {"target": "date", "target_date": NEXT_MON.isoformat(), "target_time": "9:30"})
    assert r["pending_cancel"]["ids"] == [6]


def test_doctor_can_name_the_patient(appts):
    r = dispatch("cancel_appointment", {"patient_name": "john roe"}, user=DOCTOR)
    assert r["pending_cancel"]["ids"] == [6] and "clinic cancelled it" in r["reply"]


def test_confirmed_cancel_reports_exactly(fakes, appts):
    pending = {"ids": [5, 6], "descriptions": ["a", "b"]}
    r = dispatch("general_chat", msg="yes", pending_cancel=pending)
    assert fakes["cancelled"] == [(5, False), (6, False)] and r["reply"].startswith("Cancelled:")


# ── reschedule ───────────────────────────────────────────────────────────

def test_reschedule_does_not_cancel_until_new_booking(fakes, appts):
    r = dispatch("reschedule_appointment", {"target": "next"})
    assert "stays booked" in r["reply"] and r["reschedule_of"]["appointment_id"] == 5 and not fakes["cancelled"]


def test_reschedule_continues_and_carries_the_old_appointment(fakes, appts):
    old = {"appointment_id": 5, "when": "Monday at 09:00", "specialty": sp.FAMILY_MEDICINE}
    r = dispatch("book_appointment", {"slot_index": 1}, msg="1", reschedule_of=old)
    assert r["pending_booking"]["replaces"] == old and not fakes["cancelled"]
    r = dispatch("general_chat", msg="yes", pending_booking=r["pending_booking"])
    assert "has moved from Monday at 09:00" in r["reply"] and fakes["cancelled"] == [(5, False)]


def test_moving_to_a_new_day_finds_the_existing_appointment(fakes, appts):
    # "Move my next appointment to <a day with another appointment>" used to pick the one ON that day
    r = dispatch("reschedule_appointment", {"target": "next", "preferred_date": (NEXT_MON + timedelta(days=7)).isoformat()})
    assert r["reschedule_of"]["appointment_id"] == 5


@pytest.fixture
def told(monkeypatch):
    out = []
    monkeypatch.setattr(cs, "notify_patient", lambda pid, did, text, subject="", urgent=False: out.append((pid, text)))
    return out


def test_doctor_moves_a_patients_appointment(fakes, appts, told):
    tue = NEXT_MON + timedelta(days=1)
    r = dispatch("reschedule_appointment", {"patient_name": "John Roe", "preferred_date": tue.isoformat()}, user=DOCTOR)
    move = r["reschedule_of"]
    assert move["appointment_id"] == 6 and move["patient_id"] == 22 and "1. 09:00" in r["reply"] and fakes["mapping"]
    r = dispatch("reschedule_appointment", {"slot_index": 1}, msg="1", user=DOCTOR, reschedule_of=move)
    assert "Move John Roe's appointment" in r["reply"] and r["pending_booking"]["replaces"] == move
    r = dispatch("general_chat", msg="yes", user=DOCTOR, pending_booking=r["pending_booking"])
    # New time booked for the patient first, then the old one cancelled quietly, then the patient told
    assert fakes["booked"] == [42] and fakes["cancelled"] == [(6, False)]
    assert "has moved from" in r["reply"] and "told by message and email" in r["reply"]
    (pid, text), = told
    assert pid == 22 and "moved your appointment" in text and "show you other openings" in text


def test_doctor_names_the_existing_day_and_the_new_one(fakes, appts):
    later = NEXT_MON + timedelta(days=7)
    r = dispatch("reschedule_appointment", {"patient_name": "Jane Doe", "target_date": later.isoformat(),
                                            "preferred_date": (later + timedelta(days=1)).isoformat()}, user=DOCTOR)
    assert r["reschedule_of"]["appointment_id"] == 7 and "Reply with the number" in r["reply"]


def test_doctor_move_asks_for_a_day_and_can_be_declined(fakes, appts, told):
    r = dispatch("reschedule_appointment", {"patient_name": "John Roe"}, user=DOCTOR)
    assert "Which day should I move John Roe's appointment" in r["reply"]
    pending = {"segment_id": 42, "replaces": r["reschedule_of"]}
    r = dispatch("general_chat", msg="no", user=DOCTOR, pending_booking=pending)
    assert "haven't moved it" in r["reply"] and not fakes["booked"] and not told


def test_doctor_move_refused_when_the_patient_is_busy_then(fakes, appts, monkeypatch, told):
    def busy(pid, sid, desc=""):
        raise cs.BookingError("You already have an appointment at that time. Please choose a different slot.")
    monkeypatch.setattr(cs, "book_slot", busy)
    move = {"appointment_id": 6, "patient_id": 22, "patient": "John Roe", "when": "Monday at 09:30"}
    r = dispatch("general_chat", msg="yes", user=DOCTOR, pending_booking={"segment_id": 42, "replaces": move})
    assert "couldn't move it" in r["reply"] and not fakes["cancelled"] and not told


# ── dispatch / safety ────────────────────────────────────────────────────

def test_emergency_for_patient():
    assert dispatch("book_appointment", msg="I have chest pain right now").get("urgent")


def test_not_urgent_overrides_llm_flag():
    assert not dispatch("book_appointment", {"urgent": True}, msg="it's not urgent").get("urgent")


def test_doctor_messages_never_trigger_emergency():
    assert not dispatch("create_event", {"urgent": True}, msg="block 3pm for stroke rounds", user=DOCTOR).get("urgent")


def test_medical_question_is_refused():
    assert dispatch("medical_question", msg="what can I take for a migraine")["reply"] == sp.MEDICAL_QUESTION_REPLY


def test_missing_arguments_do_not_crash():
    r = cs.handle_action_dispatch({"action": "book_appointment"}, PATIENT, ctx())
    assert r["reply"] == sp.ASK_PROVIDER
    r = cs.handle_action_dispatch({"action": "general_chat", "arguments": None}, PATIENT, ctx())
    assert r["verbatim"]


def test_task_id_recorded_for_the_turn():
    assert dispatch("book_appointment")["task_id"] == "BOOK_APPT"


# ── show appointments ────────────────────────────────────────────────────

def test_single_day_window_finds_that_days_appointments(monkeypatch):
    rows = [dict(a) for a in APPTS]
    monkeypatch.setattr(cs, "get_patient_appointments", lambda pid: rows)
    r = dispatch("show_appointments", {"from_date": NEXT_MON.isoformat(), "to_date": NEXT_MON.isoformat()})
    assert "2 upcoming appointments" in r["reply"]


def test_unparseable_date_asks_again():
    assert "didn't understand those dates" in dispatch("show_appointments", {"from_date": "next week"})["reply"]


# ── doctor tools ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("action", ["create_event", "cancel_event", "reactivate_time_segment", "add_availability"])
def test_schedule_changes_say_hours_are_fixed(action):
    # eHospital has nowhere to store blocked time or extra hours
    assert dispatch(action, {"preferred_date": NEXT_MON.isoformat()}, user=DOCTOR)["reply"] == cs.SCHEDULE_FIXED_REPLY
    assert "Only doctors" in dispatch(action)["reply"]


def test_doctor_schedule_lists_bookings(monkeypatch):
    t = datetime.combine(NEXT_MON, datetime.min.time(), TZ).replace(hour=9)
    monkeypatch.setattr(cs, "get_doctor_schedule", lambda d, s, e: [
        {"segment_id": 1, "start_time": t.isoformat(), "status": 1, "patient": "Jane Doe"},
        {"segment_id": 2, "start_time": (t + timedelta(minutes=30)).isoformat(), "status": 0, "patient": None}])
    r = dispatch("show_my_schedule", {"start_date": NEXT_MON.isoformat()}, user=DOCTOR)
    assert "1 open; booked: 09:00 Jane Doe" in r["reply"]


# ── patient feedback ─────────────────────────────────────────────────────

notified = []


@pytest.fixture
def feedback_store(monkeypatch):
    saved = []
    monkeypatch.setattr(cs, "save_feedback", lambda *a, **k: saved.append(a))
    # The family doctor's inbox (message_pat_to_doctor)
    notified.clear()
    monkeypatch.setattr(cs, "notify_family_doctor", lambda pid, text: notified.append((pid, text)) or True)
    # Earlier rows in the same session, like the real table
    monkeypatch.setattr(cs, "get_session_feedback", lambda pid, sid: [
        {"original_message": s[1], "is_severe": s[4]} for s in saved if s[0] == pid and s[5] == sid])
    return saved


def test_feedback_is_triaged_and_saved_under_the_logged_in_patient(monkeypatch, feedback_store):
    monkeypatch.setattr(cs, "call_llm_object", lambda p, t: {"summary": "Dizzy on new BP pills.", "feedback_type": "medication", "is_severe": True})
    msg = "Since the new blood pressure pills I get dizzy every morning"
    r = dispatch("give_feedback", {"feedback": msg}, msg=msg)
    assert feedback_store == [(11, msg, "Dizzy on new BP pills.", "medication", True, "s1")]
    assert "flagged this for your care team" in r["reply"] and sp.SAFETY_NET in r["reply"]
    # The old project promised a notification that usually never happened
    assert "will be notified" not in r["reply"]


def test_feedback_ai_failure_is_not_assessed_not_safe(monkeypatch, feedback_store):
    monkeypatch.setattr(cs, "call_llm_object", lambda p, t: None)
    dispatch("give_feedback", {"feedback": "the nurse was rude"}, msg="the nurse was rude")
    assert feedback_store[0][4] is None  # stored as "not assessed", not as not-severe


def test_feedback_without_content_asks_for_it(feedback_store):
    r = dispatch("give_feedback", {}, msg="I want to leave feedback")
    assert "How has your treatment" in r["reply"] and not feedback_store


def test_emergency_feedback_is_still_recorded(feedback_store):
    r = dispatch("give_feedback", {"feedback": "x"}, msg="I have chest pain right now since the new pills")
    assert r.get("urgent") and feedback_store and feedback_store[0][4] is True
    assert notified and "EMERGENCY" in notified[0][1]


def test_one_chat_is_triaged_as_one_case_and_stays_severe(monkeypatch, feedback_store):
    seen = []
    verdicts = iter([True, False, False])
    monkeypatch.setattr(cs, "call_llm_object", lambda p, t: seen.append(t) or {"summary": "s", "feedback_type": "symptom", "is_severe": next(verdicts)})
    dispatch("give_feedback", {"feedback": "a"}, msg="I've been very dizzy since Monday")
    dispatch("give_feedback", {"feedback": "b"}, msg="that's everything, thanks")
    # The second triage sees the whole conversation, and can't downgrade it
    assert "dizzy since Monday" in seen[1] and "that's everything" in seen[1]
    assert [s[4] for s in feedback_store] == [True, True]
    assert len(notified) == 1  # the family doctor is messaged once per chat
    # A different chat session starts a new case
    dispatch("give_feedback", {"feedback": "c"}, msg="the nurse was lovely", session_id="s2")
    assert "dizzy" not in seen[2]


def test_doctor_sees_one_case_per_chat_severe_first(monkeypatch):
    rows = [  # newest first, as the query returns them
        {"patient_id": 1, "session_id": None, "feedback": "fine", "feedback_type": "service", "is_severe": False, "created_at": "2026-09-27T14:00:00+00:00", "patients_registration": {"fname": "A", "lname": "B"}},
        {"patient_id": 2, "session_id": "x", "feedback": "dizzy and **fever**", "feedback_type": "symptom", "is_severe": True, "created_at": "2026-09-26T14:05:00+00:00", "patients_registration": {"fname": "C", "lname": "D"}},
        {"patient_id": 2, "session_id": "x", "feedback": "dizzy", "feedback_type": "symptom", "is_severe": True, "created_at": "2026-09-26T14:00:00+00:00", "patients_registration": {"fname": "C", "lname": "D"}},
        {"patient_id": 3, "session_id": None, "feedback": "unclear", "feedback_type": "general", "is_severe": None, "created_at": "2026-09-25T14:00:00+00:00", "patients_registration": {"fname": "E", "lname": "F"}},
    ]
    monkeypatch.setattr(cs, "get_feedback_for_doctor", lambda did: [dict(r) for r in rows])
    cases = dispatch("show_feedback", user=DOCTOR)["reply"].split("\n- ")[1:]
    assert len(cases) == 3  # patient 2's two messages are one case, with the newest summary
    assert cases[0].startswith("**SEVERE** · **C D**") and "dizzy and **fever**" in cases[0]
    assert "NOT ASSESSED" in cases[1] and cases[2].startswith("Not severe")


def test_patients_cannot_view_feedback_list():
    assert "Only doctors" in dispatch("show_feedback")["reply"]


# ── several doctors, own details ─────────────────────────────────────────

def test_several_doctors_are_named_and_each_time_listed_once(fakes):
    tue = NEXT_MON + timedelta(days=1)
    r = book({"specialty": "Neurology", "preferred_date": tue.isoformat()})
    times = [line.split(" with ")[0] for line in r["reply"].splitlines() if line[:1].isdigit()]
    assert len(times) == 8 and len(set(t.split(". ")[1] for t in times)) == 8  # 8 different times
    assert "Dr. Katie Miller, Dr. Ben Walker" in r["reply"]
    assert all(" with Dr. " in t for t in [l for l in r["reply"].splitlines() if l[:1].isdigit()])
    assert "Dr. Katie Miller (Neurology)" in r["reply"] and "Dr. Ben Walker (Neurology)" in r["reply"]  # rotated
    assert "Dr. Katie Miller, Dr. Ben Walker" in book({"specialty": "Neurology"})["reply"]  # named when asking when
    r = book({"specialty": "Neurology", "preferred_date": NEXT_MON.isoformat(), "days_ahead": 7})
    assert ": 16 openings" in r["reply"]  # times, not doctor-times (was 32)


def test_my_details_gives_patient_id_and_family_doctor(monkeypatch):
    r = dispatch("my_details")["reply"]
    assert "Your patient ID is 11" in r and "Dr. Amara Okafor" in r
    def no_doctor(pid):
        raise cs.NoFamilyDoctorError()
    monkeypatch.setattr(cs, "get_family_doctor", no_doctor)
    assert "don't have a family doctor on record" in dispatch("my_details")["reply"]
    assert dispatch("my_details", user=DOCTOR)["reply"] == "Your doctor ID is 1."


# ── times, visit info ────────────────────────────────────────────────────

@pytest.mark.parametrize("msg,expected", [
    ("wednesday 12 pm please", {(12, 0)}), ("12 am", {(0, 0), (12, 0)}), ("noon works", {(12, 0)}),
    ("2:30", {(2, 30)}), ("3 PM", {(15, 0)}), ("at 3", {(3, 0), (15, 0)}), ("10:00 works", {(10, 0)}),
    ("October 12", set()), ("in 3 weeks", set()), ("I am free", set()), ("slot 2", set()),
])
def test_clock_times(msg, expected):
    assert sp.clock_times(msg) == expected


def _listed(monkeypatch, day, hhmm_list):
    """A numbered list on screen: index -> fake slot id, and the ids' start times."""
    starts = {}
    for i, hhmm in enumerate(hhmm_list, start=1):
        h, m = map(int, hhmm.split(":"))
        starts[900 + i] = datetime(day.year, day.month, day.day, h, m, tzinfo=TZ)
    monkeypatch.setattr(cs, "slot_start", lambda sid: starts.get(sid))
    return {i: 900 + i for i in range(1, len(hhmm_list) + 1)}


def test_a_listed_time_picks_that_slot(monkeypatch):
    wed = NEXT_MON + timedelta(days=2)
    mapping = _listed(monkeypatch, wed, ["11:30", "12:00", "12:30"])
    # The screenshot: "wednesday 12 am please" (meaning noon) asked for a number instead
    r = book({"slot_index": 2}, msg="wednesday 12 am please", slot_mapping=mapping)
    assert r["pending_booking"]["segment_id"] == 902 and "Shall I book it?" in r["reply"]
    r = book({}, msg="12:30 please", slot_mapping=mapping)
    assert r["pending_booking"]["segment_id"] == 903


def test_a_time_on_another_day_is_a_new_search(monkeypatch):
    wed = NEXT_MON + timedelta(days=2)
    mapping = _listed(monkeypatch, wed, ["11:30", "12:00"])
    r = book({"specialty": sp.FAMILY_MEDICINE}, msg="friday at 12 pm", slot_mapping=mapping)
    assert "pending_booking" not in r


def test_unavailable_time_says_so_with_clinic_hours():
    thu = NEXT_MON + timedelta(days=3)
    r = book({"specialty": sp.FAMILY_MEDICINE, "preferred_date": thu.isoformat(), "preferred_time": "03:00"})
    # "Thursday 3 AM" used to list 9:00 without a word
    assert "There's no opening at 03:00 (the clinic is open Monday to Friday, 09:00 to 17:00)" in r["reply"]
    r = book({"specialty": sp.FAMILY_MEDICINE, "preferred_date": thu.isoformat(), "preferred_time": "10:00"})
    assert "no opening" not in r["reply"]


def test_visit_info_is_practical_not_medical():
    r = dispatch("visit_info")["reply"]
    assert "health card" in r and "medications" in r


# ── staying on topic ─────────────────────────────────────────────────────

@pytest.mark.parametrize("topic,expected", [
    ("billing", "front desk"), ("prescription", "pharmacy"), ("test_results", "Your doctor will go over"),
    ("mental_health", "9-8-8"), ("general_health", "811"), ("unrelated", "only help with your clinic appointments"),
    ("nonsense-topic", "only help with your clinic appointments"),
])
def test_off_topic_gets_a_fixed_redirect(topic, expected):
    r = dispatch("off_topic", {"topic": topic})
    assert expected in r["reply"] and r["verbatim"]


def test_an_emergency_beats_off_topic():
    assert dispatch("off_topic", {"topic": "unrelated"}, msg="I have chest pain right now").get("urgent")


# ── care plans: tasks and follow-ups ─────────────────────────────────────

@pytest.fixture
def plan(monkeypatch):
    """An in-memory care-plan store and a doctor with two patients."""
    store, sent = [], []

    def add(pid, did, kind, due, **fields):
        store.append({"id": len(store) + 1, "patient_id": pid, "doctorId": did, "kind": kind, "due": due,
                      "status": "open", **fields})
        return len(store)

    def items(kind, patient_id=None, doctor_id=None, status=None, due_by=None):
        return [i for i in store if i["kind"] == kind and (patient_id is None or i["patient_id"] == patient_id)
                and (doctor_id is None or i["doctorId"] == doctor_id) and (status is None or i["status"] == status)]

    def update(item, **changes):
        item.update(changes)
        return item

    monkeypatch.setattr(cs, "add_plan_item", add)
    monkeypatch.setattr(cs, "plan_items", items)
    monkeypatch.setattr(cs, "update_plan_item", update)
    monkeypatch.setattr(cs, "notify_patient", lambda pid, did, text, subject="", urgent=False: sent.append((pid, subject, text)))
    monkeypatch.setattr(cs, "find_doctor_patients", lambda did, name: [
        p for p in ({"id": 21, "name": "Jane Doe"}, {"id": 22, "name": "John Roe"}, {"id": 23, "name": "Jane Smith"})
        if all(w in p["name"].lower() for w in name.lower().split())])
    monkeypatch.setattr(cs, "clinic_today", lambda: TODAY)
    return {"store": store, "sent": sent}


def test_doctor_gives_a_task_after_confirming(plan):
    r = dispatch("assign_task", {"patient_name": "Jane Doe", "description": "Walk 20 minutes every day",
                                 "days_ahead": 7}, user=DOCTOR)
    assert "Give Jane Doe this task" in r["reply"] and not plan["store"]  # nothing until yes
    r = dispatch("general_chat", msg="yes", user=DOCTOR, pending_plan=r["pending_plan"])
    (item,) = plan["store"]
    assert item["kind"] == "task" and item["patient_id"] == 21 and item["due"] == TODAY + timedelta(days=7)
    (pid, subject, text), = plan["sent"]
    assert pid == 21 and "task" in subject and "Walk 20 minutes" in text and "told by message and email" in r["reply"]


def test_task_for_an_unknown_or_ambiguous_patient_asks(plan):
    assert "couldn't find a patient of yours" in dispatch("assign_task", {"patient_name": "Nobody", "description": "x"}, user=DOCTOR)["reply"]
    assert "More than one" in dispatch("assign_task", {"patient_name": "Jane", "description": "x"}, user=DOCTOR)["reply"]
    assert "Only doctors" in dispatch("assign_task", {"patient_name": "Jane Doe", "description": "x"})["reply"]


def test_patient_sees_and_completes_tasks(plan):
    for text in ("Walk 20 minutes every day", "Check blood pressure each morning"):
        dispatch("general_chat", msg="yes", user=DOCTOR,
                 pending_plan={"kind": "task", "patient_id": 11, "patient": "Pat", "text": text, "due": None})
    r = dispatch("show_tasks")
    assert "1. Walk 20 minutes" in r["reply"] and "2. Check blood pressure" in r["reply"]
    r = dispatch("complete_task", {"slot_index": 2}, msg="I've done task 2", tasks_shown=r["tasks_shown"])
    assert "Check blood pressure" in r["reply"] and plan["store"][1]["status"] == "done"
    r = dispatch("complete_task", {"description": "the walking one"}, msg="I finished the walking one")
    assert plan["store"][0]["status"] == "done"
    assert "don't have any open tasks" in dispatch("complete_task", msg="done")["reply"]


def test_follow_up_counts_from_the_surgery(plan, monkeypatch):
    surgery = TODAY - timedelta(days=1)
    monkeypatch.setattr(cs, "last_surgery", lambda pid: {"date": surgery, "type": "Knee arthroscopy"})
    r = dispatch("set_follow_up", {"patient_name": "John Roe", "days_ahead": 3, "target": "surgery"}, user=DOCTOR)
    assert "Knee arthroscopy" in r["reply"] and r["pending_plan"]["due"] == (surgery + timedelta(days=3)).isoformat()
    dispatch("general_chat", msg="yes", user=DOCTOR, pending_plan=r["pending_plan"])
    (pid, subject, text), = plan["sent"]
    assert pid == 22 and "follow-up" in subject and "book my follow-up" in text


def test_follow_up_without_a_surgery_on_record_asks_for_the_date(plan, monkeypatch):
    monkeypatch.setattr(cs, "last_surgery", lambda pid: None)
    r = dispatch("set_follow_up", {"patient_name": "John Roe", "days_ahead": 3, "target": "surgery"}, user=DOCTOR)
    assert "don't have a surgery date" in r["reply"] and "pending_plan" not in r
    assert "How many days" in dispatch("set_follow_up", {"patient_name": "John Roe"}, user=DOCTOR)["reply"]


def test_patient_books_the_follow_up_with_that_doctor(plan, fakes):
    plan["store"].append({"id": 1, "patient_id": 11, "doctorId": 6, "kind": "follow_up",
                          "due": NEXT_MON + timedelta(days=1), "status": "open"})
    r = dispatch("book_follow_up")
    # Dr. Chen (Dermatology, doctor 6), on the day asked for, not any family doctor
    assert "Openings with Dr. Marcus Chen" in r["reply"] and r["available_slots"][0]["doctor_id"] == 6
    assert "don't have a follow-up" in cs.handle_book_follow_up({}, {"id": 99, "role": "patient"}, ctx())["reply"]


def test_doctor_sees_a_patients_care_plan(plan):
    plan["store"] += [
        {"id": 1, "patient_id": 21, "doctorId": 1, "kind": "task", "text": "Walk daily", "due": None, "status": "done"},
        {"id": 2, "patient_id": 21, "doctorId": 1, "kind": "follow_up", "due": TODAY, "status": "open"},
        {"id": 3, "patient_id": 21, "doctorId": 1, "kind": "questionnaire", "due": TODAY, "status": "answered",
         "isSevere": True}]
    r = dispatch("show_patient_plan", {"patient_name": "Jane Doe"}, user=DOCTOR)["reply"]
    assert "Walk daily (done)" in r and "not booked yet" in r and "**SEVERE**" in r


# ── Bugs found in the 2026-11-16 live test ───────────────────────────────

def test_a_stale_date_falls_back_to_the_only_upcoming_appointment(fakes, monkeypatch):
    # The doctor moved it; the patient's chat still mentions the old date
    only = [dict(APPTS[0])]
    monkeypatch.setattr(cs, "find_matching_appointments",
                        lambda user_id, role, target_date=None, user_tz=None: [] if target_date else only)
    r = dispatch("reschedule_appointment", {"target": "date", "target_date": (NEXT_MON - timedelta(days=1)).isoformat(),
                                            "target_time": "10:00", "list_days": True})
    assert r["reschedule_of"]["appointment_id"] == 5 and "Let's move your appointment" in r["reply"]


def test_a_stale_date_with_several_appointments_asks_which(fakes, monkeypatch):
    monkeypatch.setattr(cs, "find_matching_appointments",
                        lambda user_id, role, target_date=None, user_tz=None: [] if target_date else [dict(a) for a in APPTS])
    r = dispatch("cancel_appointment", {"target": "date", "target_date": (NEXT_MON - timedelta(days=1)).isoformat()})
    assert "Your upcoming appointments" in r["reply"] and "pending_cancel" not in r


def test_booking_a_follow_up_follows_the_patients_choices(plan, fakes):
    plan["store"].append({"id": 1, "patient_id": 11, "doctorId": 6, "kind": "follow_up",
                          "due": NEXT_MON + timedelta(days=5), "status": "open"})  # a Saturday
    r = dispatch("book_follow_up")
    assert "on these days" in r["reply"] and r["task_id"] == "BOOK_FOLLOW_UP"
    wed = NEXT_MON + timedelta(days=9)
    r = dispatch("book_follow_up", {"preferred_date": wed.isoformat()})
    assert "Openings with Dr. Marcus Chen" in r["reply"] and r["available_slots"][0]["doctor_id"] == 6
    r = dispatch("book_follow_up", {"slot_index": 1}, msg="1")
    assert "Shall I book it?" in r["reply"] and r["pending_booking"]


# ── Found in the 2026-11-25 demo dry run ─────────────────────────────────

def test_a_follow_up_list_of_days_starts_at_the_due_date(plan, fakes):
    due = NEXT_MON + timedelta(days=8)  # a Tuesday
    plan["store"].append({"id": 1, "patient_id": 11, "doctorId": 6, "kind": "follow_up", "due": due, "status": "open"})
    r = dispatch("book_follow_up", {"list_days": True}, msg="show me the days")
    days = [line for line in r["reply"].splitlines() if line.startswith("- ")]
    # It used to list days from today, a week before the doctor asked for
    assert days[0].startswith(f"- {cs.fmt_day(due)}") and cs.fmt_day(NEXT_MON) not in r["reply"]


def test_an_emergency_case_is_labelled_and_listed_first(monkeypatch):
    rows = [  # newest first; the emergency was earlier in patient 2's chat
        {"patient_id": 1, "session_id": "a", "feedback": "dizzy", "feedback_type": "symptom", "is_severe": True, "urgent": False, "created_at": "2026-09-27T14:00:00+00:00", "patients_registration": {"fname": "A", "lname": "B"}},
        {"patient_id": 2, "session_id": "x", "feedback": "racing heart", "feedback_type": "symptom", "is_severe": True, "urgent": False, "created_at": "2026-09-26T14:05:00+00:00", "patients_registration": {"fname": "C", "lname": "D"}},
        {"patient_id": 2, "session_id": "x", "feedback": "racing heart", "feedback_type": "symptom", "is_severe": True, "urgent": True, "created_at": "2026-09-26T14:00:00+00:00", "patients_registration": {"fname": "C", "lname": "D"}},
    ]
    monkeypatch.setattr(cs, "get_feedback_for_doctor", lambda did: [dict(r) for r in rows])
    cases = dispatch("show_feedback", user=DOCTOR)["reply"].split("\n- ")[1:]
    assert cases[0].startswith("**EMERGENCY** · **C D**") and cases[1].startswith("**SEVERE** · **A B**")


def test_several_appointments_and_no_hint_asks_which(fakes, appts):
    r = dispatch("reschedule_appointment", {"list_days": True}, msg="can I pick another time?")
    assert "You have 3 upcoming appointments" in r["reply"] and "reschedule_of" not in r
    assert dispatch("reschedule_appointment", {"target": "next"})["reschedule_of"]["appointment_id"] == 5


@pytest.mark.parametrize("msg", ["never mind", "No, keep it", "forget it", "leave it as it is"])
def test_backing_out_of_a_reschedule(fakes, msg):
    old = {"appointment_id": 5, "when": "Monday at 09:00", "specialty": sp.FAMILY_MEDICINE}
    r = dispatch("reschedule_appointment", {}, msg=msg, reschedule_of=old)
    assert "left the appointment as it is" in r["reply"] and "reschedule_of" not in r and not fakes["cancelled"]


def test_a_new_day_still_continues_the_reschedule(fakes):
    old = {"appointment_id": 5, "when": "Monday at 09:00", "specialty": sp.FAMILY_MEDICINE}
    r = dispatch("reschedule_appointment", {"preferred_date": (NEXT_MON + timedelta(days=1)).isoformat()},
                 msg="Tuesday please", reschedule_of=old)
    assert r["reschedule_of"] == old
