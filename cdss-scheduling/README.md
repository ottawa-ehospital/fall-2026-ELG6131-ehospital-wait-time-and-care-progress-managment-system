# CDSS Scheduling Assistant

Text and voice assistant for booking, moving and cancelling clinic
appointments, with patient feedback triage, and doctors' care plans (tasks,
follow-ups, questionnaires) for their patients. FastAPI backend, Next.js
frontend, the course's eHospital database (through its API, see
`../database/`), and OpenAI for understanding requests and for voice.

It is a scheduling assistant, not a medical advisor: it never gives medical
advice, and it shows emergency guidance (911, 9-8-8, Poison Centre, 811) when
a message describes urgent symptoms. Questions outside its job get pointed
to the right place (front desk, pharmacy, 811, 9-8-8).

## What you can say

| Patients | Doctors |
|---|---|
| "Book me with my family doctor next Tuesday" · "earliest dermatologist" · "I've had a rash, who should I see?" | "Show my schedule for next week" · "Show my appointments" |
| "Move my appointment to Monday" · "The new time doesn't work, can I pick another?" | "Move Jane Doe's Friday appointment to Monday" (patient is told by message and email) |
| "Cancel my appointment on Friday" · "Show my appointments" | "Cancel Jane Doe's appointment" |
| "What are my tasks?" · "I've done task 1" | "Give Jane Doe a task: walk 20 minutes every day until Friday" |
| "Book my follow-up" · "Do I have a follow-up?" | "Jane Doe needs a follow-up 3 days after her surgery" |
| "What's my patient ID?" · "What do I need to bring?" | "Send Jane Doe a follow-up questionnaire 2 days after her appointment" |
| "Since my new pills I get dizzy" (feedback to the care team) | "Show patient feedback" · "Show Jane Doe's care plan" |

Anything a doctor sends a patient is read back for a yes/no first. Patients
answer questionnaires in the feedback app (the scheduler tells them how).

## Structure

```
backend/
  main.py              FastAPI app: endpoints, validation, rate limits, chat pipeline
  chatbot_services.py  Intent prompt and every action (book, cancel, reschedule, feedback, doctor tools)
  specialties.py       Specialty and body-area tables, emergency wording, input parsing
  ehospital.py         eHospital database API client
  ehospital_db.py      Accounts, slots, appointments, feedback, notify_patient on eHospital
  care_plan.py         Tasks, follow-ups, questionnaires (eHospital patients_outcome_measure)
  notify.py            Email to patients (SMTP, or the local .outbox folder)
  chat_state.py        Conversation state (in memory)
  llm_client.py        OpenAI calls
  voice_session.py     Short-lived voice session keys (the real key never reaches the browser)
  tests/               Offline tests
frontend/src/
  app/page.tsx                 Shared text/voice transcript
  auth/                        Login, signup, session handling
  components/chat.tsx          Text chat
  components/voice-capture.tsx Voice mode (OpenAI Realtime API over WebRTC)
```

## Setup (Windows)

1. Database: nothing to set up (see [database/README.md](../database/README.md)).
2. Settings: put the `.env` file supplied by the team in this folder, or
   copy `.env.example` to `.env` and fill it in. `start.bat` creates
   `frontend\.env.local` from its template if it is missing.
3. Backend, from this folder:
   ```
   python -m venv "$env:LOCALAPPDATA\ehospital-project\cdss-venv"
   & "$env:LOCALAPPDATA\ehospital-project\cdss-venv\Scripts\python.exe" -m pip install -r backend\requirements.txt
   ```
4. Frontend, from `frontend\`: `npm.cmd install`
5. Run: double-click `start.bat`, then open http://localhost:3000

**Email to patients** (optional): set `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`,
`SMTP_PASSWORD` and `EMAIL_FROM` in `.env` (see `.env.example`; Gmail works
with an app password). Without them, emails are saved to `backend\.outbox\`,
which is also where emails to `@demo.local` accounts always go.

Use `npm.cmd` rather than `npm` in PowerShell (the default execution policy
blocks `npm.ps1`).

Tests: `cd backend`, then `& "$env:LOCALAPPDATA\ehospital-project\cdss-venv\Scripts\python.exe" -m pytest tests`.

## Demo accounts

See [database/README.md](../database/README.md): `patient1@demo.local` /
`DemoPatient2026!` (family doctor: Dr. Mcclure) and `dr.mcclure@demo.local` /
`DemoDoctor2026!`, among others. You can also sign up as a patient. New doctor
signups can log in once their `users` row's `status` is set to `active`.

Bookable hours are fixed: Monday to Friday, 9:00 to 17:00 (Ottawa), 30-minute
slots, up to 8 weeks ahead. Doctors can view their schedule and cancel or
move appointments; blocking time and opening extra hours aren't available on
eHospital (no availability table).
