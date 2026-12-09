"""Email notifications (notify.py) and notify_patient. No real email is sent."""
import email
import email.policy

import ehospital_db as db
import notify


def test_without_smtp_emails_go_to_the_outbox(monkeypatch, tmp_path):
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.setattr(notify, "OUTBOX", str(tmp_path))
    assert notify.send_email("jane@example.com", "Hello", "Your appointment moved.") == "outbox"
    (f,) = tmp_path.iterdir()
    msg = email.message_from_bytes(f.read_bytes(), policy=email.policy.default)
    body = msg.get_content()
    assert msg["To"] == "jane@example.com" and "Your appointment moved." in body and "call 911" in body


def test_demo_addresses_are_never_sent(monkeypatch, tmp_path):
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setattr(notify, "OUTBOX", str(tmp_path))
    monkeypatch.setattr(notify.smtplib, "SMTP", lambda *a, **k: (_ for _ in ()).throw(AssertionError("sent")))
    assert notify.send_email("patient1@demo.local", "Hi", "x") == "outbox"


def test_smtp_send_and_failure(monkeypatch):
    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout): sent.append((host, port))
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self): pass
        def login(self, u, p): sent.append(("login", u))
        def send_message(self, msg): sent.append(msg["To"])

    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_USER", "clinic@example.com")
    monkeypatch.setattr(notify.smtplib, "SMTP", FakeSMTP)
    assert notify.send_email("jane@example.com", "Hi", "x") == "sent"
    assert sent == [("smtp.example.com", 587), ("login", "clinic@example.com"), "jane@example.com"]

    def down(*a, **k):
        raise OSError("connection refused")
    monkeypatch.setattr(notify.smtplib, "SMTP", down)
    assert notify.send_email("jane@example.com", "Hi", "x") == "failed"  # logged, never raised


def test_notify_patient_uses_chat_and_email(monkeypatch):
    created, emails = [], []
    monkeypatch.setattr(db.eh, "create", lambda t, row: created.append((t, row)))
    monkeypatch.setattr(db, "patient_email", lambda pid: "jane@example.com" if pid == 9 else None)
    monkeypatch.setattr(db.notify, "send_email", lambda to, subj, body: emails.append((to, subj, body)) or "sent")
    db.notify_patient(9, 3, "Your appointment moved to Monday.", subject="Moved", urgent=True)
    (table, row), = created
    assert table == "message_doctor_to_pat" and row["message"] == db.CARE_MESSAGE_PREFIX + "Your appointment moved to Monday."
    assert row["is_urgent"] == 1 and emails == [("jane@example.com", "Moved", "Hello,\n\nYour appointment moved to Monday.")]
    db.notify_patient(10, 3, "x")  # no account email: chat only
    assert len(created) == 2 and len(emails) == 1
