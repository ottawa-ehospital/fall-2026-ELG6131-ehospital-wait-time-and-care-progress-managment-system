"""
Data access for the scheduling assistant, on the eHospital database API.

Replaces the old Supabase layer (supabase_utils.py) with the same function
names and return shapes, so chatbot_services.py barely changed. What
eHospital doesn't have, and what replaces it:

- No availability tables. Slots are generated from fixed clinic hours
  (CLINIC_HOURS): every doctor is bookable then, except where an appointment
  already is. A slot's id encodes the doctor and start time (slot_id), so
  the numbered-slot flow needs no table.
- No transactions. Booking checks for a clash, then inserts; two patients
  booking the same slot in the same instant can both succeed (see book_slot).
- No link between login accounts and patients/doctors. Our accounts are
  `users` rows whose username is cdss-patient-<id> / cdss-doctor-<id>.
- No doctor-only time storage, so blocking time and opening extra hours
  aren't available (chatbot_services answers that).

Datetimes are UTC in the database; display converts to the user's timezone.
"""
import json
import re
from datetime import date, datetime, time as dtime, timedelta, timezone, tzinfo
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import os

import bcrypt
import jwt
from dateutil.parser import parse as parse_date
from dotenv import load_dotenv
from fastapi import HTTPException, Request, status

import ehospital as eh
import notify
from ehospital import EHospitalError
from specialties import FAMILY_MEDICINE

load_dotenv()

# JWT Authentication. The algorithm is fixed rather than read from the
# environment: a missing JWT_ALGORITHM made every login fail with a 500.
JWT_SECRET = os.getenv("JWT_SECRET")
JWT_ALGORITHM = "HS256"
if not JWT_SECRET or len(JWT_SECRET) < 32:
    raise RuntimeError("JWT_SECRET must be set in .env and be at least 32 characters long.")

# The clinic's bookable hours, in the clinic's timezone (Ottawa)
CLINIC_TZ = ZoneInfo("America/Toronto")
CLINIC_HOURS = (dtime(9, 0), dtime(17, 0))     # Monday to Friday
SLOT = timedelta(minutes=30)
BOOKING_DAYS = 56                              # how far ahead patients can book
DEFAULT_CLINIC_ID = 1                          # doctors_registration.clinic_id is required

# The only values eHospital's chk_appointment_status allows (plus "Completed")
SCHEDULED, CANCELLED = "Scheduled", "Cancelled"


