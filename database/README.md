# Database: eHospital

Both apps use the course's eHospital database (MySQL, schema `DEV01`) through
its REST API:

the address the course provides, set as `EHOSPITAL_API_URL` in each app's
`.env` (`cdss-scheduling\.env`, `patient-feedback\.env`). It is kept out of
this repository on purpose: the API has no authentication, so anyone with
the address could read or change the shared course database.

- `GET /tables`: every table with its columns. `POST /sql/select`: one
  read-only `SELECT`, values passed as `replacements`. `GET/POST/PUT/DELETE
  /table/<name>[/<id>]`: single-row reads and writes.
- **No authentication, no transactions.** Anyone with the URL can read or
  delete anything, and the database is **shared with other teams**. Testing
  phase, synthetic data only. Never put real patient data here.
- Datetimes are stored as UTC.

The client is `backend/ehospital.py` in each app (two copies, kept in step).
Supabase is no longer used; its schema and migrations are in git history
before 2026-10-01.

## Tables used

| Table | Used for |
|---|---|
| `patients_registration` | Patients. One `name` field; `family_doctor_id` = the family doctor. Signup adds a row (needs `dob`, `gender`, `contact_info`). |
| `doctors_registration` | Doctors. `specialty` is one of General Medicine, Cardiology, Dermatology, Neurology, Pediatrics. |
| `users` | Login accounts. Ours have username `cdss-patient-<patient_id>` / `cdss-doctor-<doctor_id>` (the only link to a patient/doctor), bcrypt `password_hash`, and `status` `active` (or `inactive` = doctor awaiting verification). Other teams' rows can't log in to our apps. |
| `appointments` | Bookings: `patient_id`, `doctor_id`, `datetime`, `status` = `Scheduled`, `Cancelled` or `Completed`, the only values eHospital's CHECK constraint allows (who cancelled is told to the patient by message instead). |
| `patient_feedback` | Feedback and prescription flags. No patient column, so our rows keep details as JSON in `feedback_message`, starting `{"source": "ehospital-project", ...}` (patientId, sessionId, message, summary, feedbackType, isSevere, urgent). `alert_required` = 1 for severe / not assessed; `alert_reason` and `condition_update` hold the summary. |
| `message_pat_to_doctor` | Urgent messages (`is_urgent = 1`) to the patient's family doctor for severe or emergency feedback, and to the prescribing doctor for risky prescriptions. |
| `doctor_tasks` | The care agent's "URGENT follow-up" task for the booked doctor (`status` Pending, `due_date` = appointment day). |
| `message_doctor_to_pat` | Every message to a patient (`ehospital_db.notify_patient`, which also emails it): the care agent's urgent booking or "get help now", the clinic cancelling or moving an appointment, a new task, follow-up or questionnaire, and reminders. Text starts "From the clinic's care team: "; both apps show unread ones in the patient's chat and mark them `read`. |
| `patients_outcome_measure` | Care-plan items a doctor sets (`care_plan.py`): tasks, follow-ups and questionnaires. `assessment_date` = due or send date; `notes` = JSON starting `{"source": "ehospital-project", "kind": "task"\|"follow_up"\|"questionnaire"`, with the doctor, text, status, questions and answers. Otherwise only placeholder rows from eHospital's seed. |
| `patients_outcome_measure_detail` | Questionnaire answers, one row per question (`attribute_name` = question, `value` = answer, both cut to 255 characters; the full answers are in the item's notes). |
| `surgical_history` | Read for "follow-up N days after her surgery": the patient's latest `surgery_date`. |
| `prescription` | Read by the risk scan (`medicine_name`, `dosage`, dates, `notes`, `issued_on`). |

## Things to know

- **A trigger writes a message for every appointment.** Inserting into
  `appointments` (by any team) also creates a "New appointment booked on …"
  row in `message_pat_to_doctor`. Cleaning up a test booking means deleting
  that message too.
- **Cleaning up after a live test:** `demo_cleanup.py` does all of this
  (`baseline` before, `list` then `delete` after). By hand: record the newest id of each table
  first, then delete only the new rows that belong to the test (by id,
  children before parents), and check every table is back to its baseline.
  Our rows are recognisable: feedback and care-plan JSON starting
  `{"source": "ehospital-project"`, patient messages starting "From the
  clinic's care team:", doctor alerts starting "[Patient feedback",
  "[Prescription" or "[Follow-up questionnaire", agent tasks starting
  "URGENT", and appointments on our half-hour grid (other teams' have
  seconds in their times).
- **Last full cleanup: 2026-11-25.** Only the demo logins below (and the
  owner's own test login) remain from our apps.

## What eHospital doesn't have

- **Availability.** Slots are generated from fixed clinic hours (Monday to
  Friday, 9:00 to 17:00 Ottawa time, 30 minutes, 8 weeks ahead). Every
  doctor is bookable then except where an appointment already is. Doctors
  can't block time or open extra hours.
- **Booking protection.** Booking checks for a clash and then inserts; two
  bookings of the same slot in the same instant can both succeed. A unique
  `(doctor_id, datetime)` index on eHospital would fix it.
- **Conversation state** is kept in the scheduling backend's memory.

## Demo accounts

`seed_demo_accounts.py` creates logins for existing eHospital records (safe
to re-run, writes only `users` rows):

| Email | Password | Who |
|---|---|---|
| `dr.mcclure@demo.local` | `DemoDoctor2026!` | Makayla Mcclure, General Medicine, family doctor of patients 1-4 |
| `dr.petersen@demo.local` | `DemoDoctor2026!` | Scott Petersen, Cardiology |
| `dr.williams@demo.local` | `DemoDoctor2026!` | Julie Williams, Dermatology |
| `dr.thomas@demo.local` | `DemoDoctor2026!` | Robert Thomas, Neurology |
| `dr.willis@demo.local` | `DemoDoctor2026!` | Robin Willis, Pediatrics |
| `patient1@demo.local` | `DemoPatient2026!` | Larry Gonzalez (patient 1) |
| `patient2@demo.local` | `DemoPatient2026!` | Amber Fox (patient 2) |

A doctor who signs up in the app can log in once an administrator sets their
`users` row's `status` to `active` (`PUT /table/users/<user_id>`).
