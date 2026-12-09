"""
Care agent: the bridge between patient feedback and scheduling.

Watches eHospital `patient_feedback` for urgent (emergency) cases from either
app, and for each one, without waiting for anyone:
  1. books the soonest appointment: the patient's family doctor, unless
     another General Medicine doctor is at least MUCH_SOONER earlier; or
     keeps the patient's existing appointment if a new one wouldn't be
     MUCH_SOONER earlier
  2. adds a task to that doctor's eHospital to-do list (doctor_tasks); the
     appointment itself shows in their schedule
  3. messages the patient (chat and email, ehospital_db.notify_patient) with the time, repeating
     that an emergency means calling 911 now

The appointment is a follow-up, never a substitute for emergency care: the
patient was already told to call 911 when they wrote the feedback.

Decisions are rules, not an LLM: who and when to book are safety-relevant,
and the urgency itself was already judged (model + keyword backstop) by the
app that took the feedback. Booking reuses the scheduler's code
(cdss-scheduling/backend/ehospital_db.py), so slots follow the same clinic
hours and clash checks.

It also keeps doctors' care plans moving (run_reminders): a reminder when a
task falls due, a follow-up marked done once the patient has booked with
that doctor (or a reminder on its due date if not), and a questionnaire sent
to the patient on its send date. Each reminder goes out once.

Run: start.bat (also started by both apps' start.bat; only one copy runs).
"""
import json
import logging
import os
import socket
import sys
import time
from datetime import datetime, timedelta, timezone

from dotenv import load_dotenv

HERE = os.path.dirname(os.path.abspath(__file__))
SCHEDULER = os.path.join(HERE, "..", "cdss-scheduling", "backend")
# The scheduler's .env holds JWT_SECRET, which its data layer needs at import
load_dotenv(os.path.join(HERE, "..", "cdss-scheduling", ".env"))
sys.path.insert(0, SCHEDULER)

import care_plan  # noqa: E402
import ehospital as eh  # noqa: E402
import ehospital_db as db  # noqa: E402
from specialties import FAMILY_MEDICINE, doctor_label  # noqa: E402

POLL_SECONDS = 15
# Relative, not absolute: "within 2 days" failed every Friday evening (the
# weekend), handing patients to another doctor for a 30-minute gain and
# re-booking patients who already had Monday's first slot
MUCH_SOONER = timedelta(days=1)          # another GP / a new booking only if at least this much sooner
MIN_NOTICE = timedelta(hours=1)          # don't book a slot the patient can't reach
MAX_ATTEMPTS = 3                         # then give up booking and tell patient and doctor (no_slot)
LOCK_PORT = 8002                         # one agent at a time (both apps' launchers start it)
STATE_FILE = os.path.join(HERE, ".agent_state.json")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("care-agent")
logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per API call buried the agent's own messages


# ── State: which feedback was seen and which chats were handled ──────────

def load_state() -> dict:
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        # First run: start from the newest feedback, don't act on old cases
        newest = eh.select("SELECT MAX(feedback_id) AS m FROM patient_feedback")[0]["m"] or 0
        state = {"last_feedback_id": newest, "handled": []}
        save_state(state)
        return state


def save_state(state: dict) -> None:
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(tmp, STATE_FILE)


def new_feedback(after_id: int) -> list[dict]:
    """Our apps' feedback rows newer than after_id, oldest first, decoded."""
    rows = eh.select("SELECT feedback_id, feedback_message FROM patient_feedback "
                     "WHERE feedback_id > :id AND feedback_message LIKE :p ORDER BY feedback_id LIMIT 100",
                     id=after_id, p=db._FEEDBACK_PREFIX + "%")
    out = []
    for r in rows:
        try:
            out.append({**json.loads(r["feedback_message"]), "feedback_id": r["feedback_id"]})
        except (TypeError, ValueError):
            out.append({"feedback_id": r["feedback_id"]})  # not ours to act on, but still seen
    return out


# ── Deciding and acting ──────────────────────────────────────────────────

def soonest_slot(patient_id: int, avoid: list[datetime]) -> tuple[dict, dict] | None:
    """
    (slot, doctor): the family doctor's soonest slot, unless another General
    Medicine doctor is MUCH_SOONER earlier. Never at a time in `avoid` (the
    patient's own appointments): that used to be refused, and retried forever.
    """
    now = datetime.now(timezone.utc)

    def first(doctors):
        slots = db.get_next_available_slots([d["id"] for d in doctors], days_ahead=14)
        slots = [s for s in sorted(slots, key=lambda s: s["start_time"])
                 if _parse(s["start_time"]) >= now + MIN_NOTICE
                 and all(abs(_parse(s["start_time"]) - a) >= db.SLOT for a in avoid)]
        if not slots:
            return None
        return slots[0], next(d for d in doctors if d["id"] == slots[0]["doctor_id"])

    try:
        family = first([db.get_family_doctor(patient_id)])
    except db.NoFamilyDoctorError:
        family = None
    gp = first(db.get_doctors_by_specialty(FAMILY_MEDICINE))
    if family and (not gp or _parse(gp[0]["start_time"]) > _parse(family[0]["start_time"]) - MUCH_SOONER):
        return family
    return gp


