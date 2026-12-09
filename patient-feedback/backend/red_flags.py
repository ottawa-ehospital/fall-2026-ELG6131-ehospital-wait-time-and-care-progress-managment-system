"""
Emergency detection for patient feedback: a keyword backstop for the
triage model's `urgent` flag, so an emergency is caught even when the AI
call fails. Copied from cdss-scheduling/backend/specialties.py; keep the
two lists in step.
"""
import re

# ── Red-flag backstop for the LLM's `urgent` flag ────────────────────────
# Word-bounded patterns, checked after normalising curly apostrophes (phones
# and transcription produce "can’t"). A match is ignored when it's negated
# ("no chest pain") or clearly past history ("had a stroke last year"),
# which used to trigger the emergency reply on every turn and block booking.
_RED_FLAGS = [
    r"chest (pain|pressure|tightness)", r"crushing (pain|chest)", r"heart attack",
    r"can'?t breathe", r"cannot breathe", r"can not breathe", r"(trouble|difficulty) breathing",
    r"short(ness)? of breath", r"can'?t catch my breath", r"choking",
    r"stroke", r"face (is )?drooping", r"slurred speech",
    r"suicid\w*", r"kill myself", r"end my life", r"want to die", r"hurt myself", r"self[- ]harm",
    r"overdos\w*", r"took too many pills",
    r"severe(ly)? bleeding", r"bleeding (heavily|a lot)", r"won'?t stop bleeding", r"coughing up blood", r"vomiting blood",
    r"unconscious", r"passed out", r"faint(ed|ing)", r"seizures?",
    r"throat (is )?(swelling|closing)", r"anaphyla\w*", r"severe allergic reaction",
    r"worst headache",
    r"can'?t see (anything|in front of me)", r"(lost|losing) my (vision|sight)", r"suddenly (blind|can'?t see)",
]
_RED_FLAG_RE = re.compile(r"\b(" + "|".join(_RED_FLAGS) + r")\b")
_NEGATION_RE = re.compile(r"\b(no|not|never|without|denies|don'?t have|didn'?t have|isn'?t|wasn'?t)\b[^.!?]{0,25}$")
_HISTORY_RE = re.compile(
    r"\b(last (year|month|week)|\d+ (years?|months?|weeks?) ago|years? ago|months? ago|"
    r"history of|in the past|used to|previously)\b"
)
_NOT_URGENT_RE = re.compile(r"\b(not|isn'?t|no longer) (urgent|an emergency|happening now)\b|\bnot right now\b")


def _normalise(message: str | None) -> str:
    return (message or "").lower().replace("’", "'").replace("‘", "'")


def has_red_flag(message: str | None) -> bool:
    text = _normalise(message)
    if _NOT_URGENT_RE.search(text):
        return False
    for m in _RED_FLAG_RE.finditer(text):
        # The sentence containing the match
        start = max(text.rfind(".", 0, m.start()), text.rfind("!", 0, m.start()), text.rfind("?", 0, m.start())) + 1
        end_candidates = [i for i in (text.find(".", m.end()), text.find("!", m.end()), text.find("?", m.end())) if i != -1]
        sentence = text[start:min(end_candidates) if end_candidates else len(text)]
        before = text[start:m.start()]
        if _NEGATION_RE.search(before) or _HISTORY_RE.search(sentence):
            continue
        return True
    return False


def says_not_urgent(message: str | None) -> bool:
    return bool(_NOT_URGENT_RE.search(_normalise(message)))
