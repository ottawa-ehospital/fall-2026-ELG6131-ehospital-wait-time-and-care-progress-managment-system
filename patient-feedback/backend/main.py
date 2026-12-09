"""
Patient feedback service.

Patients send feedback about their care; each message is triaged by AI
(summary, type, severity, urgency) and stored in the eHospital database.
Severe and emergency cases are messaged to the patient's family doctor. A
background job reviews newly issued prescriptions every 30 seconds and flags
risky ones to the prescribing doctor the same way.

Adapted from the 2025-fall-patient-message-prioritization project.
"""
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

import database as db
from ehospital import EHospitalError
from red_flags import has_red_flag, says_not_urgent
from triage import triage_feedback, triage_prescription
from voice_session import create_voice_session

load_dotenv()

# Both spellings of the dev origin, as in cdss-scheduling
FRONTEND_ORIGINS = [os.getenv("FRONTEND_ORIGIN", "http://localhost:3001"), "http://127.0.0.1:3001"]
SCAN_INTERVAL_SECONDS = 30
LAST_SCAN_FILE = os.path.join(os.path.dirname(__file__), ".last_prescription_scan")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("patient-feedback")

# {told} is DOCTOR_TOLD when the patient has a family doctor to message
# (message_pat_to_doctor), otherwise CARE_TEAM_TOLD
DOCTOR_TOLD = "Your doctor will be notified."
CARE_TEAM_TOLD = "Your care team will review it."

EMERGENCY_REPLY = (
    "What you're describing may need emergency care. Please call 911 now or go to the nearest "
    "emergency department. Don't wait to hear back from the clinic. {told}\n"
    "If you're thinking about suicide or self-harm, call or text 9-8-8 (Suicide Crisis Helpline).\n"
    "For a poisoning or overdose, call Ontario Poison Centre at 1-844-764-7669."
)
REPLIES = {
    True: "Thank you for telling us. This has been flagged as a priority for your care team to review. {told} "
          "If you feel very unwell or your symptoms get worse, call 911 or go to the nearest emergency department.",
    None: "Thank you. Your feedback has been saved and flagged for your care team to review. {told}",
    False: "Thank you. Your feedback has been recorded for your care team. "
           "Please keep track of how you're feeling and let us know if anything changes.",
}
# Later messages in a chat that's already flagged, instead of repeating the whole block
ADDED_TO_SEVERE = ("Thank you, I've added that for your care team. If you feel very unwell or "
                   "your symptoms get worse, call 911 or go to the nearest emergency department.")


# Messages that aren't feedback about the patient's care are answered with
# where to go instead, and not stored as feedback
REDIRECTS = {
    "medical_question": "I can't give medical advice. For health advice, call Health811 (dial 811) any time, or "
                        "book an appointment with the clinic's scheduling assistant. In an emergency, call 911.",
    "appointment": "To book, move or cancel an appointment, please use the clinic's scheduling assistant. "
                   "I'm here to hear how your care is going.",
    "billing": "For bills, payments or insurance, please contact the clinic's front desk.",
    "prescription": "For a prescription refill, please contact your pharmacy. If it needs renewing, you can book "
                    "an appointment with your family doctor in the clinic's scheduling assistant.",
    "test_results": "Your doctor will go over test results with you. You can book an appointment in the clinic's "
                    "scheduling assistant, or contact the clinic.",
    "records": "For medical records, forms or sick notes, please contact the clinic's front desk.",
    "unrelated": "I'm the clinic's feedback assistant, so I can only take feedback about your care: how your "
                 "treatment, medication, recovery or visit has been going.",
}


class FeedbackRequest(BaseModel):
    patient_id: int = Field(gt=0)
    feedback: str = Field(min_length=1, max_length=2000)
    # One per chat in the browser: everything said in one chat is one case
    session_id: str | None = Field(default=None, max_length=100)


def split_history(rows: list[dict], session_id: str | None) -> tuple[list[dict], list[dict]]:
    """
    (this chat's earlier rows, one row per earlier chat), from rows oldest
    first. The newest row of a chat already summarises the whole chat.
    """
    current, earlier = [], {}
    for i, r in enumerate(rows):
        if session_id and r.get("session_id") == session_id:
            current.append(r)
        else:
            key = r.get("session_id") or i  # rows without a session stand alone
            earlier.pop(key, None)
            earlier[key] = r
    return current, list(earlier.values())


