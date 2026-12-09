"""
eHospital database access for the patient-feedback service.

eHospital's patient_feedback has no patient or session column, so, like the
other teams' rows, ours keep their details as JSON in feedback_message. The
"source" key comes first so our rows can be found with a LIKE prefix. Same
format as cdss-scheduling/backend/ehospital_db.py: keep both in step.
"""
import json
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import ehospital as eh

FEEDBACK_SOURCE = "ehospital-project"
_FEEDBACK_PREFIX = '{"source": "%s"' % FEEDBACK_SOURCE


def patient_exists(patient_id: int) -> bool:
    return eh.get_row("patients_registration", patient_id) is not None


def family_doctor_id(patient_id: int) -> int | None:
    rows = eh.select("SELECT family_doctor_id FROM patients_registration WHERE patient_id = :p", p=patient_id)
    return rows[0]["family_doctor_id"] if rows else None


def _our_feedback() -> list[dict]:
    """Our feedback rows, newest first, decoded."""
    rows = eh.select("SELECT feedback_id, feedback_message, created_time FROM patient_feedback "
                     "WHERE feedback_message LIKE :p ORDER BY created_time DESC, feedback_id DESC LIMIT 1000",
                     p=_FEEDBACK_PREFIX + "%")
    out = []
    for r in rows:
        try:
            out.append({**json.loads(r["feedback_message"]), "created_at": r["created_time"]})
        except (TypeError, ValueError):
            continue
    return out


def recent_feedback(patient_id: int, limit: int = 30) -> list[dict]:
    """The patient's latest feedback rows, oldest first, so trends read in order."""
    mine = [f for f in _our_feedback() if f.get("patientId") == patient_id][:limit]
    return [{"feedback": f.get("summary") or "", "original_message": f.get("message") or "",
             "is_severe": f.get("isSevere"), "session_id": f.get("sessionId"), "created_at": f["created_at"]}
            for f in reversed(mine)]


def save_feedback(patient_id: int, original_message: str, summary: str, feedback_type: str, is_severe: bool | None,
                  session_id: str | None = None, urgent: bool = False) -> None:
    body = {"source": FEEDBACK_SOURCE, "patientId": patient_id, "sessionId": session_id, "message": original_message,
            "summary": summary, "feedbackType": feedback_type, "isSevere": is_severe, "urgent": urgent}
    alert = is_severe is not False  # severe and not-assessed both need a human look
    eh.create("patient_feedback", {
        "feedback_message": json.dumps(body, ensure_ascii=False),
        "created_time": eh.now_db(),
        "condition_update": summary,
        "alert_required": 1 if alert else 0,
        "alert_reason": ("Emergency: " if urgent else "") + summary if alert else None,
    })


# Messages from the care agent (../care-agent) start with this. Same prefix as
# cdss-scheduling/backend/ehospital_db.py: keep both in step.
CARE_MESSAGE_PREFIX = "From the clinic's care team: "


def take_care_messages(patient_id: int) -> list[str]:
    """The care agent's unread messages to this patient, oldest first; marked read once taken."""
    rows = eh.select("SELECT message_id, message FROM message_doctor_to_pat WHERE patient_id = :p "
                     "AND status = 'sent' AND message LIKE :pre ORDER BY message_id",
                     p=patient_id, pre=CARE_MESSAGE_PREFIX + "%")
    for r in rows:
        eh.update("message_doctor_to_pat", r["message_id"], {"status": "read", "delivered_at": eh.now_db()})
    return [r["message"] for r in rows]


def message_doctor(patient_id: int, doctor_id: int, text: str) -> None:
    """An urgent message in the doctor's eHospital inbox (message_pat_to_doctor)."""
    eh.create("message_pat_to_doctor", {"patient_id": patient_id, "doctor_id": doctor_id, "message": text,
                                        "is_urgent": 1, "status": "sent"})


