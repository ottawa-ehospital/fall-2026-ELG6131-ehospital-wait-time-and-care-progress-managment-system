# voice_session.py
"""
Short-lived credentials for voice mode.

The browser used to hold the real OpenAI key (NEXT_PUBLIC_OPENAI_API_KEY),
readable by anyone loading the page. Now the backend asks OpenAI for an
ephemeral client secret that expires in minutes and only opens a realtime
session configured here, so the instructions and tools can't be changed from
the browser either.

The old frontend used @openai/realtime-api-beta, which speaks the beta realtime
protocol. OpenAI has since disabled it (close code beta_api_shape_disabled),
so this uses the GA shape: session.type = "realtime", audio config nested
under session.audio.
"""
import os
import httpx
from dotenv import load_dotenv
load_dotenv()

# Change this one constant to switch models (gpt-realtime-mini is cheaper)
REALTIME_MODEL = "gpt-realtime"
# Only feeds the on-screen transcript; the realtime model hears the audio
# itself. The mini model turned "slot three" into "slot greetings" and a filler
# sound into Chinese, so use the full model and pin the language.
TRANSCRIBE_MODEL = "gpt-4o-transcribe"
TRANSCRIBE_LANGUAGE = "en"
SECRET_TTL_SECONDS = 600

_INSTRUCTIONS = """
You are the voice interface of a clinic appointment scheduling assistant.
When the session starts, greet the user with: "{greeting}"

Rules:
- Keep responses under 50 words. Be polite, professional and concise.
- Call the chat_voice tool, passing the user's words, for ANYTHING about
  appointments: booking, cancelling, rescheduling, viewing appointments,
  or a doctor managing their availability or events.
- Also call chat_voice for every answer the user gives to a question that came
  from chat_voice: the kind of doctor they want, "I'm not sure", where in their
  body they have a problem, a date or time, a slot number, or "yes" / "no"
  when asked to confirm a booking. Never confirm a booking yourself.
- When the user picks a slot, write the number as a digit, e.g. "slot 2".
- If the user only made a filler sound ("uh", "um", "ah"), was cut off, or you
  could not understand them, do NOT call chat_voice. Ask them to repeat.
- Call chat_voice once per thing the user says, never twice for the same words.
- When chat_voice returns, say its "reply" field exactly as written. Do not
  paraphrase, shorten, reorder or add to it. If it lists slots, read every one.
- Never give medical advice, a diagnosis, or treatment or medication
  suggestions, even if asked directly. ANY mention of symptoms, health,
  medication, feeling unwell, or feedback about their care goes to chat_voice
  with the user's words; the
  system decides how to respond, including emergencies.
- If you are unsure whether something is small talk, call chat_voice.
- Only answer without the tool for pure greetings or thanks. If someone
  describes an emergency and you cannot reach the tool, tell them to call 911.
- Do not make up doctors, times or appointments.
"""

_CHAT_VOICE_TOOL = {
    "type": "function",
    "name": "chat_voice",
    "description": "Send the user's scheduling request, or their answer to a scheduling question, to the clinic system.",
    "parameters": {
        "type": "object",
        "properties": {
            "message": {
                "type": "string",
                "description": "What the user said, in their words. Slot numbers as digits.",
            }
        },
        "required": ["message"],
    },
}


def create_voice_session(fname: str, role: str = "patient") -> dict:
    """Returns {"value": <ephemeral key>, "expires_at": <unix time>, "model": ...}."""
    if role == "doctor":
        greeting = f"Hi Dr. {fname}, I'm your scheduling assistant. Would you like your schedule, appointments or patient feedback?"
    else:
        greeting = (f"Hi {fname}, " if fname else "Hi, ") + "I'm your scheduling assistant. How can I help you today?"
    session = {
        "type": "realtime",
        "model": REALTIME_MODEL,
        "instructions": _INSTRUCTIONS.format(greeting=greeting),
        "audio": {
            "input": {
                "transcription": {"model": TRANSCRIBE_MODEL, "language": TRANSCRIBE_LANGUAGE},
                "turn_detection": {"type": "server_vad"},
            },
            "output": {"voice": "alloy"},
        },
        "tools": [_CHAT_VOICE_TOOL],
        "tool_choice": "auto",
    }
    resp = httpx.post(
        "https://api.openai.com/v1/realtime/client_secrets",
        headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
        json={"expires_after": {"anchor": "created_at", "seconds": SECRET_TTL_SECONDS}, "session": session},
        timeout=20,
    )
    resp.raise_for_status()
    data = resp.json()
    return {"value": data["value"], "expires_at": data["expires_at"], "model": REALTIME_MODEL}
