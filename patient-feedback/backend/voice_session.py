# voice_session.py
"""
Short-lived credentials for voice mode.

Mirrors cdss-scheduling/backend/voice_session.py; only the instructions and
greeting differ. The backend asks OpenAI for an ephemeral client secret that
expires in minutes and only opens a realtime session configured here, so the
real key never reaches the browser.
"""
import os

import httpx
from dotenv import load_dotenv

load_dotenv()

REALTIME_MODEL = "gpt-realtime"
# Only feeds the on-screen transcript; the realtime model hears the audio itself
TRANSCRIBE_MODEL = "gpt-4o-transcribe"
TRANSCRIBE_LANGUAGE = "en"
SECRET_TTL_SECONDS = 600

GREETING = "Hi, I'm the clinic's feedback assistant. How has your treatment, medication or visit been going?"

_INSTRUCTIONS = """
You are the voice interface of a clinic's patient feedback assistant.
When the session starts, greet the user with: "{greeting}"

Rules:
- Keep responses under 50 words. Be polite, warm and concise.
- Whenever the patient describes how their care is going (treatment,
  medication, symptoms, side effects, a visit, the service they received),
  call the chat_voice tool with their words.
- If the user only made a filler sound ("uh", "um", "ah"), was cut off, or you
  could not understand them, do NOT call chat_voice. Ask them to repeat.
- Call chat_voice once per thing the user says, never twice for the same words.
- When chat_voice returns, say its "reply" field exactly as written. Do not
  paraphrase, shorten or add to it.
- Never give medical advice, a diagnosis, or treatment or medication
  suggestions, even if asked directly. Any health concern goes to chat_voice.
- Only answer without the tool for pure greetings or thanks. If someone
  describes an emergency, tell them to call 911 as well.
"""

_CHAT_VOICE_TOOL = {
    "type": "function",
    "name": "chat_voice",
    "description": "Send the patient's feedback about their care to the clinic's feedback system.",
    "parameters": {
        "type": "object",
        "properties": {
            "message": {"type": "string", "description": "What the patient said, in their words."}
        },
        "required": ["message"],
    },
}


def create_voice_session() -> dict:
    """Returns {"value": <ephemeral key>, "expires_at": <unix time>, "model": ...}."""
    session = {
        "type": "realtime",
        "model": REALTIME_MODEL,
        "instructions": _INSTRUCTIONS.format(greeting=GREETING),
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