def notify_doctor(patient_id: int, doctor_id: int | None, text: str) -> None:
    """An urgent message to the doctor's eHospital inbox; always logged at critical level."""
    logger.critical("Flagged for patient %s: %s", patient_id, text)
    if not doctor_id:
        return
    try:
        db.message_doctor(patient_id, doctor_id, text)
    except EHospitalError as exc:
        # The feedback itself is stored and flagged either way
        logger.error("Doctor message failed: API %s", exc.status)


# ── Prescription risk scan ───────────────────────────────────────────────

def _read_last_scan() -> str:
    try:
        with open(LAST_SCAN_FILE, encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        # First run: start from now rather than re-analysing every past prescription
        now = datetime.now(timezone.utc).isoformat()
        _write_last_scan(now)
        return now


def _write_last_scan(ts: str) -> None:
    tmp = LAST_SCAN_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(ts)
    os.replace(tmp, LAST_SCAN_FILE)


def scan_prescriptions() -> int:
    """Triage prescriptions issued since the last scan. Returns how many were flagged."""
    flagged = 0
    for rx in db.prescriptions_since(_read_last_scan()):
        summary, is_severe = triage_prescription(rx["text"])
        # Store severe ones, and ones the AI couldn't assess (needs a human look)
        if is_severe is not False:
            db.save_feedback(rx["patient_id"], rx["text"], summary, "medication", is_severe)
            flagged += 1
            label = "risky" if is_severe else "not assessed, please review"
            notify_doctor(rx["patient_id"], rx["doctor_id"], f"[Prescription {label}] {summary}")
        else:
            logger.info("Prescription %s assessed as not severe", rx["id"])
        _write_last_scan(rx["issued_on"])
    return flagged


async def _scheduled_scan() -> None:
    try:
        await run_in_threadpool(scan_prescriptions)
    except Exception:  # keep the scheduler alive; the next run retries
        logger.exception("Prescription scan failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    scheduler = AsyncIOScheduler()
    scheduler.add_job(_scheduled_scan, "interval", seconds=SCAN_INTERVAL_SECONDS)
    scheduler.start()
    logger.info("Prescription scan scheduled every %ss", SCAN_INTERVAL_SECONDS)
    yield
    scheduler.shutdown(wait=False)


app = FastAPI(title="Patient Feedback Service", lifespan=lifespan)


@app.exception_handler(EHospitalError)
def ehospital_unavailable(request, exc: EHospitalError):
    # Status only: the detail can echo query values (patient data)
    logger.error("eHospital API %s on %s", exc.status, request.url.path)
    return JSONResponse(status_code=502, content={"detail": "The hospital database is unavailable right now. "
                                                            "Please try again in a moment."})
app.add_middleware(
    CORSMiddleware,
    allow_origins=FRONTEND_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/realtime/session")
def realtime_session():
    # No login in this app (testing phase): anyone who can reach the backend
    # can open a paid voice session
    try:
        return create_voice_session()
    except httpx.HTTPStatusError as exc:
        logger.error("OpenAI client_secrets failed: %s", exc.response.status_code)
        raise HTTPException(status_code=502, detail="Could not start a voice session. Please try again.")


@app.get("/care-messages/{patient_id}")
def care_messages(patient_id: int):
    # The page asks every 20 s, so the care agent's urgent booking (or "no
    # slot: call 911 or your doctor") shows in the chat without typing.
    # No login in this app (testing phase), like /chatbot/.
    return {"messages": db.take_care_messages(patient_id)}


@app.post("/chatbot/")
def submit_feedback(req: FeedbackRequest):
    # The patient is chosen explicitly. The original frontend used a random
    # patient ID when the message didn't state one.
    if not db.patient_exists(req.patient_id):
        raise HTTPException(status_code=404, detail=f"No patient with ID {req.patient_id}.")

    current, earlier = split_history(db.recent_feedback(req.patient_id), req.session_id)
    messages = [r["original_message"] for r in current] + [req.feedback]
    summary, feedback_type, is_severe, urgent, topic = triage_feedback(messages, earlier)
    # The keyword check backs up the model, and works when the AI call fails;
    # an explicit "it's not urgent" overrides both
    urgent = (urgent or has_red_flag(req.feedback)) and not says_not_urgent(req.feedback)
    # Off-topic and not worrying: redirect, store nothing. Anything severe or
    # urgent is kept as feedback whatever else the message asks, and so is a
    # closing "that's all, thanks" in a conversation that's already severe.
    if topic != "care_feedback" and not urgent and not is_severe and not any(r.get("is_severe") for r in current):
        return {"success": True, "saved": False, "is_severe": "false", "feedback_type": topic, "urgent": False,
                "summary": "", "assistant_response": REDIRECTS.get(topic, REDIRECTS["unrelated"])}
    # Once a chat is severe it stays severe ("that's everything, thanks"
    # mustn't downgrade it), and the care team is notified once per chat,
    # plus again if it becomes an emergency
    was_severe = any(r.get("is_severe") for r in current)
    was_flagged = any(r.get("is_severe") is not False for r in current)
    if urgent or was_severe:
        is_severe = True
    db.save_feedback(req.patient_id, req.feedback, summary, feedback_type, is_severe, req.session_id, urgent)

    doctor_id = db.family_doctor_id(req.patient_id)
    if urgent:
        notify_doctor(req.patient_id, doctor_id, f"[Patient feedback: EMERGENCY, patient told to call 911] {summary}")
    elif is_severe is not False and not was_flagged:
        label = "severe" if is_severe else "not assessed, please review"
        notify_doctor(req.patient_id, doctor_id, f"[Patient feedback: {label}] {summary}")

    told = DOCTOR_TOLD if doctor_id else CARE_TEAM_TOLD
    if urgent:
        reply = EMERGENCY_REPLY.format(told=told)
    elif was_severe:
        reply = ADDED_TO_SEVERE
    else:
        reply = REPLIES[is_severe].format(told=told)

    return {
        "success": True,
        "saved": True,
        "is_severe": {True: "true", False: "false", None: "not_assessed"}[is_severe],
        "feedback_type": feedback_type,
        "urgent": urgent,
        "summary": summary,
        "assistant_response": reply,
    }


class AnswersRequest(BaseModel):
    patient_id: int = Field(gt=0)
    answers: list[str] = Field(min_length=1, max_length=10)


@app.get("/questionnaires/{patient_id}")
def questionnaires(patient_id: int):
    """The patient's follow-up questionnaires that are due (set by their doctor in the scheduler)."""
    return {"questionnaires": [{"id": q["id"], "doctor": db.doctor_name(q["doctorId"]), "questions": q["questions"]}
                               for q in db.due_questionnaires(patient_id)]}


@app.post("/questionnaires/{questionnaire_id}/answers")
def answer_questionnaire(questionnaire_id: int, req: AnswersRequest):
    """
    Stores the answers and triages them like feedback: the doctor who sent it
    is messaged if anything is worrying, and an emergency gets the 911 reply
    (the care agent then books, as for emergency feedback).
    """
    q = db.get_questionnaire(questionnaire_id)
    # Same answer for "not yours" and "doesn't exist": IDs aren't secret, answers are
    if not q or q["patient_id"] != req.patient_id:
        raise HTTPException(status_code=404, detail="Questionnaire not found.")
    if q.get("status") != "open":
        raise HTTPException(status_code=409, detail="This questionnaire has already been answered.")
    answers = [a.strip()[:1000] for a in req.answers]
    if len(answers) != len(q["questions"]) or not any(answers):
        raise HTTPException(status_code=422, detail="Please answer the questions.")

    doctor = db.doctor_name(q["doctorId"])
    said = [f"Asked by {doctor}: {question} Answer: {answer or '(no answer)'}"
            for question, answer in zip(q["questions"], answers)]
    summary, _, is_severe, urgent, _ = triage_feedback(said, [])
    text = " ".join(answers)
    urgent = (urgent or has_red_flag(text)) and not says_not_urgent(text)
    if urgent:
        is_severe = True
    db.save_answers(q, answers, summary, is_severe, urgent)
    # As feedback too, so the doctor sees it in "show patient feedback" and the care agent sees an emergency
    db.save_feedback(req.patient_id, "\n".join(said), summary, "follow-up", is_severe,
                     f"questionnaire-{questionnaire_id}", urgent)

    if urgent:
        notify_doctor(req.patient_id, q["doctorId"],
                      f"[Follow-up questionnaire: EMERGENCY, patient told to call 911] {summary}")
        reply = EMERGENCY_REPLY.format(told=DOCTOR_TOLD)
    elif is_severe is not False:
        label = "severe" if is_severe else "not assessed, please review"
        notify_doctor(req.patient_id, q["doctorId"], f"[Follow-up questionnaire: {label}] {summary}")
        reply = REPLIES[is_severe].format(told=DOCTOR_TOLD)
    else:
        reply = f"Thank you for answering {doctor}'s questions. Your answers have been sent to them."
    return {"success": True, "saved": True, "is_severe": {True: "true", False: "false", None: "not_assessed"}[is_severe],
            "feedback_type": "follow-up", "urgent": urgent, "summary": summary, "assistant_response": reply}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="127.0.0.1", port=int(os.getenv("PORT", "8001")))
