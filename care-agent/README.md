# Care Agent

The bridge between the two apps. It watches the eHospital `patient_feedback`
table (both apps write there) and acts on every **urgent** case, meaning one
judged an emergency when the patient wrote it, without waiting for anyone:

1. **Books the soonest appointment.** That's the patient's family doctor,
   unless another General Medicine doctor has an opening at least a day
   sooner. The slot is at least an hour away, within the scheduler's clinic
   hours, and never at a time the patient already has an appointment. If the
   patient already has an appointment and a new one wouldn't be at least a
   day sooner, it keeps that one instead of booking another.
2. **Notifies the doctor.** It adds a "URGENT follow-up" task to their
   eHospital to-do list (`doctor_tasks`). The appointment is in their
   schedule (ask the scheduler "show my schedule").
3. **Notifies the patient.** It sends an urgent message and email (`notify_patient`)
   with the time, repeating: if this is an emergency, call 911 now and don't
   wait for this appointment. The message appears in the patient's chat in
   either app within about 20 seconds (both pages check for it), and the
   appointment shows in "show my appointments".

**Care-plan reminders.** It also keeps doctors' care plans moving, each
reminder sent once, by chat message and email:
- a task when it falls due and isn't done;
- a follow-up on its date if the patient hasn't booked it (once they book
  with that doctor, it's marked done by itself);
- a questionnaire on its send date.

**If no slot is free in the next 14 days,** nothing is booked. The patient's
chat shows: don't wait; if this is an emergency, call 911 or go to the
nearest emergency department now, otherwise call your doctor's office right
away. Their family doctor gets an urgent "call this patient today" task.

One booking per chat: several urgent messages in one conversation are one
case. The patient was already told to call 911 when they wrote the
feedback; the appointment is a follow-up, never a substitute.

## Running it

It starts automatically: both `cdss-scheduling\start.bat` and
`patient-feedback\start.bat` launch it in a "Care Agent" window, and only
one copy runs at a time (it holds local port 8002). To run it on its own,
double-click `start.bat` here.

It uses the scheduler's Python venv and `cdss-scheduling\.env`, because it
books through the scheduler's code (same clinic hours and clash checks). It
checks for new feedback every 15 seconds. Progress is kept in
`.agent_state.json` (local, not in git). On its first run it starts from the
newest feedback, so old cases are never acted on.

## Why rules, not an LLM

Who and when to book are safety decisions, so they're fixed rules you can
read in `agent.py`. The urgency itself was already judged by the app that
took the feedback (AI model plus a keyword backstop).

## Tests

Offline, eHospital faked:

```
cd care-agent
& "$env:LOCALAPPDATA\ehospital-project\cdss-venv\Scripts\python.exe" -m pytest tests
```

## Trying it

With the agent running, send an emergency in the feedback app for a demo
patient (e.g. patient `1`, "I have chest pain right now"). Within about 15
seconds the agent window logs the booking. Then log in to the scheduler as
`patient1@demo.local` ("show my appointments") or `dr.mcclure@demo.local`
("show my schedule"). The database is shared with other teams: delete the
test appointment, task and messages afterwards.
