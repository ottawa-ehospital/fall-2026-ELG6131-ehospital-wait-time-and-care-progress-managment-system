# specialties.py
"""
Fixed tables and wording for choosing a doctor, safety messages, and parsing
the patient's own words.

The body-area -> specialty mapping is a plain lookup table on purpose. The LLM
only classifies the patient's words into one of the body areas below; it never
picks the specialty itself, so every suggestion can be traced to a row here.
This is routing to an appointment, not diagnosis.
"""
import re

# eHospital's name for family doctors (patients_registration.family_doctor_id
# points at General Medicine doctors)
FAMILY_MEDICINE = "General Medicine"

# Must match eHospital's doctors_registration.specialty values exactly
SPECIALTIES = [
    FAMILY_MEDICINE,
    "Cardiology",
    "Dermatology",
    "Neurology",
    "Pediatrics",
]

# First-line care goes to the family doctor. Several areas used to route to a
# clearly wrong specialist: pregnancy and urinary symptoms to Gastroenterology,
# a breast lump or a cough to Cardiology, depression to Neurology. eHospital
# has no ENT, eye, digestive or bone specialists, so those go to the family
# doctor too, who can refer on.
BODY_AREA_TO_SPECIALTY = {
    "head": FAMILY_MEDICINE,                  # headaches, dizziness: family doctor first
    "eyes": FAMILY_MEDICINE,
    "ears_nose_throat": FAMILY_MEDICINE,
    "chest_heart": "Cardiology",              # palpitations, non-urgent chest symptoms
    "lungs_breathing": FAMILY_MEDICINE,       # cough, wheezing, colds
    "abdomen": FAMILY_MEDICINE,               # stomach, digestion, bowels
    "urinary_reproductive": FAMILY_MEDICINE,  # urination, periods, pregnancy, sexual health
    "breast": FAMILY_MEDICINE,
    "skin": "Dermatology",                    # rashes, moles, hair, nails
    "bones_joints_muscles": FAMILY_MEDICINE,  # back, joints, injuries
    "mental_health": FAMILY_MEDICINE,         # mood, anxiety, sleep, stress
    "general": FAMILY_MEDICINE,               # fever, fatigue, several areas, check-ups
    "dental": None,                           # not offered here, see DENTAL_REPLY
}

# Words a patient might use for each specialty, checked as substrings
_SYNONYMS = {
    FAMILY_MEDICINE: ["family", "gp", "general practitioner", "primary care", "general medicine"],
    "Cardiology": ["cardio", "heart"],
    "Dermatology": ["dermat", "skin"],
    "Neurology": ["neuro"],
    "Pediatrics": ["pediatric", "paediatric", "child", "kid"],
}

UNSURE_WORDS = ("unsure", "not sure", "unknown", "don't know", "dont know", "no idea")


def normalize_specialty(raw: str | None) -> str | None:
    """Map free text like 'cardiologist' or 'family doctor' to a SPECIALTIES entry."""
    if not raw:
        return None
    text = raw.strip().lower()
    for s in SPECIALTIES:
        if text == s.lower():
            return s
    for s, words in _SYNONYMS.items():
        for w in words:
            # Short words must match whole ("ent" not in "entire"); longer ones
            # are stems ("cardio" in "cardiologist").
            pattern = rf"\b{re.escape(w)}\b" if len(w) <= 3 else rf"\b{re.escape(w)}"
            if re.search(pattern, text):
                return s
    return None


def is_unsure(raw: str | None) -> bool:
    return bool(raw) and any(w in raw.strip().lower() for w in UNSURE_WORDS)


def specialist_phrase(specialty: str) -> str:
    """'an Orthopedics specialist', 'a Cardiology specialist'."""
    article = "an" if specialty[:1].upper() in "AEIOU" else "a"
    return f"{article} {specialty} specialist"


def doctor_label(doc: dict) -> str:
    name = f"{(doc.get('fname') or '').strip()} {(doc.get('lname') or '').strip()}".strip()
    spec = doc.get("specialization")
    label = f"Dr. {name}" if name else "your doctor"
    return f"{label} ({spec})" if spec else label


ASK_PROVIDER = (
    "What kind of medical professional would you like to see? "
    "You can choose your family doctor, or a specialist in: "
    + ", ".join(SPECIALTIES[1:])
    + ". If you're not sure, just say so and I'll help you figure it out."
)

ASK_BODY_AREA = (
    "No problem. Where in your body are you having issues? "
    "For example: head, eyes, ears/nose/throat, chest, breathing, stomach, skin, "
    "bones/joints/muscles, or urinary or reproductive health. You can also say it's something "
    "general, like a fever or tiredness, or about your mood or mental health."
)

REFERRAL_NOTE = (
    "Note: in Ontario you normally need a referral from your family doctor to see a specialist. "
    "This demo lets you book directly."
)

# Added to every symptom-based suggestion, so a weeks-away slot never reads
# as "you can safely wait"
SAFETY_NET = (
    "If your symptoms get worse or feel severe, call 911 or go to the nearest emergency department. "
    "For health advice, you can call Health811 (dial 811)."
)

EMERGENCY_REPLY = (
    "What you're describing may need urgent care. If this is happening now, call 911 "
    "or go to the nearest emergency department.\n"
    "If you're thinking about suicide or self-harm, call or text 9-8-8 (Suicide Crisis Helpline).\n"
    "For a poisoning or overdose, call Ontario Poison Centre at 1-844-764-7669.\n"
    "For non-urgent health advice, call Health811 (dial 811).\n"
    "If this isn't urgent, tell me it's not urgent and I'll help you book an appointment."
)

