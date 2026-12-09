"""
Conversation state, kept in the backend's memory.

It used to live in a Supabase `conversations` table. eHospital has no table
that fits (chatbot_conversation requires a patient, so doctors' chats can't
go there), and the state only matters for the current browser tab anyway:
the recent turns for the LLM, the numbered slot list, and what the previous
turn left pending (a booking or cancellation awaiting yes/no).

Same functions and semantics as before, over a list per session instead of
table rows. A backend restart forgets open conversations; users just start
again.
"""
import time
from threading import Lock

# Known limit: one process, in memory. Pending yes/no state is lost on restart
# and isn't shared between workers; move to a store if this ever runs on
# more than one uvicorn worker.
_sessions: dict[str, dict] = {}
_lock = Lock()
_MAX_ROWS = 50                 # per session; only the last few turns are ever read
_IDLE_SECONDS = 8 * 3600       # matches the login token's lifetime
_SLOT_ROW = "[slot_mapping]"


def _rows(session_id: str) -> list[dict]:
    now = time.monotonic()
    with _lock:
        if len(_sessions) > 1000:
            for sid in [s for s, v in _sessions.items() if now - v["seen"] > _IDLE_SECONDS]:
                del _sessions[sid]
        entry = _sessions.setdefault(session_id, {"rows": [], "seen": now})
        entry["seen"] = now
        return entry["rows"]


def _append(session_id: str, row: dict) -> None:
    rows = _rows(session_id)
    with _lock:
        rows.append(row)
        del rows[:-_MAX_ROWS]


def log_conversation(session_id: str, patient_id: int | None, doctor_id: int | None, role: str, input: str,
                     response: str, input_mode: str = "text", meta: dict = None, task_id: str | None = None):
    _append(session_id, {"role": role, "input": input, "response": response, "meta": meta or {}, "task_id": task_id})


def delete_conversations(session_id: str):
    with _lock:
        _sessions.pop(session_id, None)


def _turns(session_id: str) -> list[dict]:
    """Real turns, newest first ([slot_mapping] rows are internal)."""
    return [r for r in reversed(_rows(session_id)) if r["input"] != _SLOT_ROW]


def get_memory_history(session_id: str, limit: int = 6) -> list[dict]:
    history = []
    for row in reversed(_turns(session_id)[:limit]):
        role = row["role"] if row["role"] in ("user", "assistant", "system", "tool") else "user"
        history.append({"role": role, "content": row["input"]})
        if row.get("response"):
            history.append({"role": "assistant", "content": row["response"]})
    return history


def get_last_meta(session_id: str) -> dict | None:
    """
    What the previous turn left behind. Only the immediately previous turn
    counts, so a "yes" much later can't act on something stale.
    """
    turns = _turns(session_id)
    return turns[0]["meta"] if turns else None


def get_session_task(session_id: str) -> str | None:
    turns = _turns(session_id)
    return turns[0]["task_id"] if turns else None


def save_slot_mapping(session_id: str, mapping: dict[int, int], patient_id: int, doctor_id: int,
                      role: str = "assistant", input_mode: str = "system"):
    _append(session_id, {"role": role, "input": _SLOT_ROW, "response": _SLOT_ROW, "task_id": None,
                         "meta": {"available_slots": [{"index": k, "segment_id": v} for k, v in mapping.items()]}})


def get_slot_mapping(session_id: str) -> dict[int, int]:
    """slot number -> slot id from the latest numbered list, unless a newer reply replaced it."""
    for row in list(reversed(_rows(session_id)))[:5]:
        meta = row["meta"]
        # A newer reply replaced the numbered list (e.g. with a list of days),
        # so an older list must not be bookable by number any more
        if meta.get("slots_reset"):
            break
        mapping = {}
        for slot in meta.get("available_slots") or []:
            try:
                mapping[int(slot["index"])] = int(slot.get("segment_id") or slot.get("id"))
            except (KeyError, TypeError, ValueError):
                continue
        if mapping:
            return mapping
    return {}
