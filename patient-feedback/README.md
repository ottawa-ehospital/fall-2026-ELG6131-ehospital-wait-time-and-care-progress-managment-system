# Patient Feedback

Patients send feedback about their care; each message is triaged by AI
(summary, type, severity, emergency check) and stored in the eHospital
`patient_feedback` table. Severe and emergency cases are sent as urgent
messages to the patient's family doctor. A background job reviews newly
issued prescriptions every 30 seconds and flags risky ones to the
prescribing doctor the same way.

FastAPI backend, Next.js frontend (same components as cdss-scheduling),
the eHospital database (`../database/`) and OpenAI. Adapted from the
2025-fall-patient-message-prioritization project (original zip in
`../archive/`).

Doctors see the results in the CDSS assistant ("show patient feedback").

It is also where patients answer **follow-up questionnaires** their doctor
set in the scheduler: entering a patient ID with a due questionnaire opens
it as a form, and the answers go through the same risk analysis.

Messages that aren't feedback about the patient's care (medical questions,
booking, billing, refills, test results, unrelated topics) get a reply
pointing to the right place and aren't stored, unless they're worrying.

## Structure

```
backend/
  main.py        API and the prescription scan:
                   POST /chatbot/                         feedback (triage, storage, doctor alerts)
                   GET  /questionnaires/{patient_id}      the patient's due questionnaires
                   POST /questionnaires/{id}/answers      answers (stored, triaged, doctor alerted)
                   GET  /care-messages/{patient_id}       clinic messages for the patient's chat
                   POST /realtime/session, GET /health
  voice_session.py  Short-lived voice keys (mirrors cdss-scheduling)
  triage.py      OpenAI analysis of feedback and prescriptions
  ehospital.py   eHospital database API client (copy of cdss-scheduling's)
  database.py    eHospital access
  scripts/add_prescription.py   Add a test prescription to try the scan
  tests/         Offline tests
frontend/src/
  app/page.tsx                 Shared text/voice transcript and patient ID
  components/chat.tsx          Text chat (patient ID field in the header)
  components/voice-capture.tsx Voice mode, same as cdss-scheduling
  components/questionnaire.tsx Follow-up questionnaire form
  lib/api.ts                   Backend calls
```

## Setup (Windows)

1. Database: nothing to set up (see [database/README.md](../database/README.md)).
2. Settings: put the `.env` file supplied by the team in this folder, or
   copy `.env.example` to `.env` and fill it in. `start.bat` creates
   `frontend\.env.local` from its template if it is missing.
3. Backend, from this folder:
   ```
   python -m venv "$env:LOCALAPPDATA\ehospital-project\feedback-venv"
   & "$env:LOCALAPPDATA\ehospital-project\feedback-venv\Scripts\python.exe" -m pip install -r backend\requirements.txt
   ```
4. Frontend, from `frontend\`: `npm.cmd install`
5. Run: double-click `start.bat`, then open http://localhost:3001

Tests: `cd backend`, then `& "$env:LOCALAPPDATA\ehospital-project\feedback-venv\Scripts\python.exe" -m pytest tests`.

## Trying it

- **Feedback:** enter an eHospital patient ID (e.g. `1`, whose family
  doctor is the demo doctor Dr. Mcclure) and describe how treatment is
  going. The reply shows the triage result. The database is shared with
  other teams: test rows and doctor messages stay there until deleted.
- **Questionnaire:** as a doctor in the scheduler, "Send Larry Gonzalez a
  follow-up questionnaire today", then "yes". Enter patient ID `1` here and
  the form opens.
- **Prescription scan:** with the app running,
  ```
  cd backend
  & "$env:LOCALAPPDATA\ehospital-project\feedback-venv\Scripts\python.exe" scripts\add_prescription.py 1 1 Warfarin "50 mg daily" "with aspirin 325 mg"
  ```
  Within 30 seconds the backend window logs the result, and a risky
  prescription is stored as severe feedback and messaged to the prescriber.

## Behaviour

- Severity is `true`, `false`, or `null` ("not assessed") when the AI call
  fails. Not assessed is flagged for review, never treated as safe.
- Severe, not-assessed and emergency cases are logged at critical level and
  sent to the family doctor's eHospital inbox (`message_pat_to_doctor`,
  `is_urgent = 1`), once per chat plus again for an emergency. Without a
  family doctor the reply says the care team will review it instead.
  Doctors also see them in the CDSS assistant.
- Only severe or not-assessed prescriptions are stored; safe ones are logged.
- The scan resumes from `backend/.last_prescription_scan` (local, not in git).
  On first run it starts from the current time.