MEDICAL_QUESTION_REPLY = (
    "I'm a scheduling assistant, so I can't give medical advice, diagnoses or medication suggestions. "
    "I can book you an appointment with a doctor who can help. For health advice now, call Health811 "
    "(dial 811). If it's an emergency, call 911."
)

# Questions outside scheduling and care feedback: fixed replies that send the
# person to the right place, never an answer from the model
OFF_TOPIC_REPLIES = {
    "billing": "For bills, payments or insurance questions, please contact the clinic's front desk. "
               "I can help you book, move or cancel an appointment.",
    "prescription": "For a prescription refill, please contact your pharmacy. If the prescription needs to be "
                    "renewed, I can book an appointment with your family doctor.",
    "test_results": "Your doctor will go over test results with you. I can book an appointment with them, or you "
                    "can contact the clinic.",
    "records": "For medical records, forms or sick notes, please contact the clinic's front desk. If a doctor "
               "needs to see you for it, I can book an appointment.",
    "mental_health": "If you're in crisis or thinking about harming yourself, call or text 9-8-8 now. For ongoing "
                     "support, your family doctor is a good first step, and I can book that for you.",
    "general_health": "For general health information, you can call Health811 (dial 811) any time. If you'd like "
                      "to see a doctor about it, I can book an appointment.",
    "unrelated": "I can only help with your clinic appointments and feedback about your care. For anything "
                 "else, please use another service.",
}

DENTAL_REPLY = (
    "This clinic doesn't offer dental care, so I can't book a dentist. Please contact a dental office. "
    "If you have severe swelling, fever or trouble swallowing, call 911 or go to the nearest emergency department."
)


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


# ── Slot-number guard ────────────────────────────────────────────────────
_ORDINALS = {1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth", 7: "seventh", 8: "eighth"}
_NUMBER_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight"}
# Numbers in these phrases are not slot choices
_NOT_A_SLOT = re.compile(
    r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{1,2}(st|nd|rd|th)?\b"
    r"|\bin \d+ (days?|weeks?|months?)\b"
    r"|\b\d{1,2}(:\d{2})?\s*(am|pm|a\.m\.|p\.m\.|o'?clock)\b"
    r"|\bfirst available\b|\bsecond opinion\b"
)


_WEEKDAY_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_CLOCK_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)(?![a-z])|\b(\d{1,2}):(\d{2})\b|\bat (\d{1,2})\b")


def clock_times(message: str | None) -> set[tuple[int, int]]:
    """
    The clock times a message names, as (hour, minute) candidates: "12 pm",
    "12:30", "2pm", "at 3", "noon". "12 am" also counts as noon: people say it
    for midday, and the clinic is never open at midnight (a picked slot is
    read back for a yes/no anyway). A bare "at 3" can be 3:00 or 15:00.
    """
    text = _normalise(message)
    out = set()
    if re.search(r"\b(noon|midday)\b", text):
        out.add((12, 0))
    for m in _CLOCK_RE.finditer(text):
        if m.group(1):
            h, mins, ampm = int(m.group(1)), int(m.group(2) or 0), m.group(3)[0]
            if h > 12:
                continue
            if ampm == "a" and h == 12:
                out |= {(0, mins), (12, mins)}
            else:
                out.add(((h % 12) + (12 if ampm == "p" else 0), mins))
        elif m.group(4):
            out.add((int(m.group(4)), int(m.group(5))))
        else:
            h = int(m.group(6))
            if 1 <= h <= 12:
                out |= {(h, 0), ((h % 12) + 12, 0)}
    return {(h, mins) for h, mins in out if h < 24 and mins < 60}


def weekdays_named(message: str | None) -> set[int]:
    """Weekday numbers (Monday = 0) a message names."""
    text = _normalise(message)
    return {i for i, w in enumerate(_WEEKDAY_NAMES) if re.search(rf"\b{w[:3]}(\b|{w[3:]})", text)}


# Practical, non-medical: what to bring and do for a visit
VISIT_INFO_REPLY = (
    "For your appointment, please bring:\n"
    "- Your Ontario health card (OHIP)\n"
    "- A list of the medications and supplements you take, or the bottles\n"
    "- Any referral letters or recent test results you have\n"
    "- Your questions for the doctor\n"
    "Please arrive about 10 minutes early. If you can't make it, I can move or cancel the appointment for you."
)


def message_names_slot(message: str | None, index: int) -> bool:
    """
    True only if the patient's own words name this slot: the digit ("2",
    "option 2"), the ordinal ("second", "2nd"), or a number word when that's
    essentially the whole message ("two", "number two please"). Numbers inside
    dates and clock times ("Oct 2", "2pm") don't count, and "book me one"
    must not read as slot 1. This guards against the LLM turning a new
    booking request into a selection from a list shown earlier.
    """
    text = _NOT_A_SLOT.sub(" ", _normalise(message))
    if re.search(rf"(?<![\d:]){index}(?![\d:])", text):
        return True
    if re.search(rf"\b{index}(st|nd|rd|th)\b", text):
        return True
    word = _ORDINALS.get(index)
    if word and re.search(rf"\b{word}\b", text):
        return True
    number = _NUMBER_WORDS.get(index)
    if number:
        stripped = re.sub(r"\b(slot|option|number|no|please|the|one|i'?ll take|take|i want|i'?d like)\b", " ", text)
        stripped = re.sub(r"[^a-z]", " ", stripped).split()
        if re.search(rf"\b{number}\b", text) and not stripped:
            return True
        if stripped == [number]:
            return True
    return False