def _sql_dt(dt: datetime) -> str:
    """A datetime as a MySQL comparison value (UTC)."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _split_name(name: str | None) -> tuple[str, str]:
    # eHospital keeps one name field, sometimes with a title ("Mrs. Amber
    # Fox"); the chat shows "Dr. <first> <last>" and greets by first name
    name = re.sub(r"^\s*(dr|mr|mrs|ms|miss|mx)\.?\s+", "", name or "", flags=re.I).strip()
    first, _, rest = name.partition(" ")
    return first, rest


def _doctor(row: dict) -> dict:
    fname, lname = _split_name(row.get("name"))
    return {"id": row["doctor_id"], "fname": fname, "lname": lname, "specialization": row.get("specialty")}


################ Accounts ################

class EmailTakenError(Exception):
    """The email is already registered."""


class LicenceTakenError(Exception):
    """A doctor with this licence number already exists."""


_USERNAME_RE = re.compile(r"^cdss-(patient|doctor)-(\d+)$")


def _account(email: str) -> dict | None:
    rows = eh.select("SELECT user_id, username, password_hash, role, status FROM users "
                     "WHERE LOWER(email) = :email LIMIT 1", email=email.strip().lower())
    return rows[0] if rows else None


def email_exists(email: str) -> bool:
    return _account(email) is not None


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def _create_account(role: str, record_id: int, email: str, password: str, account_status: str) -> None:
    eh.create("users", {"username": f"cdss-{role}-{record_id}", "email": email,
                        "password_hash": hash_password(password), "role": role, "status": account_status})


def register_patient_user(req):
    if email_exists(req.emailid):
        raise EmailTakenError()
    # DEMO ONLY: there's no real patient-doctor assignment flow, and without a
    # family doctor a patient can't book "my family doctor". New patients get
    # the first General Medicine doctor.
    family = eh.select("SELECT doctor_id FROM doctors_registration WHERE specialty = :s ORDER BY doctor_id LIMIT 1",
                       s=FAMILY_MEDICINE)
    patient = eh.create("patients_registration", {
        "name": f"{req.fname} {req.lname}",
        "dob": req.dob.isoformat(),
        "gender": req.gender,
        "contact_info": f"{req.address}, {req.city}, {req.province}",
        "phone_number": req.mobilenumber,
        "family_doctor_id": family[0]["doctor_id"] if family else None,
    })
    try:
        _create_account("patient", patient["patient_id"], req.emailid, req.password, "active")
    except EHospitalError:
        # No account means nobody can use this record: don't leave it behind
        eh.delete("patients_registration", patient["patient_id"])
        raise


def register_doctor_user(req):
    if email_exists(req.emailid):
        raise EmailTakenError()
    if eh.select("SELECT doctor_id FROM doctors_registration WHERE license_number = :l LIMIT 1",
                 l=req.medical_license_number):
        raise LicenceTakenError()
    doctor = eh.create("doctors_registration", {
        "name": f"{req.fname} {req.lname}",
        "specialty": req.specialization,
        "clinic_id": DEFAULT_CLINIC_ID,
        "license_number": req.medical_license_number,
        "email": req.emailid,
        "phone_number": req.mobilenumber,
        "address": f"{req.location1}, {req.city}, {req.province}, {req.country}",
    })
    try:
        # "inactive" until an administrator verifies the licence and sets the
        # users row to "active". Unverified doctors can't log
        # in and aren't offered to patients.
        _create_account("doctor", doctor["doctor_id"], req.emailid, req.password, "inactive")
    except EHospitalError:
        eh.delete("doctors_registration", doctor["doctor_id"])
        raise


def get_user_by_uuid_and_role(uuid: str, role: str):
    """uuid is the token subject, "<role>-<id>"."""
    m = re.fullmatch(rf"{role}-(\d+)", uuid or "")
    if not m or role not in ("patient", "doctor"):
        return None
    row = eh.get_row("doctors_registration" if role == "doctor" else "patients_registration", int(m.group(1)))
    if not row:
        return None
    fname, lname = _split_name(row.get("name"))
    return {"id": int(m.group(1)), "uuid": uuid, "fname": fname, "lname": lname, "emailid": row.get("email") or ""}


def _password_matches(password: str, stored_hash: str) -> bool:
    # Other teams' users rows hold other hash formats; bcrypt raises
    # ValueError on those and on passwords over 72 bytes. Both are a failed
    # login, not a 500.
    try:
        return bcrypt.checkpw(password.encode(), (stored_hash or "").encode())
    except ValueError:
        return False


def login_user(emailid: str, password: str):
    acct = _account(emailid)
    m = _USERNAME_RE.match(acct["username"]) if acct else None
    # Only this app's accounts (cdss-<role>-<id>) can log in here
    if not m or m.group(1) != acct["role"] or not _password_matches(password, acct["password_hash"]):
        return None, "Invalid credentials"

    role, uuid = m.group(1), f"{m.group(1)}-{m.group(2)}"
    # Checked after the password so this can't be used to probe which emails exist
    if acct["status"] != "active":
        if role == "doctor":
            return None, "Your doctor account is waiting for a clinic administrator to verify your licence."
        return None, "This account isn't active. Please contact the clinic."

    profile = get_user_by_uuid_and_role(uuid, role)
    if not profile:
        return None, "Invalid credentials"

    payload = {
        "sub": uuid,
        "role": role,
        "iat": int(datetime.now(timezone.utc).timestamp()),
        "exp": int((datetime.now(timezone.utc) + timedelta(hours=8)).timestamp()),  # valid for 8 hours
    }
    return {
        "access_token": jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM),
        "user": {"id": profile["id"], "emailid": emailid, "role": role,
                 "fname": profile["fname"], "lname": profile["lname"]},
    }, None


def auth_dependency(request: Request):
    auth = request.headers.get("Authorization", "")
    if not auth.lower().startswith("bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing auth header")
    token = auth.split(" ", 1)[1]
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired, please log in again")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    if payload.get("role") not in ("patient", "doctor") or not payload.get("sub"):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    return {"uuid": payload["sub"], "role": payload["role"]}


################ A doctor's patients (care plans) ################

def clinic_today() -> date:
    return datetime.now(CLINIC_TZ).date()


def find_doctor_patients(doctor_id: int, name: str) -> list[dict]:
    """
    This doctor's patients (family doctor, or any appointment with them)
    whose name contains every word given. [{"id", "name"}]
    """
    rows = eh.select(
        "SELECT patient_id, name FROM patients_registration WHERE family_doctor_id = :d "
        "OR patient_id IN (SELECT patient_id FROM appointments WHERE doctor_id = :d) ORDER BY patient_id",
        d=doctor_id)
    words = [w for w in re.split(r"\s+", (name or "").lower().replace("'s", "")) if w]
    return [{"id": r["patient_id"], "name": " ".join(_split_name(r["name"])).strip()}
            for r in rows if words and all(w in (r["name"] or "").lower() for w in words)]


def last_surgery(patient_id: int) -> dict | None:
    """The patient's latest surgery in eHospital's surgical_history: {"date", "type"}."""
    rows = eh.select("SELECT surgery_date, surgery_type FROM surgical_history WHERE patient_id = :p "
                     "AND surgery_date IS NOT NULL ORDER BY surgery_date DESC LIMIT 1", p=patient_id)
    return {"date": date.fromisoformat(rows[0]["surgery_date"][:10]), "type": rows[0]["surgery_type"]} if rows else None


def reference_appointment(patient_id: int, doctor_id: int) -> datetime | None:
    """For "N days after her appointment": the next one with this doctor, else the latest past one."""
    rows = eh.select(
        "SELECT datetime FROM appointments WHERE patient_id = :p AND doctor_id = :d AND status IN (:st) "
        "AND datetime > '1971-01-01' ORDER BY datetime", p=patient_id, d=doctor_id, st=[SCHEDULED, "Completed"])
    times = [parse_date(r["datetime"]) for r in rows]
    now = datetime.now(timezone.utc)
    future = [t for t in times if t >= now]
    return future[0] if future else (times[-1] if times else None)


def has_appointment_after(patient_id: int, doctor_id: int, after: datetime) -> bool:
    """Whether the patient has booked with this doctor for a time after `after` (a follow-up is booked)."""
    return bool(eh.select(
        "SELECT appointment_id FROM appointments WHERE patient_id = :p AND doctor_id = :d AND status = :st "
        "AND datetime > :after LIMIT 1", p=patient_id, d=doctor_id, st=SCHEDULED, after=_sql_dt(after)))


################ Doctors ################

def get_doctor_by_id(doctor_id: int) -> dict | None:
    row = eh.get_row("doctors_registration", doctor_id)
    return _doctor(row) if row else None


def get_doctors_by_specialty(specialty: str) -> list[dict]:
    # A doctor who signed up here is offered only once verified (account
    # "active"); the platform's other doctors have no account here and are offered
    rows = eh.select(
        "SELECT d.doctor_id, d.name, d.specialty FROM doctors_registration d "
        "LEFT JOIN users u ON u.username = CONCAT('cdss-doctor-', d.doctor_id) "
        "WHERE d.specialty = :s AND (u.user_id IS NULL OR u.status = 'active') ORDER BY d.doctor_id",
        s=specialty)
    return [_doctor(r) for r in rows]


class NoFamilyDoctorError(ValueError):
    """A patient has no family doctor. A normal condition, not a crash."""


def get_family_doctor(patient_id: int) -> dict:
    rows = eh.select(
        "SELECT d.doctor_id, d.name, d.specialty FROM patients_registration p "
        "JOIN doctors_registration d ON d.doctor_id = p.family_doctor_id WHERE p.patient_id = :p",
        p=patient_id)
    if not rows:
        raise NoFamilyDoctorError(f"No family doctor for patient_id={patient_id}")
    return _doctor(rows[0])


################ Slots ################

def slot_id(doctor_id: int, start: datetime) -> int:
    """A slot's number: the doctor and the start time's half-hour, in one int."""
    return doctor_id * 10**8 + int(start.timestamp()) // 1800


def _decode_slot(sid: int) -> tuple[int, datetime] | None:
    try:
        sid = int(sid)
    except (TypeError, ValueError):
        return None
    doctor_id, start = sid // 10**8, datetime.fromtimestamp((sid % 10**8) * 1800, timezone.utc)
    return (doctor_id, start) if doctor_id > 0 and _is_clinic_slot(start) else None


def slot_start(segment_id) -> datetime | None:
    """A listed slot's start time, decoded from its id (no API call)."""
    decoded = _decode_slot(segment_id)
    return decoded[1] if decoded else None


