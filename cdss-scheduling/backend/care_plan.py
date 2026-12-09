"""
Care-plan items a doctor sets for a patient: tasks, follow-up visits and
follow-up questionnaires.

eHospital has no table for them, so they live in patients_outcome_measure
(patient, a date, free-text notes; otherwise only placeholder rows), like
our feedback: the date column is the due date, and notes holds JSON that
starts {"source": "ehospital-project", "kind": ...} so our rows can be found
with a LIKE prefix. Questionnaire answers also go in
patients_outcome_measure_detail, one row per question.

Format shared with patient-feedback/backend/database.py (questionnaires):
keep both in step.
"""
import json
from datetime import date

import ehospital as eh

KINDS = ("task", "follow_up", "questionnaire")
_PREFIX = '{"source": "ehospital-project", "kind": '

# Used when the doctor doesn't give their own questions
DEFAULT_QUESTIONS = [
    "How are you feeling since your visit: better, the same, or worse?",
    "On a scale of 0 to 10, how bad is any pain you have now?",
    "Have you had any new symptoms, such as fever, swelling, redness around a wound, or bleeding?",
    "Are you taking your medications as prescribed? If not, why not?",
    "Is there anything else you'd like your doctor to know?",
]


def add_item(patient_id: int, doctor_id: int, kind: str, due: date | None, **fields) -> int:
    """Stores a new item; returns its id (patients_outcome_measure.measure_id)."""
    assert kind in KINDS
    body = {"source": "ehospital-project", "kind": kind, "doctorId": doctor_id, "status": "open",
            "createdAt": eh.now_db(), **fields}
    row = eh.create("patients_outcome_measure", {
        "patient_id": patient_id, "assessment_date": due.isoformat() if due else None,
        "notes": json.dumps(body, ensure_ascii=False)})
    return row["measure_id"]


def _decode(row: dict) -> dict | None:
    try:
        body = json.loads(row["notes"])
    except (TypeError, ValueError):
        return None
    due = row.get("assessment_date")
    return {**body, "id": row["measure_id"], "patient_id": row["patient_id"],
            "due": date.fromisoformat(due[:10]) if due else None}


def items(kind: str, patient_id: int | None = None, doctor_id: int | None = None, status: str | None = None,
          due_by: date | None = None) -> list[dict]:
    """Our items of one kind, oldest first, filtered as asked."""
    sql = ("SELECT measure_id, patient_id, assessment_date, notes FROM patients_outcome_measure "
           "WHERE notes LIKE :p")
    params = {"p": f'{_PREFIX}"{kind}"%'}
    if patient_id is not None:
        sql += " AND patient_id = :pid"
        params["pid"] = patient_id
    if due_by is not None:
        sql += " AND assessment_date <= :due"
        params["due"] = due_by.isoformat()
    out = [i for i in (_decode(r) for r in eh.select(sql + " ORDER BY measure_id", **params)) if i]
    return [i for i in out if (doctor_id is None or i.get("doctorId") == doctor_id)
            and (status is None or i.get("status") == status)]


def get_item(item_id: int) -> dict | None:
    row = eh.get_row("patients_outcome_measure", item_id)
    item = _decode(row) if row else None
    return item if item and str(row["notes"]).startswith(_PREFIX) else None


def update_item(item: dict, **changes) -> dict:
    """Merges changes into the item's JSON and saves it."""
    body = {k: v for k, v in item.items() if k not in ("id", "patient_id", "due")}
    body.update(changes)
    eh.update("patients_outcome_measure", item["id"], {"notes": json.dumps(body, ensure_ascii=False)})
    return {**item, **changes}


def fmt_due(d: date | None) -> str:
    return f"{d.strftime('%A, %B')} {d.day}" if d else "no due date"


def questionnaire_message(doctor: str, patient_id: int) -> str:
    """What the patient is told when a questionnaire is ready (sent by the scheduler or the care agent)."""
    return (f"{doctor} sent you a short follow-up questionnaire. Open the clinic's feedback app and enter your "
            f"patient ID ({patient_id}) to answer it.")
