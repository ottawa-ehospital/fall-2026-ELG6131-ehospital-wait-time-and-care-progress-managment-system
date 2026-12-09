r"""
Create the demo logins for the scheduling assistant in the eHospital `users`
table, linked to existing eHospital doctors and patients. Safe to re-run:
emails that already exist are skipped. Writes only `users` rows.

    cd cdss-scheduling\backend
    & "$env:LOCALAPPDATA\ehospital-project\cdss-venv\Scripts\python.exe" ..\..\database\seed_demo_accounts.py

Testing phase only: the passwords below are public.
"""
import os
import sys

import bcrypt

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "cdss-scheduling", "backend"))

import ehospital as eh  # noqa: E402

DOCTOR_PASSWORD = "DemoDoctor2026!"
PATIENT_PASSWORD = "DemoPatient2026!"

# (role, eHospital id, email). Doctor 1 is the family doctor of patients 1-4.
ACCOUNTS = [
    ("doctor", 1, "dr.mcclure@demo.local"),     # General Medicine
    ("doctor", 4, "dr.petersen@demo.local"),    # Cardiology
    ("doctor", 5, "dr.williams@demo.local"),    # Dermatology
    ("doctor", 8, "dr.thomas@demo.local"),      # Neurology
    ("doctor", 2, "dr.willis@demo.local"),      # Pediatrics
    ("patient", 1, "patient1@demo.local"),
    ("patient", 2, "patient2@demo.local"),
]

for role, record_id, email in ACCOUNTS:
    table, key = ("doctors_registration", "doctor_id") if role == "doctor" else ("patients_registration", "patient_id")
    record = eh.get_row(table, record_id)
    if not record:
        print(f"skip {email}: no {table} row {record_id}")
        continue
    if eh.select("SELECT user_id FROM users WHERE LOWER(email) = :e", e=email):
        print(f"exists {email} ({record['name']})")
        continue
    password = DOCTOR_PASSWORD if role == "doctor" else PATIENT_PASSWORD
    eh.create("users", {"username": f"cdss-{role}-{record_id}", "email": email,
                        "password_hash": bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode(),
                        "role": role, "status": "active"})
    print(f"created {email} -> {record['name']}")