def _is_clinic_slot(start: datetime) -> bool:
    local = start.astimezone(CLINIC_TZ)
    return local.weekday() < 5 and CLINIC_HOURS[0] <= local.time() and (local + SLOT).time() <= CLINIC_HOURS[1] \
        and local.minute in (0, 30)


def _clinic_slots(start: datetime, end: datetime) -> list[datetime]:
    """Slot start times (UTC) in [start, end) within clinic hours."""
    out = []
    day = start.astimezone(CLINIC_TZ).date()
    while day <= end.astimezone(CLINIC_TZ).date():
        if day.weekday() < 5:
            t = datetime.combine(day, CLINIC_HOURS[0], CLINIC_TZ)
            close = datetime.combine(day, CLINIC_HOURS[1], CLINIC_TZ)
            while t + SLOT <= close:
                if start <= t < end:
                    out.append(t.astimezone(timezone.utc))
                t += SLOT
        day += timedelta(days=1)
    return out


def _booked(doctor_ids: list[int], start: datetime, end: datetime) -> list[dict]:
    """Scheduled appointments of these doctors that overlap [start, end), assuming 30-minute visits."""
    if not doctor_ids:
        return []
    rows = eh.select(
        "SELECT a.doctor_id, a.datetime, p.name AS patient FROM appointments a "
        "JOIN patients_registration p ON p.patient_id = a.patient_id "
        "WHERE a.doctor_id IN (:ids) AND a.status = :st AND a.datetime > :s AND a.datetime < :e",
        ids=list(doctor_ids), st=SCHEDULED, s=_sql_dt(start - SLOT), e=_sql_dt(end))
    for r in rows:
        r["at"] = parse_date(r["datetime"])
    return rows


