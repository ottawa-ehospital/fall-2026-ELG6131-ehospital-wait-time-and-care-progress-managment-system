# eHospital Project

Team: Hadil AlJabari and Faris Mahmoud. University of Ottawa, Fall 2026:
BMG5111 eHealth (scheduling assistant) and BMG5109 Robotic Surgery (patient
feedback and risk analysis).

## How to run

You need Windows 10 or 11 with:

- Python 3.10 or newer, added to PATH (tick "Add python.exe to PATH" in the
  installer)
- Node.js 18.18 or newer (the LTS version from nodejs.org)
- an internet connection: the apps use the course's eHospital database and
  OpenAI

Steps:

1. **Settings.** Each backend needs a `.env` file with the OpenAI key and
   the eHospital API address: `cdss-scheduling\.env` and
   `patient-feedback\.env`. They contain a key, so the team supplies them
   separately from the code. To make your own instead, copy the
   `.env.example` in each of those folders to `.env` and fill in the values.
2. **Scheduling assistant.** Double-click `cdss-scheduling\start.bat`. The
   first run installs everything it needs, which takes a few minutes. It
   opens windows for the backend, the frontend and the care agent, then
   opens http://localhost:3000.
3. **Feedback app.** Double-click `patient-feedback\start.bat`. It opens
   http://localhost:3001. Both apps can run at the same time; the care agent
   starts with whichever app starts first.
4. **Log in** to the scheduler with a demo account (synthetic data):
   patient `patient1@demo.local` / `DemoPatient2026!`, doctor
   `dr.mcclure@demo.local` / `DemoDoctor2026!`. More accounts are in
   [database/README.md](database/README.md). The feedback app has no login:
   type a patient ID (for example `1`) in the Patient ID field.
5. **Stop** by closing the windows that `start.bat` opened.

Things to try:

| Where | Type |
|---|---|
| Scheduler, as the patient | "Book a check-up next week", then a day from the list ("Tuesday"), a number, and "yes" |
| Scheduler, as the patient | "What's my patient ID?" |
| Feedback app, patient ID 1 | "Since starting my new pills I've been dizzy every morning" |
| Scheduler, as the doctor | "Show my schedule", then "Show patient feedback" |

If something goes wrong: "Python not found" means Python isn't installed or
isn't on PATH. "Missing .env" means step 1 is not done. If a page never
loads and the frontend window shows a Turbopack error about path length,
the project folder is too deep for Windows: move it to a short path such as
`C:\ehospital-project` and start again. Otherwise, close all the windows from
an earlier run and start again.

## About the project

Patient scheduling and patient feedback (with risk analysis) as connected
parts of one eHealth platform, for BMG5111 eHealth. All three components use
the course's eHospital database (through its API) and one OpenAI key.

**[CHANGELOG.md](CHANGELOG.md)** tells the whole story: what was built in
each phase, the design decisions, and what testing caught.

The project spans two courses: **BMG5111 eHealth** covers the CDSS
scheduling assistant, and **BMG5109 Robotic Surgery** covers patient
feedback and risk analysis. The care agent links the two.

| Folder | What it is | Ports |
|---|---|---|
| [`cdss-scheduling/`](cdss-scheduling/) | Text and voice assistant. Patients book, move and cancel appointments, see their doctor's tasks and book follow-ups. Doctors see their schedule, reschedule and cancel, review patient feedback, and give patients tasks, follow-ups and questionnaires. | frontend 3000, backend 8000 |
| [`patient-feedback/`](patient-feedback/) | Patient feedback with risk analysis: AI summary, severity and emergency check per conversation, urgent messages to the doctor, follow-up questionnaires, and an automatic prescription risk scan every 30 s. | frontend 3001, backend 8001 |
| [`care-agent/`](care-agent/) | The bridge: books the soonest appointment for any emergency, notifies patient and doctor, and sends care-plan reminders. Starts automatically with either app. | port 8002 (lock only) |
| [`database/`](database/) | How the apps use the eHospital database, demo accounts | |
| `archive/` | Original project zips, kept for reference (not in git) | |