def _sql_dt(iso: str) -> str:
    return datetime.fromisoformat(iso).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def prescriptions_since(issued_after: str, limit: int = 50) -> list[dict]:
    """Prescriptions issued after the given ISO timestamp, oldest first, with their text for triage."""
    rows = eh.select(
        "SELECT prescription_id, patient_id, doctor_id, medicine_name, dosage, start_date, end_date, notes, issued_on "
        f"FROM prescription WHERE issued_on > :ts ORDER BY issued_on, prescription_id LIMIT {int(limit)}",
        ts=_sql_dt(issued_after))
    out = []
    for r in rows:
        parts = [r["medicine_name"], r.get("dosage")]
        if r.get("start_date") or r.get("end_date"):
            parts.append(f"from {r.get('start_date') or '?'} to {r.get('end_date') or '?'}")
        text = " ".join(str(p) for p in parts if p) + (f". Notes: {r['notes']}" if r.get("notes") else "")
        out.append({"id": r["prescription_id"], "patient_id": r["patient_id"], "doctor_id": r["doctor_id"],
                    "text": text, "issued_on": r["issued_on"]})
    return out


def add_prescription(patient_id: int, doctor_id: int, medicine_name: str, dosage: str | None = None,
                     notes: str | None = None) -> dict:
    return eh.create("prescription", {"patient_id": patient_id, "doctor_id": doctor_id, "medicine_name": medicine_name,
                                      "dosage": dosage, "notes": notes, "issued_on": eh.now_db(), "status": "active"})


################ Follow-up questionnaires ################
# Set by doctors in the scheduler (cdss-scheduling/backend/care_plan.py):
# patients_outcome_measure rows, due date in assessment_date, tagged JSON in
# notes. Same format there: keep both in step. Answers also go in
# patients_outcome_measure_detail, one row per question.

_QUESTIONNAIRE_PREFIX = '{"source": "ehospital-project", "kind": "questionnaire"'
CLINIC_TZ = ZoneInfo("America/Toronto")


def _decode_questionnaire(row: dict) -> dict | None:
    try:
        body = json.loads(row["notes"])
    except (TypeError, ValueError):
        return None
    if body.get("kind") != "questionnaire":
        return None
    due = row.get("assessment_date")
    return {**body, "id": row["measure_id"], "patient_id": row["patient_id"],
            "due": date.fromisoformat(due[:10]) if due else None}


def due_questionnaires(patient_id: int) -> list[dict]:
    """The patient's unanswered questionnaires whose send date has come."""
    today = datetime.now(CLINIC_TZ).date()
    rows = eh.select("SELECT measure_id, patient_id, assessment_date, notes FROM patients_outcome_measure "
                     "WHERE patient_id = :p AND notes LIKE :pre AND assessment_date <= :d ORDER BY measure_id",
                     p=patient_id, pre=_QUESTIONNAIRE_PREFIX + "%", d=today.isoformat())
    return [q for q in (_decode_questionnaire(r) for r in rows) if q and q.get("status") == "open"]


def get_questionnaire(questionnaire_id: int) -> dict | None:
    row = eh.get_row("patients_outcome_measure", questionnaire_id)
    return _decode_questionnaire(row) if row and str(row.get("notes") or "").startswith(_QUESTIONNAIRE_PREFIX) else None


def doctor_name(doctor_id: int) -> str:
    row = eh.get_row("doctors_registration", doctor_id)
    name = (row or {}).get("name") or ""
    return name if name.lower().startswith("dr") else f"Dr. {name}".strip() if name else "your doctor"


def save_answers(q: dict, answers: list[str], summary: str, is_severe: bool | None, urgent: bool) -> None:
    """One detail row per question (eHospital columns are 255 characters), and the full answers in the notes."""
    for question, answer in zip(q["questions"], answers):
        eh.create("patients_outcome_measure_detail", {"measure_id": q["id"], "attribute_name": question[:255],
                                                      "value": (answer or "")[:255]})
    body = {k: v for k, v in q.items() if k not in ("id", "patient_id", "due")}
    body.update(status="answered", answeredAt=eh.now_db(), answers=answers, summary=summary, isSevere=is_severe,
                urgent=urgent)
    eh.update("patients_outcome_measure", q["id"], {"notes": json.dumps(body, ensure_ascii=False)})
