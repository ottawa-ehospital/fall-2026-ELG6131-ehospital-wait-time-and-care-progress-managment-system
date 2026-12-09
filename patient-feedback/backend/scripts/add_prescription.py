r"""
Add a test prescription to the eHospital database, to try the automatic
risk scan.

    cd backend
    & "$env:LOCALAPPDATA\ehospital-project\feedback-venv\Scripts\python.exe" scripts\add_prescription.py PATIENT_ID DOCTOR_ID MEDICINE DOSAGE [NOTES]

    e.g. ... scripts\add_prescription.py 1 1 Warfarin "50 mg daily" "with aspirin 325 mg"

The running service picks it up within 30 seconds; risky prescriptions appear
in patient_feedback, in the CDSS doctor's "show patient feedback", and as an
urgent message to the prescribing doctor. The database is shared with other
teams: delete test rows when done.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import database as db  # noqa: E402

if len(sys.argv) not in (5, 6):
    sys.exit(__doc__)
row = db.add_prescription(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], sys.argv[4],
                          sys.argv[5] if len(sys.argv) == 6 else None)
print(f"Added prescription {row['prescription_id']} for patient {row['patient_id']} at {row['issued_on']}")