Testing phase only: all data is synthetic. The eHospital database is shared
with other teams and has no access control; see
[database/README.md](database/README.md).

## What it does

**For patients**
- Book, reschedule or cancel by chat or voice, in plain language. The
  assistant suggests the right kind of doctor from where the problem is, and
  confirms every booking first. It never gives medical advice.
- Tell the clinic how their care is going. AI checks every conversation for
  severity and emergencies; emergencies get 911 guidance immediately, and
  severe cases reach the doctor.
- Get their doctor's tasks, follow-up requests and questionnaires by chat
  and email; answer questionnaires in the feedback app.
- Questions outside the assistants' job (billing, refills, test results,
  unrelated topics) are pointed to the right place.

**For doctors**
- See their schedule and appointments; cancel or move an appointment (the
  patient is told and can pick another time).
- Review patient feedback, most urgent first, one case per conversation,
  key findings in bold.
- Give a patient a task, ask for a follow-up N days after a surgery or
  appointment, or send a follow-up questionnaire; see each patient's care
  plan.
- Urgent alerts in their eHospital inbox for severe feedback, emergencies,
  risky prescriptions and worrying questionnaire answers.

**Automatically (care agent)**
- Any emergency: the soonest appointment is booked, the doctor gets an
  urgent task, the patient is told (and still told to call 911).
- Reminders: tasks when due, follow-ups not yet booked, questionnaires on
  their send date.

### Added after the MVP (November)

Chatbots staying on topic, email notifications, doctor rescheduling with
patient choice, doctor-assigned tasks, follow-ups, and follow-up
questionnaires. Details in [CHANGELOG.md](CHANGELOG.md#phase-2-post-mvp-features-nov-16).

## Setup

**Settings:** see "How to run", step 1. The `.env` files hold the OpenAI key,
the eHospital API address and the login secret: never commit them to a
public repository. The eHospital API has no authentication.

**Database:** nothing to set up. The demo logins already exist (see
[database/README.md](database/README.md)).

**Each app** has its own setup and launcher. See its README:
[cdss-scheduling](cdss-scheduling/README.md),
[patient-feedback](patient-feedback/README.md).
Then double-click `start.bat` inside the app's folder. The two apps use
different ports, so both can run at once. Either one also starts the care
agent. On first run it installs what's missing: the Python venv goes to
`%LOCALAPPDATA%\ehospital-project\` (outside the project, to keep this folder
small), `node_modules` into each frontend.

**Email (optional):** SMTP settings in `cdss-scheduling\.env`; without them,
emails are saved to `cdss-scheduling\backend\.outbox\` (see the scheduler's
README).

## Tests

239 offline tests: the database and OpenAI are replaced with fakes, and any
real eHospital call fails the test.

```
cd cdss-scheduling\backend;  & "$env:LOCALAPPDATA\ehospital-project\cdss-venv\Scripts\python.exe" -m pytest tests
cd patient-feedback\backend; & "$env:LOCALAPPDATA\ehospital-project\feedback-venv\Scripts\python.exe" -m pytest tests
cd care-agent;               & "$env:LOCALAPPDATA\ehospital-project\cdss-venv\Scripts\python.exe" -m pytest tests
```

## Known limits and next steps

Feature-complete for the course (November 2026). These are known and
planned; none of them stops the project from running.

- **Email is not really sent.** Without a mail account in `.env`, every
  email to a patient is saved as a file in `cdss-scheduling\backend\.outbox\`
  (open one to see it). Sending for real needs an SMTP account, and the
  patient's consent before health information goes by email (PHIPA).
- **Double booking is possible in a rare case.** Two bookings for the same
  slot in the same instant can both succeed: the eHospital database has no
  transactions or unique index to stop it.
- **Doctors can't block time or set their hours.** Free times come from
  fixed clinic hours (Monday to Friday, 9 to 5) because eHospital has no
  availability table.
- **Synthetic data only.** The eHospital API has no authentication; real
  patient data would need it, plus PIPEDA and PHIPA compliance.