def _clash(booked: list[dict], doctor_id: int, start: datetime) -> dict | None:
    return next((b for b in booked if b["doctor_id"] == doctor_id and abs(b["at"] - start) < SLOT), None)


def get_segment(segment_id: int) -> dict | None:
    decoded = _decode_slot(segment_id)
    if not decoded:
        return None
    doctor_id, start = decoded
    taken = _clash(_booked([doctor_id], start, start + SLOT), doctor_id, start)
    return {"id": int(segment_id), "doctor_id": doctor_id, "start_time": start.isoformat(), "status": 1 if taken else 0}


def get_doctor_schedule(doctor_id: int, start: datetime, end: datetime) -> list[dict]:
    """The doctor's slots with start in [start, end); booked ones carry the patient's name."""
    booked = _booked([doctor_id], start, end)
    now = datetime.now(timezone.utc)
    out = []
    for s in _clinic_slots(start, end):
        b = _clash(booked, doctor_id, s)
        if not b and s < now:
            continue  # a free slot that has passed isn't "open" (today read "16 open" at 5 PM)
        out.append({"segment_id": slot_id(doctor_id, s), "start_time": s.isoformat(), "end_time": (s + SLOT).isoformat(),
                    "status": 1 if b else 0, "patient": b["patient"] if b else None, "event_description": None})
    return out


def parse_timezone(tz_str: str):
    """Parse various time zone formats and return time zone objects"""
    try:
        # Handles UTC offset formats (e.g. "+08:00", "-05:00")
        if re.match(r"^[+-]\d{2}:\d{2}$", tz_str):
            sign = -1 if tz_str.startswith("-") else 1
            hours, minutes = map(int, tz_str[1:].split(":"))
            return timezone(timedelta(hours=sign * hours, minutes=sign * minutes))
        # Handling IANA time zone names (such as "Asia/Shanghai")
        return ZoneInfo(tz_str)
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        return ZoneInfo("UTC")


def slot_matches_time_with_tz(dt: datetime, time_pref: str | None, user_tz) -> bool:
    # No preference (None, "", "any") matches every slot
    if not time_pref:
        return True
    time_pref = time_pref.strip().lower()
    # Callers pass either a tz string or an already-built tzinfo
    user_zone = user_tz if isinstance(user_tz, tzinfo) else parse_timezone(user_tz)
    local_dt = dt.astimezone(user_zone)
    if time_pref == "morning":
        return local_dt.hour < 12
    elif time_pref == "afternoon":
        return 12 <= local_dt.hour < 17
    elif time_pref == "evening":
        return 17 <= local_dt.hour < 21
    return True


