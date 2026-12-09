# Project history

The eHospital platform for BMG5111 eHealth, from inherited code to the
final version. Each phase lists what was built, the design decisions worth
explaining, and what testing caught. Dates are 2026.

## At a glance

| | |
|---|---|
| Components | Scheduling assistant (CDSS), patient feedback with risk analysis, care agent (the bridge) |
| Database | The course's eHospital database (MySQL behind a REST API), shared with other teams |
| AI | OpenAI: intent understanding, feedback triage, prescription risk, voice (Realtime API) |
| Automated tests | 239 (scheduler 193, feedback 29, care agent 17), all offline; any real database call fails a test |
| Live end-to-end tests | 2 full runs on the real database and AI (Oct 2, also in the browser; Nov 16); every test row deleted after |
| Safety rule throughout | The assistants never give medical advice; emergencies always get 911 / 9-8-8 / Poison Centre guidance first |

## Phase 0: making the inherited code work (Sep 25)

The CDSS scheduler was inherited and could not run on any machine. It was
made runnable, then reviewed seven ways (security, privacy, clinical safety,
booking logic, doctor tools, database, frontend), and every finding fixed:
a cross-patient session leak, missing doctor verification, medical advice
slipping through, red-flag detection that misfired on "no chest pain",
reschedules that cancelled without rebooking, a critical Next.js
vulnerability, and more. Each fix has a test.

## Phase 1: MVP (Sep 27 – Oct 7)

**Patient feedback with risk analysis** (`patient-feedback/`, Sep 28).
Ported from the 2025 patient-message-prioritization project, minus its bugs
(it guessed a random patient ID, and an AI failure counted as "not severe").
- One AI call per message: summary, type, severity, emergency check.
- A failed AI call is "not assessed, please review", never "safe".
- Everything said in one chat is one case for the doctor; a severe case
  stays severe.
- Emergencies: the AI flag is backed by a keyword list that also works when
  the AI is down, aware of negations ("no chest pain") and past history.
- Prescriptions are screened every 30 seconds; risky ones flagged.

**Moving to eHospital** (Oct 1). The professor supplied the eHospital API.
Both apps moved off Supabase onto it. Its schema shaped several decisions,
documented in `database/README.md`:
- No availability table: bookable slots are generated from clinic hours
  (Mon–Fri 9–5, Ottawa) minus existing appointments.
- No link between logins and patients: our accounts are `users` rows named
  `cdss-patient-<id>`.
- No transactions: booking checks for clashes, then inserts (a known gap to
  raise with eHospital: a unique index would close it).
- Only three appointment statuses are allowed (found by testing: doctor
  cancellations were all failing).
- Doctor notifications became real: severe and emergency feedback goes to
  the family doctor's eHospital inbox.

**The care agent** (`care-agent/`, Oct 2): the bridge between the apps. It
watches feedback for emergencies and, without anyone stepping in, books the
soonest appointment (family doctor first), adds an urgent task for the
doctor, and puts a message in the patient's chat that still says to call
911. It decides with fixed, reviewable rules, not AI: who and when to book
is a safety decision. Crash-safe (never books twice, never drops an
emergency), and only one copy runs.

**What live testing caught in the MVP** (Oct 2, 45 checks on the real
database, browser and API):
- Doctor cancellations always failed (eHospital's status constraint).
- A message with no symptoms was marked an emergency, because the AI read
  old symptoms from the patient's history into the new chat. Fixed by
  judging only the current chat, with a separate check on history that can
  raise severity but never urgency.
- The care agent could get stuck forever on one case, blocking every later
  emergency. Fixed: retries capped, then the patient is told to get help.
- Friday-evening rules switched patients to another doctor for a 30-minute
  gain. Fixed with relative rules.
- A network timeout could make the agent silently drop an emergency (Oct 7).

## Phase 2: post-MVP features (Nov 16)

Six features, each built, tested and committed separately, then tested
together live.

1. **Chatbots stay on topic.** Both assistants recognise questions outside
   their job and point to the right place: billing to the front desk,
   refills to the pharmacy, test results to the doctor, mental health
   support to 9-8-8 or the family doctor, general health to Health811 (811),
   anything else declined politely. The feedback app no longer stores these
   as feedback, unless the message is worrying, which is always kept.
2. **Email notifications.** Every message to a patient is also emailed to
   their account's address: one helper (`notify_patient`) for all of them.
   Uses SMTP from `.env`; without it, emails are saved locally as files.
3. **Doctors reschedule; patients choose.** "Move Jane Doe's Friday
   appointment to Monday": the doctor picks a free time and confirms; the
   new time is booked before the old one is cancelled; the patient is told
   and can say "that doesn't work for me" to pick another time.
4. **Tasks from the doctor.** "Give Jane Doe a task: walk 20 minutes a day
   until Friday". The patient asks "what are my tasks?" and marks them done
   ("I've done task 1", "I finished the walking one"). Reminded when due.
5. **Follow-ups.** "Jane Doe needs a follow-up 3 days after her surgery"
   (surgery date read from eHospital's surgical history, or after an
   appointment, a date, or today). The patient says "book my follow-up" and
   books with that same doctor; reminded on the day if not booked; closed
   automatically once booked.
6. **Follow-up questionnaires.** "Send Jane Doe a questionnaire 2 days after
   her surgery" (standard questions, or the doctor's own). On the day, the
   patient is notified and answers it as a form in the feedback app. The
   answers go through the same risk analysis as feedback: worrying answers
   alert the doctor who sent it; an emergency gets the 911 reply and the
   care agent books an urgent appointment.

Every doctor instruction is read back for a yes/no before the patient gets
it. Tasks, follow-ups and questionnaires live in eHospital's patient-outcome
tables (`patients_outcome_measure`, one detail row per answer).

**What live testing caught** (Nov 16, 25 checks, 21 passing first time):
- When the doctor had moved an appointment, the patient's "that time
  doesn't work" found nothing: the chat still had the old date. Now it falls
  back to the patient's upcoming appointments.
- With several upcoming appointments and no hint which, the assistant took
  the soonest; it now asks.
- "Book my follow-up" ignored the day the patient picked next.
- "Never mind" didn't back out of a reschedule.
- An older bug: rescheduling "to Monday" looked for an appointment *on*
  Monday.
- The AI first filed "my stitches are itchy since the surgery" as a medical
  question (it would have been redirected and lost); the topic rules were
  tightened and re-checked.

## Demo dry run (Nov 25)

Both live demos (eHealth and Robotic Surgery) were run end to end in
Chrome and recorded as 8 GIFs. Afterwards the
cleanup tool (`database/demo_cleanup.py`) did its first real delete: 44
demo rows, all for synthetic patient Amber Fox, and the shared database was
back at the baseline taken before the demo.

What the dry run caught:
- "Book my follow-up", when it listed days, started from today instead of
  the date the doctor asked for. Fixed.
- The doctor's feedback list showed an emergency as SEVERE, like any severe
  case. Emergencies now get their own **EMERGENCY** label and come first.
- The eHealth demo asked the doctor for patient feedback on a database that
  had none; the script now has the patient leave feedback first.

## What's next

- One login across both apps (the feedback app still asks for a patient ID).
- From eHospital: a doctor availability table (doctors could block time and
  set hours), a unique booking index (no double booking), a supported link
  between logins and patients, and API authentication.
- Real email delivery needs an SMTP account, and patient consent before
  health information is emailed (PHIPA).
- Doctors' tasks from the care agent are only in eHospital's `doctor_tasks`;
  the scheduler doesn't show them yet.
