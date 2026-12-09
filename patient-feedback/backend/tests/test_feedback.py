"""
Offline tests: the database and the model are replaced with fakes, and
conftest.py makes any real eHospital API call fail. See the root README for
the command.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# Placeholder so the OpenAI client can be constructed without a .env; nothing connects
os.environ.setdefault("OPENAI_API_KEY", "test-key")

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
import triage  # noqa: E402

FAMILY_DOCTOR = 5


@pytest.fixture
def fake_db(monkeypatch, tmp_path):
    saved, notified = [], []
    monkeypatch.setattr(main.db, "patient_exists", lambda pid: pid in (11, 12))
    monkeypatch.setattr(main.db, "save_feedback", lambda *a: saved.append(a))
    # Oldest first, like the real query
    monkeypatch.setattr(main.db, "recent_feedback", lambda pid: [
        {"original_message": s[1], "feedback": s[2], "is_severe": s[4], "session_id": s[5] if len(s) > 5 else None,
         "created_at": "2026-09-27T10:00:00+00:00"} for s in saved if s[0] == pid])
    # Patient 12 has no family doctor
    monkeypatch.setattr(main.db, "family_doctor_id", lambda pid: FAMILY_DOCTOR if pid == 11 else None)
    monkeypatch.setattr(main.db, "message_doctor", lambda pid, did, text: notified.append((pid, did, text)))
    monkeypatch.setattr(main, "LAST_SCAN_FILE", str(tmp_path / ".last_scan"))
    return saved, notified


client = TestClient(main.app)


def post(patient_id, text, session_id="chat-1"):
    return client.post("/chatbot/", json={"patient_id": patient_id, "feedback": text, "session_id": session_id})


def test_unknown_patient_is_rejected(fake_db):
    # The original frontend invented a random patient ID instead
    r = post(999, "I feel dizzy")
    assert r.status_code == 404 and not fake_db[0]


def test_severe_feedback_is_saved_and_messaged_to_the_family_doctor(monkeypatch, fake_db):
    monkeypatch.setattr(main, "triage_feedback", lambda f, h: ("Dizzy on new pills.", "medication", True, False, "care_feedback"))
    body = post(11, "Since the new pills I'm dizzy every morning").json()
    saved, notified = fake_db
    assert saved == [(11, "Since the new pills I'm dizzy every morning", "Dizzy on new pills.", "medication", True,
                      "chat-1", False)]
    assert notified == [(11, FAMILY_DOCTOR, "[Patient feedback: severe] Dizzy on new pills.")]
    assert body["is_severe"] == "true" and not body["urgent"] and "911" in body["assistant_response"]
    assert "doctor will be notified" in body["assistant_response"]


def test_no_family_doctor_means_no_promise_of_one(monkeypatch, fake_db):
    monkeypatch.setattr(main, "triage_feedback", lambda f, h: ("s", "symptom", True, False, "care_feedback"))
    body = post(12, "I'm dizzy").json()
    assert not fake_db[1] and "care team will review" in body["assistant_response"]
    assert "doctor will be notified" not in body["assistant_response"]


def test_ai_failure_is_not_assessed_rather_than_safe(monkeypatch, fake_db):
    monkeypatch.setattr(triage, "_ask", lambda p, t: None)
    body = post(11, "The pain is back").json()
    saved, notified = fake_db
    assert saved[0][4] is None and body["is_severe"] == "not_assessed" and "flagged" in body["assistant_response"]
    assert "not assessed" in notified[0][2]  # an unknown risk still reaches the doctor


def test_not_severe_feedback_sends_no_message(monkeypatch, fake_db):
    monkeypatch.setattr(main, "triage_feedback", lambda f, h: ("Front desk was friendly.", "service", False, False, "care_feedback"))
    body = post(11, "The front desk was friendly").json()
    assert not fake_db[1] and body["is_severe"] == "false"


def test_model_string_true_counts_as_severe(monkeypatch):
    monkeypatch.setattr(triage, "_ask", lambda p, t: {"summary": "s", "feedback_type": "symptom", "is_severe": "true"})
    assert triage.triage_feedback(["x"], [])[2] is True


def test_one_chat_is_one_case_that_stays_severe(monkeypatch, fake_db):
    seen = []
    verdicts = iter([True, False, False])
    monkeypatch.setattr(main, "triage_feedback", lambda msgs, hist: seen.append((msgs, hist)) or ("s", "symptom", next(verdicts), False, "care_feedback"))
    post(11, "I'm very dizzy and have a fever")
    body = post(11, "that's everything, thanks").json()
    saved, notified = fake_db
    # The second triage sees the whole chat; the chat stays severe and the doctor is messaged once
    assert seen[1][0] == ["I'm very dizzy and have a fever", "that's everything, thanks"] and seen[1][1] == []
    assert [s[4] for s in saved] == [True, True] and body["is_severe"] == "true" and len(notified) == 1
    assert "added that" in body["assistant_response"] and "911" in body["assistant_response"]
    # A new chat is a new case; the earlier chat is history, once
    post(11, "the nurse was lovely", session_id="chat-2")
    assert seen[2][0] == ["the nurse was lovely"] and len(seen[2][1]) == 1


@pytest.mark.parametrize("text", [
    "I'm feeling very hard palpitations, I can't see in front of me, my vision is blurry.",  # the reported case
    "I have chest pain right now",
])
def test_emergency_is_caught_even_when_the_ai_fails(monkeypatch, fake_db, text):
    monkeypatch.setattr(triage, "_ask", lambda p, t: None)
    body = post(11, text).json()
    saved, notified = fake_db
    assert body["urgent"] and "call 911 now" in body["assistant_response"]
    assert "doctor will be notified" in body["assistant_response"]
    assert saved[0][4] is True and saved[0][6] is True and "EMERGENCY" in notified[0][2]


def test_model_urgent_flag_is_an_emergency_and_severe(monkeypatch, fake_db):
    monkeypatch.setattr(triage, "_ask", lambda p, t: {"summary": "s", "feedback_type": "symptom", "is_severe": False, "urgent": True})
    body = post(11, "very sick and dizzy, high fever and a pounding headache").json()
    assert body["urgent"] and body["is_severe"] == "true" and "call 911 now" in body["assistant_response"]


def test_negated_history_and_not_urgent_are_not_emergencies(monkeypatch, fake_db):
    monkeypatch.setattr(triage, "_ask", lambda p, t: None)
    for text in ["No chest pain, just tired", "I had a stroke 3 years ago", "I fainted but it's not urgent"]:
        assert post(11, text, session_id=text).json()["urgent"] is False


def test_scan_flags_risky_and_unassessed_prescriptions_to_the_prescriber(monkeypatch, fake_db):
    rxs = [
        {"id": 1, "patient_id": 11, "doctor_id": 7, "text": "Warfarin 50 mg with aspirin", "issued_on": "2026-09-27T10:00:00.000Z"},
        {"id": 2, "patient_id": 12, "doctor_id": 7, "text": "Vitamin D 1000 IU daily", "issued_on": "2026-09-27T10:05:00.000Z"},
        {"id": 3, "patient_id": 13, "doctor_id": 8, "text": "Unclear", "issued_on": "2026-09-27T10:10:00.000Z"},
    ]
    verdicts = {"Warfarin 50 mg with aspirin": True, "Vitamin D 1000 IU daily": False, "Unclear": None}
    monkeypatch.setattr(main.db, "prescriptions_since", lambda ts: rxs)
    monkeypatch.setattr(main, "triage_prescription", lambda t: (t, verdicts[t]))

    assert main.scan_prescriptions() == 2
    saved, notified = fake_db
    assert [s[0] for s in saved] == [11, 13]
    assert [(n[0], n[1]) for n in notified] == [(11, 7), (13, 8)]
    # The next scan starts after the newest prescription processed
    assert main._read_last_scan() == "2026-09-27T10:10:00.000Z"


def test_prescription_text_is_built_from_ehospital_columns(monkeypatch):
    monkeypatch.setattr(main.db.eh, "select", lambda sql, **p: [{
        "prescription_id": 4, "patient_id": 11, "doctor_id": 7, "medicine_name": "Warfarin", "dosage": "50 mg",
        "start_date": "2026-10-01", "end_date": None, "notes": "with aspirin 325 mg", "issued_on": "2026-10-01T10:00:00.000Z"}])
    rx = main.db.prescriptions_since("2026-10-01T09:00:00+00:00")[0]
    assert rx["text"] == "Warfarin 50 mg from 2026-10-01 to ?. Notes: with aspirin 325 mg" and rx["doctor_id"] == 7


def test_input_is_validated():
    assert client.post("/chatbot/", json={"patient_id": 0, "feedback": "x"}).status_code == 422
    assert client.post("/chatbot/", json={"patient_id": 11, "feedback": ""}).status_code == 422


def test_care_agent_messages_endpoint(monkeypatch):
    monkeypatch.setattr(main.db, "take_care_messages", lambda pid: ["From the clinic's care team: booked"] if pid == 11 else [])
    assert client.get("/care-messages/11").json() == {"messages": ["From the clinic's care team: booked"]}
    assert client.get("/care-messages/12").json() == {"messages": []}


def test_earlier_feedback_never_reaches_the_main_triage(monkeypatch):
    # With history in the main prompt, "the front desk was friendly" came back urgent
    prompts = []
    def ask(prompt, text):
        prompts.append((prompt, text))
        return {"summary": "Friendly front desk.", "feedback_type": "service", "is_severe": False, "urgent": False,
                "worsening": False}
    monkeypatch.setattr(triage, "_ask", ask)
    hist = [{"created_at": "2026-10-01", "feedback": "The patient reports chest pain right now."}]
    s, t, severe, urgent, topic = triage.triage_feedback(["The front desk was friendly"], hist)
    assert prompts[0][0] == triage.FEEDBACK_PROMPT and "chest pain" not in prompts[0][1]
    assert prompts[1][0] == triage.TREND_PROMPT and not severe and not urgent


def test_a_worsening_trend_raises_severity_only(monkeypatch):
    monkeypatch.setattr(triage, "_ask", lambda p, t: {"summary": "Daily headaches.", "feedback_type": "symptom",
                                                      "is_severe": False, "urgent": False, "worsening": True})
    s, t, severe, urgent, topic = triage.triage_feedback(["headaches every day now"], [{"created_at": "2026-09-01", "feedback": "weekly headaches"}])
    assert severe is True and urgent is False



@pytest.mark.parametrize("topic,expected", [
    ("unrelated", "only take feedback about your care"), ("medical_question", "Health811"),
    ("appointment", "scheduling assistant"), ("prescription", "pharmacy"),
])
def test_off_topic_messages_are_redirected_and_not_stored(monkeypatch, fake_db, topic, expected):
    monkeypatch.setattr(main, "triage_feedback", lambda f, h: ("s", "general", False, False, topic))
    body = post(11, "What's the weather tomorrow?").json()
    saved, notified = fake_db
    assert expected in body["assistant_response"] and body["saved"] is False and not saved and not notified


def test_a_worrying_message_is_kept_even_if_it_asks_something_else(monkeypatch, fake_db):
    # "Since my surgery the wound is red and hot, should I take antibiotics?" is a question AND severe
    monkeypatch.setattr(main, "triage_feedback", lambda f, h: ("Red, hot wound.", "symptom", True, False, "medical_question"))
    body = post(11, "Since my surgery the wound is red and hot, should I take antibiotics?").json()
    assert body["saved"] is True and fake_db[0]


def test_an_emergency_question_still_gets_911(monkeypatch, fake_db):
    monkeypatch.setattr(triage, "_ask", lambda p, t: {"summary": "s", "feedback_type": "symptom", "is_severe": False,
                                                      "urgent": False, "topic": "medical_question"})
    body = post(11, "I have chest pain right now, what should I take?").json()
    assert body["urgent"] and "call 911 now" in body["assistant_response"]


# ── Follow-up questionnaires ─────────────────────────────────────────────

QUESTIONS = ["How are you feeling?", "Pain from 0 to 10?"]


@pytest.fixture
def survey(monkeypatch, fake_db):
    q = {"id": 70, "patient_id": 11, "doctorId": 4, "kind": "questionnaire", "status": "open", "questions": QUESTIONS}
    answered = []
    monkeypatch.setattr(main.db, "due_questionnaires", lambda pid: [q] if pid == 11 and q["status"] == "open" else [])
    monkeypatch.setattr(main.db, "get_questionnaire", lambda i: q if i == 70 else None)
    monkeypatch.setattr(main.db, "doctor_name", lambda d: "Dr. Scott Petersen")

    def save(item, answers, summary, severe, urgent):
        answered.append((answers, severe, urgent))
        item["status"] = "answered"
    monkeypatch.setattr(main.db, "save_answers", save)
    return {"q": q, "answered": answered, "saved": fake_db[0], "notified": fake_db[1]}


def answer(answers, patient_id=11, qid=70):
    return client.post(f"/questionnaires/{qid}/answers", json={"patient_id": patient_id, "answers": answers})


def test_due_questionnaires_are_listed(survey):
    body = client.get("/questionnaires/11").json()
    assert body == {"questionnaires": [{"id": 70, "doctor": "Dr. Scott Petersen", "questions": QUESTIONS}]}
    assert client.get("/questionnaires/12").json() == {"questionnaires": []}


def test_calm_answers_are_stored_without_alerting(monkeypatch, survey):
    monkeypatch.setattr(main, "triage_feedback", lambda m, h: ("Feeling better, pain 2/10.", "follow-up", False, False, "care_feedback"))
    body = answer(["Much better", "2"]).json()
    assert "Thank you for answering Dr. Scott Petersen's questions" in body["assistant_response"]
    assert survey["answered"] == [(["Much better", "2"], False, False)] and not survey["notified"]
    (row,) = survey["saved"]
    assert row[3] == "follow-up" and row[5] == "questionnaire-70"  # one case for the doctor's feedback list


def test_worrying_answers_reach_the_doctor_who_sent_it(monkeypatch, survey):
    monkeypatch.setattr(main, "triage_feedback", lambda m, h: ("Pain 8/10, wound red.", "follow-up", True, False, "care_feedback"))
    body = answer(["Worse, the wound is red", "8"]).json()
    (pid, doctor_id, text), = survey["notified"]
    assert (pid, doctor_id) == (11, 4) and "Follow-up questionnaire: severe" in text and body["is_severe"] == "true"


def test_an_emergency_answer_gets_911_even_if_the_ai_fails(monkeypatch, survey):
    monkeypatch.setattr(triage, "_ask", lambda p, t: None)
    body = answer(["I have chest pain right now", "9"]).json()
    assert body["urgent"] and "call 911 now" in body["assistant_response"]
    assert survey["answered"][0][2] is True and survey["saved"][0][6] is True  # urgent feedback: the care agent books


def test_questionnaire_answers_are_checked(survey):
    assert answer(["fine", "1"], patient_id=12).status_code == 404  # not this patient's
    assert answer(["fine"]).status_code == 422                      # one answer per question
    assert answer(["", " "]).status_code == 422                     # nothing answered
    assert answer(["fine", "1"], qid=99).status_code == 404
    survey["q"]["status"] = "answered"
    assert answer(["fine", "1"]).status_code == 409                 # only once



def test_a_closing_message_in_a_severe_chat_isnt_redirected(monkeypatch, fake_db):
    verdicts = iter([("Dizzy, stopped pills.", "medication", True, False, "care_feedback"),
                     ("s", "general", False, False, "unrelated")])
    monkeypatch.setattr(main, "triage_feedback", lambda f, h: next(verdicts))
    post(11, "I'm dizzy and stopped my pills")
    body = post(11, "That's all, thanks").json()
    assert body["saved"] is True and body["is_severe"] == "true" and "added that" in body["assistant_response"]