def get_next_available_slots(
    doctor_ids: list[int],
    days_ahead: int = 7,
    time_pref: Optional[str] = None,
    start_iso: Optional[str] = None,
    end_iso: Optional[str] = None,
    user_tz: Optional[str] = "+00:00",
):
    now = datetime.now(timezone.utc)
    if start_iso and end_iso:
        # Never offer slots that have already started, e.g. this morning's
        # slots when the patient asks for "today".
        window_start = max(parse_date(start_iso).astimezone(timezone.utc), now)
        window_end = parse_date(end_iso).astimezone(timezone.utc)
    else:
        window_start, window_end = now, now + timedelta(days=days_ahead)
    window_end = min(window_end, now + timedelta(days=BOOKING_DAYS))
    if window_start >= window_end:
        return []

    slots = _clinic_slots(window_start, window_end)
    booked = _booked(doctor_ids, window_start, window_end)
    return [
        {"id": slot_id(d, s), "doctor_id": d, "start_time": s.isoformat(), "end_time": (s + SLOT).isoformat()}
        for s in slots for d in doctor_ids
        if not _clash(booked, d, s) and slot_matches_time_with_tz(s, time_pref, user_tz)
    ]


def is_exact_time_string(time_str: str) -> bool:
    """Whether the string is an exact "HH:MM" time."""
    if not isinstance(time_str, str):
        return False
    return re.fullmatch(r"\d{1,2}:\d{2}", time_str.strip()) is not None


################ Appointments ################

class BookingError(Exception):
    """A booking was refused. The message is fit to show the patient."""


def book_slot(patient_id: int, time_segment_id: int, description: str = None):
    """
    Books a slot. Raises BookingError for the refusals a patient can hit
    (taken, past, overlapping, gone); anything else propagates.
    """
    seg = get_segment(time_segment_id)
    if not seg:
        raise BookingError("Sorry, that slot is no longer available. Please choose another.")
    start = parse_date(seg["start_time"])
    if start <= datetime.now(timezone.utc):
        raise BookingError("Sorry, that time has already passed. Please choose another slot.")
    if seg["status"] != 0:
        raise BookingError("Sorry, that slot was just taken by someone else. Please choose another.")
    if eh.select("SELECT appointment_id FROM appointments WHERE patient_id = :p AND status = :st "
                 "AND datetime > :s AND datetime < :e LIMIT 1",
                 p=patient_id, st=SCHEDULED, s=_sql_dt(start - SLOT), e=_sql_dt(start + SLOT)):
        raise BookingError("You already have an appointment at that time. Please choose a different slot.")

    # Known limit: check-then-insert. The API has no transactions or locks, so
    # two bookings of one slot in the same instant can both land. Needs a
    # unique (doctor_id, datetime) index or a booking endpoint on eHospital.
    appt = eh.create("appointments", {"patient_id": patient_id, "doctor_id": seg["doctor_id"],
                                      "datetime": eh.to_db(start), "status": SCHEDULED})
    return {"appointment_id": appt["appointment_id"], "appointment_time": seg["start_time"],
            "doctor_id": seg["doctor_id"], "status": 1}


def cancel_appointment(appointment_id: int, by_doctor: bool = False):
    """Returns (True, None) on success; (None, error_code) on failure."""
    try:
        row = eh.get_row("appointments", appointment_id)
        if not row or row.get("status") != SCHEDULED:
            return None, "CANCEL_APPOINTMENT_NOT_FOUND"
        # eHospital allows only Scheduled / Completed / Cancelled (a CHECK
        # constraint): "Cancelled by clinic" was refused and every doctor-side
        # cancellation failed. Who cancelled is told to the patient instead.
        eh.update("appointments", appointment_id, {"status": CANCELLED})
    except EHospitalError as e:
        print(f"[CANCEL ERROR] {e.status}")
        return None, "INTERNAL_CANCEL_ERROR"
    if by_doctor:
        # In the patient's chat and email; the cancellation stands even if this fails
        try:
            doctor = get_doctor_by_id(row["doctor_id"]) or {}
            when = parse_date(row["datetime"]).astimezone(CLINIC_TZ).strftime("%A, %B %d at %H:%M")
            notify_patient(row["patient_id"], row["doctor_id"],
                           f"Your appointment on {when} with Dr. {doctor.get('fname', '')} {doctor.get('lname', '')} "
                           "was cancelled by the clinic. Ask the scheduling assistant to book a new time, and it "
                           "will show you the openings that suit you.",
                           subject="Your appointment was cancelled")
        except EHospitalError as e:
            print(f"[CANCEL NOTICE ERROR] {e.status}")
    return True, None