def _parse(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


def handle_urgent(case: dict) -> str:
    """Book (unless something soon exists), then tell the doctor and the patient. Returns what was done."""
    patient_id = case["patientId"]
    summary = case.get("summary") or "urgent feedback"

    upcoming = db.find_matching_appointments(patient_id, "patient")  # soonest first
    pick = soonest_slot(patient_id, [_parse(a["appointment_time"]) for a in upcoming])
    existing = upcoming[0] if upcoming else None
    # Keep an existing appointment unless a new one would be MUCH_SOONER earlier
    keep = existing and (_parse(existing["appointment_time"]) <= _parse(pick[0]["start_time"]) + MUCH_SOONER
                         if pick else _parse(existing["appointment_time"]) <= datetime.now(timezone.utc) + timedelta(days=2))
    if keep:
        doctor, doctor_id, booked = existing["doctors_registration"], existing["doctor_id"], False
        start = _parse(existing["appointment_time"])
    elif not pick:
        return no_slot(patient_id, summary)
    else:
        slot, doctor = pick
        doctor_id, booked = db.book_slot(patient_id, slot["id"])["doctor_id"], True
        start = _parse(slot["start_time"])
    when = start.astimezone(db.CLINIC_TZ).strftime("%A, %B %d at %H:%M")

    name = f"Dr. {doctor.get('fname', '')} {doctor.get('lname', '')}".strip()
    try:
        eh.create("doctor_tasks", {
            "doctor_id": doctor_id,
            "description": (f"URGENT follow-up for patient {patient_id}, {when}"
                            f"{' (booked automatically)' if booked else ' (already booked)'}: {summary}"),
            "status": "Pending",
            "due_date": start.astimezone(db.CLINIC_TZ).date().isoformat(),
        })
        db.notify_patient(
            patient_id, doctor_id,
            f"Following your message to the clinic, "
            f"{'we booked you an urgent appointment' if booked else 'please keep your appointment'} "
            f"with {name} on {when}. If you feel very unwell or this is an emergency, "
            "call 911 now or go to the nearest emergency department. Don't wait for this appointment.",
            subject="Urgent: your clinic appointment", urgent=True)
    except eh.EHospitalError as e:
        # The booking stands; it's in both schedules even if a message failed
        log.error("Notification failed for patient %s: API %s", patient_id, e.status)
    log.warning("Urgent case, patient %s: %s %s with doctor %s", patient_id,
                "booked" if booked else "already booked", when, doctor_id)
    return "booked" if booked else "already booked"


NO_SLOT_MESSAGE = ("We couldn't find an appointment for you soon enough. Please don't "
                   "wait: if this is an emergency, call 911 or go to the nearest emergency department now. "
                   "Otherwise, call your doctor's office right away.")


def no_slot(patient_id: int, summary: str) -> str:
    """Nothing to book: tell the patient to get help now, and give a doctor an urgent task to call them."""
    try:
        doctor_id = db.get_family_doctor(patient_id)["id"]
    except db.NoFamilyDoctorError:
        gps = db.get_doctors_by_specialty(FAMILY_MEDICINE)
        doctor_id = gps[0]["id"] if gps else None
    log.error("Urgent case, patient %s: no slot in the next 14 days; patient told to get help now", patient_id)
    if not doctor_id:
        return "no slot"  # Known limit: no doctor at all to message; the error log is all that's left
    try:
        eh.create("doctor_tasks", {
            "doctor_id": doctor_id, "status": "Pending",
            "description": f"URGENT: call patient {patient_id} today. No appointment slot was free in the next "
                           f"14 days, so nothing was booked. {summary}",
            "due_date": datetime.now(db.CLINIC_TZ).date().isoformat(),
        })
        db.notify_patient(patient_id, doctor_id, NO_SLOT_MESSAGE, subject="Urgent: please get help now",
                          urgent=True)
    except eh.EHospitalError as e:
        log.error("No-slot notification failed for patient %s: API %s", patient_id, e.status)
    return "no slot"


def run_once(state: dict) -> None:
    """One pass over new feedback. Saves progress after each row, so a crash never books twice."""
    for case in new_feedback(state["last_feedback_id"]):
        key = f"{case.get('patientId')}:{case.get('sessionId') or case['feedback_id']}"
        if case.get("urgent") is True and case.get("patientId") and key not in state["handled"]:
            # Marked handled before acting, so a crash after booking never books twice
            state["handled"] = (state["handled"] + [key])[-500:]
            save_state(state)
            try:
                handle_urgent(case)
            except Exception as e:  # any error: an unexpected one must not drop an emergency either
                # Raised before anything was booked (notification errors are
                # caught inside). Retry on the next pass rather than drop an
                # emergency, but only MAX_ATTEMPTS times: one stuck case used to
                # block every case after it
                attempts = state.setdefault("attempts", {})
                attempts[key] = attempts.get(key, 0) + 1
                if attempts[key] < MAX_ATTEMPTS:
                    log.error("Urgent case for patient %s not booked yet (%s); retrying", case["patientId"],
                              getattr(e, "status", e))
                    state["handled"].remove(key)
                    save_state(state)
                    return
                log.error("Urgent case for patient %s: booking failed %s times; telling patient and doctor",
                          case["patientId"], attempts[key])
                try:
                    no_slot(case["patientId"], case.get("summary") or "urgent feedback")
                except (eh.EHospitalError, db.BookingError):
                    log.exception("No-slot notice failed too")
                attempts.pop(key, None)
        state["last_feedback_id"] = case["feedback_id"]
        save_state(state)


def run_reminders() -> None:
    """Care-plan nudges that are due (see the module docstring). Each item's error is logged and skipped."""
    today = db.clinic_today()
    names: dict = {}

    def doctor(item):
        if item["doctorId"] not in names:
            names[item["doctorId"]] = doctor_label(db.get_doctor_by_id(item["doctorId"]) or {})
        return names[item["doctorId"]]

    def nudge(item, text, subject, **mark):
        try:
            db.notify_patient(item["patient_id"], item["doctorId"], text, subject=subject)
            care_plan.update_item(item, **mark)
            log.info("Care-plan %s %s sent to patient %s", item["kind"], subject.lower(), item["patient_id"])
        except eh.EHospitalError as e:
            log.error("Care-plan reminder for patient %s failed: API %s", item["patient_id"], e.status)

    for t in care_plan.items("task", status="open", due_by=today):
        if not t.get("reminded"):
            when = "today" if t["due"] == today else f"on {care_plan.fmt_due(t['due'])}"
            nudge(t, f"Reminder from {doctor(t)}: your task \"{t.get('text')}\" was due {when}. Tell the "
                     "scheduling assistant when you've done it.", "Task reminder", reminded=True)

    for f in care_plan.items("follow_up", status="open"):
        try:
            after = datetime.fromisoformat(f["after"]) if f.get("after") else None
            if after and db.has_appointment_after(f["patient_id"], f["doctorId"], after):
                care_plan.update_item(f, status="done", bookedSeenAt=eh.now_db())
                continue
        except eh.EHospitalError as e:
            log.error("Follow-up check for patient %s failed: API %s", f["patient_id"], e.status)
            continue
        if f["due"] and f["due"] <= today and not f.get("reminded"):
            nudge(f, f"Reminder: {doctor(f)} asked to see you for a follow-up around {care_plan.fmt_due(f['due'])}, "
                     "and it isn't booked yet. Ask the scheduling assistant to \"book my follow-up\".",
                  "Follow-up reminder", reminded=True)

    for q in care_plan.items("questionnaire", status="open", due_by=today):
        if not q.get("notified"):
            nudge(q, care_plan.questionnaire_message(doctor(q), q["patient_id"]),
                  "A follow-up questionnaire from your doctor", notified=True)


def main() -> None:
    lock = socket.socket()
    try:
        lock.bind(("127.0.0.1", LOCK_PORT))
    except OSError:
        log.info("The care agent is already running.")
        return
    while True:  # eHospital may be unreachable at startup too; wait for it rather than exit
        try:
            state = load_state()
            break
        except eh.EHospitalError as e:
            log.error("eHospital API %s at startup; retrying in %ss", e.status, POLL_SECONDS)
            time.sleep(POLL_SECONDS)
    log.info("Care agent watching for urgent feedback every %ss", POLL_SECONDS)
    while True:
        try:
            run_once(state)
            run_reminders()
        except eh.EHospitalError as e:
            log.error("eHospital API %s; retrying", e.status)
        except Exception:  # keep watching; the next pass retries
            log.exception("Agent pass failed")
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
