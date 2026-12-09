"""
Email to patients. Used through ehospital_db.notify_patient, which also puts
the same message in the patient's chat.

Sends through SMTP when SMTP_HOST is set in .env (see .env.example).
Otherwise, and for addresses that can never be delivered (demo accounts on
.local), the email is written to backend/.outbox/ instead, so notifications
can be tested without a real mailbox. A failed send is logged, never raised:
the chat message has already gone out.
"""
import os
import smtplib
import time
from email.message import EmailMessage

from dotenv import load_dotenv

load_dotenv()

OUTBOX = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".outbox")
FOOTER = ("\n\nThis is an automated message from your clinic. If this is an emergency, call 911 or go to the "
          "nearest emergency department. Please don't reply to this email.")


def send_email(to: str, subject: str, body: str) -> str:
    """Returns "sent", "outbox" or "failed"."""
    msg = EmailMessage()
    msg["From"] = os.getenv("EMAIL_FROM") or os.getenv("SMTP_USER") or "clinic@demo.local"
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body + FOOTER)

    host = os.getenv("SMTP_HOST")
    if not host or to.lower().endswith(".local"):
        os.makedirs(OUTBOX, exist_ok=True)
        path = os.path.join(OUTBOX, f"{time.strftime('%Y%m%d-%H%M%S')}-{abs(hash((to, subject, body))) % 10**6}.eml")
        with open(path, "wb") as f:
            f.write(bytes(msg))
        return "outbox"
    try:
        with smtplib.SMTP(host, int(os.getenv("SMTP_PORT", "587")), timeout=20) as smtp:
            smtp.starttls()
            if os.getenv("SMTP_USER"):
                smtp.login(os.environ["SMTP_USER"], os.getenv("SMTP_PASSWORD", ""))
            smtp.send_message(msg)
        return "sent"
    except (smtplib.SMTPException, OSError) as e:
        # Type only: the message holds health information
        print(f"[EMAIL ERROR] {type(e).__name__}")
        return "failed"