_APPT_SQL = (
    "SELECT a.appointment_id, a.patient_id, a.doctor_id, a.datetime, a.status, "
    "d.name AS doctor_name, d.specialty, p.name AS patient_name FROM appointments a "
    "JOIN doctors_registration d ON d.doctor_id = a.doctor_id "
    "JOIN patients_registration p ON p.patient_id = a.patient_id "
    # Not "IS NOT NULL": other teams' rows hold zero dates (0000-00-00), which
    # MySQL doesn't count as NULL but the API returns as null, and those
    # crashed "show my appointments" for doctors 1 and 2
    "WHERE a.datetime > '1971-01-01' AND {where} ORDER BY a.datetime"
)


def _appointment(r: dict) -> dict:
    """An appointment row in the shape the chat code uses (status 1 = active, -1 = cancelled)."""
    pf, pl = _split_name(r["patient_name"])
    st = r["status"]
    return {
        "appointment_id": r["appointment_id"], "appointment_time": r["datetime"],
        "doctor_id": r["doctor_id"], "patient_id": r["patient_id"],
        "status": 1 if st == SCHEDULED else -1 if st == CANCELLED else 2,
        "doctors_registration": _doctor({"doctor_id": r["doctor_id"], "name": r["doctor_name"], "specialty": r["specialty"]}),
        "patients_registration": {"fname": pf, "lname": pl},
    }


def get_patient_appointments(patient_id: int) -> list[dict]:
    return [_appointment(r) for r in eh.select(_APPT_SQL.format(where="a.patient_id = :id"), id=patient_id)]


def get_doctor_appointments(doctor_id: int) -> list[dict]:
    return [_appointment(r) for r in eh.select(_APPT_SQL.format(where="a.doctor_id = :id"), id=doctor_id)]


def find_matching_appointments(user_id: int, role: str, target_date: str | None = None, user_tz=timezone.utc):
    """
    The user's active, UPCOMING appointments, soonest first; only those on
    target_date (YYYY-MM-DD in the user's timezone) when it's given. Past
    appointments are never returned, so a visit that already happened can't
    be cancelled.
    """
    column = "a.patient_id" if role == "patient" else "a.doctor_id"
    rows = eh.select(_APPT_SQL.format(where=f"{column} = :id AND a.status = :st AND a.datetime >= :now"),
                     id=user_id, st=SCHEDULED, now=_sql_dt(datetime.now(timezone.utc)))
    out = [_appointment(r) for r in rows]
    if target_date:
        out = [a for a in out if parse_date(a["appointment_time"]).astimezone(user_tz).strftime("%Y-%m-%d") == target_date]
    return out


################ Patient feedback ################
# eHospital's patient_feedback has no patient or session column, so, like the
# other teams' rows, ours keep their details as JSON in feedback_message. The
# "source" key comes first so our rows can be found with a LIKE prefix.
# Same format in patient-feedback/backend/database.py: keep both in step.

FEEDBACK_SOURCE = "ehospital-project"
_FEEDBACK_PREFIX = '{"source": "%s"' % FEEDBACK_SOURCE


def _our_feedback() -> list[dict]:
    """Our feedback rows, newest first, decoded."""
    rows = eh.select("SELECT feedback_id, feedback_message, created_time FROM patient_feedback "
                     "WHERE feedback_message LIKE :p ORDER BY created_time DESC, feedback_id DESC LIMIT 1000",
                     p=_FEEDBACK_PREFIX + "%")
    out = []
    for r in rows:
        try:
            out.append({**json.loads(r["feedback_message"]), "created_at": r["created_time"]})
        except (TypeError, ValueError):
            continue
    return out


def save_feedback(patient_id: int, original_message: str, summary: str, feedback_type: str, is_severe: bool | None,
                  session_id: str | None = None, urgent: bool = False) -> None:
    body = {"source": FEEDBACK_SOURCE, "patientId": patient_id, "sessionId": session_id, "message": original_message,
            "summary": summary, "feedbackType": feedback_type, "isSevere": is_severe, "urgent": urgent}
    # Severe and not-assessed both need a human look
    alert = is_severe is not False
    eh.create("patient_feedback", {
        "feedback_message": json.dumps(body, ensure_ascii=False),
        "created_time": eh.now_db(),
        "condition_update": summary,
        "alert_required": 1 if alert else 0,
        "alert_reason": ("Emergency: " if urgent else "") + summary if alert else None,
    })


