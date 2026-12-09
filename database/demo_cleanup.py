r"""
Clean the shared eHospital database after a live demo or test: removes only
the rows our apps created since a baseline, by exact id. Other teams' rows
are listed and left alone.

    cd cdss-scheduling\backend
    $py = "$env:LOCALAPPDATA\ehospital-project\cdss-venv\Scripts\python.exe"
    & $py ..\..\database\demo_cleanup.py baseline     # before the demo
    & $py ..\..\database\demo_cleanup.py list         # after: what would go
    & $py ..\..\database\demo_cleanup.py delete       # after: remove it

A row counts as ours when it carries our marks (see database/README.md):
tagged feedback/care-plan JSON, "From the clinic's care team:" messages, our
doctor alerts and agent tasks, accounts named cdss-*, and appointments on our
half-hour grid for a patient our apps touched (plus the "New appointment
booked" message eHospital's trigger writes for each). The 7 demo logins are
never deleted.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "cdss-scheduling", "backend"))

import ehospital as eh  # noqa: E402

BASELINE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".demo_baseline.json")
DEMO_LOGINS = {"dr.mcclure@demo.local", "dr.petersen@demo.local", "dr.williams@demo.local", "dr.thomas@demo.local",
               "dr.willis@demo.local", "patient1@demo.local", "patient2@demo.local"}
TABLES = {  # table: id column
    "users": "user_id", "patients_registration": "patient_id", "appointments": "appointment_id",
    "patient_feedback": "feedback_id", "message_pat_to_doctor": "message_id", "message_doctor_to_pat": "message_id",
    "doctor_tasks": "task_id", "patients_outcome_measure": "measure_id",
    "patients_outcome_measure_detail": "detail_id", "prescription": "prescription_id",
}
# Deleted in this order: children before parents
ORDER = ["patients_outcome_measure_detail", "patients_outcome_measure", "patient_feedback", "message_doctor_to_pat",
         "message_pat_to_doctor", "doctor_tasks", "prescription", "appointments", "users", "patients_registration"]


def new_rows(table: str, since: int) -> list[dict]:
    return eh.select(f"SELECT * FROM {table} WHERE {TABLES[table]} > :b ORDER BY {TABLES[table]}", b=since)


def plan(base: dict) -> tuple[dict, dict]:
    """(ours, others): ids per table, created since the baseline."""
    rows = {t: new_rows(t, base[t]) for t in TABLES}
    ours = {t: [] for t in TABLES}
    others = {t: [] for t in TABLES}

    accounts = [u for u in rows["users"] if str(u["username"]).startswith("cdss-") and u["email"] not in DEMO_LOGINS]
    new_patients = {int(u["username"].rsplit("-", 1)[1]) for u in accounts if u["username"].startswith("cdss-patient-")}
    # Patients our apps touched in this window: new signups, plus anyone our tagged rows name
    touched = set(new_patients)
    for f in rows["patient_feedback"]:
        if str(f["feedback_message"] or "").startswith('{"source": "ehospital-project"'):
            touched.add(json.loads(f["feedback_message"]).get("patientId"))
    touched |= {m["patient_id"] for m in rows["message_doctor_to_pat"]
                if str(m["message"] or "").startswith("From the clinic's care team:")}
    touched |= {m["patient_id"] for m in rows["patients_outcome_measure"]
                if str(m["notes"] or "").startswith('{"source": "ehospital-project"')}

    def mark(table, row, is_ours):
        (ours if is_ours else others)[table].append(row[TABLES[table]])

    for u in rows["users"]:
        mark("users", u, u in accounts)
    for p in rows["patients_registration"]:
        mark("patients_registration", p, p["patient_id"] in new_patients)
    our_appts = set()
    for a in rows["appointments"]:
        on_grid = bool(a["datetime"]) and a["datetime"][14:19] in ("00:00", "30:00")
        is_ours = on_grid and a["patient_id"] in touched
        if is_ours:
            our_appts.add((a["patient_id"], a["datetime"][:16].replace("T", " ")))
        mark("appointments", a, is_ours)
    for f in rows["patient_feedback"]:
        mark("patient_feedback", f, str(f["feedback_message"] or "").startswith('{"source": "ehospital-project"'))
    for m in rows["message_doctor_to_pat"]:
        mark("message_doctor_to_pat", m, str(m["message"] or "").startswith("From the clinic's care team:"))
    for m in rows["message_pat_to_doctor"]:
        text = str(m["message"] or "")
        trigger = text.startswith("New appointment booked on ") and (m["patient_id"], text[26:42]) in our_appts
        mark("message_pat_to_doctor", m, trigger or text.startswith(("[Patient feedback", "[Prescription",
                                                                     "[Follow-up questionnaire")))
    for t in rows["doctor_tasks"]:
        mark("doctor_tasks", t, str(t["description"] or "").startswith(("URGENT follow-up for patient", "URGENT: call patient")))
    our_measures = set()
    for m in rows["patients_outcome_measure"]:
        is_ours = str(m["notes"] or "").startswith('{"source": "ehospital-project"')
        if is_ours:
            our_measures.add(m["measure_id"])
        mark("patients_outcome_measure", m, is_ours)
    for d in rows["patients_outcome_measure_detail"]:
        mark("patients_outcome_measure_detail", d, d["measure_id"] in our_measures)
    for r in rows["prescription"]:
        mark("prescription", r, r["patient_id"] in touched)
    return ours, others


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
    if cmd == "baseline":
        base = {t: eh.select(f"SELECT MAX({c}) AS m FROM {t}")[0]["m"] or 0 for t, c in TABLES.items()}
        json.dump(base, open(BASELINE, "w"))
        print("Baseline saved:", base)
        return
    if not os.path.exists(BASELINE):
        sys.exit("No baseline: run 'baseline' before the demo.")
    base = json.load(open(BASELINE))
    ours, others = plan(base)
    for t in ORDER:
        if ours[t] or others[t]:
            print(f"{t}: ours {ours[t]}" + (f" | other teams', leaving: {others[t]}" if others[t] else ""))
    if not any(ours.values()):
        print("Nothing of ours to remove.")
    if cmd == "delete":
        for t in ORDER:
            for i in ours[t]:
                eh.delete(t, i)
        left = {t: [i for i in ours[t] if eh.get_row(t, i)] for t in ORDER}
        print("Deleted. Still present:", {t: v for t, v in left.items() if v} or "none")


if __name__ == "__main__":
    main()