def get_session_feedback(patient_id: int, session_id: str) -> list[dict]:
    """This patient's earlier feedback in this chat session, oldest first."""
    return [{"original_message": f["message"], "is_severe": f.get("isSevere")}
            for f in reversed(_our_feedback()) if f.get("patientId") == patient_id and f.get("sessionId") == session_id]


def get_feedback_for_doctor(doctor_id: int, limit: int = 60) -> list[dict]:
    """
    Recent feedback rows from this doctor's patients (those with them as
    family doctor, or with any appointment with them). Newest first. Several
    rows can be one chat session; the caller groups them.
    """
    patients = eh.select(
        "SELECT patient_id, name FROM patients_registration WHERE family_doctor_id = :d "
        "OR patient_id IN (SELECT patient_id FROM appointments WHERE doctor_id = :d)", d=doctor_id)
    names = {p["patient_id"]: _split_name(p["name"]) for p in patients}
    out = []
    for f in _our_feedback():
        pid = f.get("patientId")
        if pid in names:
            out.append({"patient_id": pid, "session_id": f.get("sessionId"), "feedback": f.get("summary") or "",
                        "feedback_type": f.get("feedbackType") or "general", "is_severe": f.get("isSevere"),
                        "urgent": bool(f.get("urgent")), "created_at": f["created_at"],
                        "patients_registration": {"fname": names[pid][0], "lname": names[pid][1]}})
        if len(out) >= limit:
            break
    return out


# Messages from the care agent (../care-agent) to the patient start with this,
# so the apps can show them in the patient's next chat reply. Same prefix in
# patient-feedback/backend/database.py.
CARE_MESSAGE_PREFIX = "From the clinic's care team: "


def patient_email(patient_id: int) -> str | None:
    """The email on the patient's account here (eHospital patients have none of their own)."""
    rows = eh.select("SELECT email FROM users WHERE username = :u AND status = 'active' LIMIT 1",
                     u=f"cdss-patient-{patient_id}")
    return rows[0]["email"] if rows else None


def notify_patient(patient_id: int, doctor_id: int, text: str, subject: str = "A message from your clinic",
                   urgent: bool = False) -> None:
    """
    Tells the patient twice: a message in their chat (message_doctor_to_pat,
    shown by both apps) and an email to their account's address. Raises
    EHospitalError only if the chat message can't be stored; email problems
    are logged (notify.send_email).
    """
    eh.create("message_doctor_to_pat", {"doctor_id": doctor_id, "patient_id": patient_id, "status": "sent",
                                        "is_urgent": 1 if urgent else 0, "message": CARE_MESSAGE_PREFIX + text})
    try:
        email = patient_email(patient_id)
    except EHospitalError:
        email = None
    if email:
        notify.send_email(email, subject, "Hello,\n\n" + text)


def take_care_messages(patient_id: int) -> list[str]:
    """The care agent's unread messages to this patient, oldest first; marked read once taken."""
    rows = eh.select("SELECT message_id, message FROM message_doctor_to_pat WHERE patient_id = :p "
                     "AND status = 'sent' AND message LIKE :pre ORDER BY message_id",
                     p=patient_id, pre=CARE_MESSAGE_PREFIX + "%")
    for r in rows:
        eh.update("message_doctor_to_pat", r["message_id"], {"status": "read", "delivered_at": eh.now_db()})
    return [r["message"] for r in rows]


def notify_family_doctor(patient_id: int, text: str) -> bool:
    """
    An urgent message to the patient's family doctor (message_pat_to_doctor).
    False when the patient has none or the message fails; the feedback itself
    is stored and flagged either way.
    """
    try:
        rows = eh.select("SELECT family_doctor_id FROM patients_registration WHERE patient_id = :p", p=patient_id)
        doctor_id = rows[0]["family_doctor_id"] if rows else None
        if not doctor_id:
            return False
        eh.create("message_pat_to_doctor", {"patient_id": patient_id, "doctor_id": doctor_id, "message": text,
                                            "is_urgent": 1, "status": "sent"})
        return True
    except EHospitalError as e:
        print(f"[NOTIFY ERROR] {e.status}")
        return False
