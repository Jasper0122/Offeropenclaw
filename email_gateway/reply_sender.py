"""
Reply sender — sends emails via SMTP or Gmail API.

Always matches config.EMAIL_MODE for consistency with the inbox reader.
"""
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders
from pathlib import Path

import config


def send_reply(
    to: str,
    subject: str,
    body: str,
    reply_to_subject: str = "",
    attachments: list[Path] | None = None,
) -> None:
    """
    Send a reply email.

    Args:
        to: recipient address
        subject: email subject (auto-prefixed with "Re: " if reply_to_subject given)
        body: plain-text body
        reply_to_subject: original subject (used to build Re: prefix)
        attachments: list of file paths to attach
    """
    if reply_to_subject and not subject.startswith("Re:"):
        subject = f"Re: {reply_to_subject}"

    if config.EMAIL_MODE == "gmail":
        _send_via_gmail_api(to, subject, body, attachments or [])
    else:
        _send_via_smtp(to, subject, body, attachments or [])


def send_ack(to: str, job_id: str, original_subject: str) -> None:
    """Send an immediate acknowledgement that the job has been queued."""
    body = (
        f"Your request has been received and queued (Job ID: {job_id}).\n\n"
        "I will reply with the results once the pipeline finishes.\n"
        "This usually takes 5-20 minutes depending on the number of universities.\n\n"
        "— OfferOpenClaw Mail Agent"
    )
    send_reply(to=to, subject=f"[Queued] {original_subject}", body=body)


def send_error(to: str, job_id: str, original_subject: str, error: str) -> None:
    """Send an error notification."""
    body = (
        f"Job {job_id} encountered an error:\n\n{error}\n\n"
        "Please check your request and try again.\n"
        "— OfferOpenClaw Mail Agent"
    )
    send_reply(to=to, subject=f"[Error] {original_subject}", body=body)


# ── SMTP ───────────────────────────────────────────────────────────────────────

def _send_via_smtp(to: str, subject: str, body: str, attachments: list[Path]) -> None:
    msg = MIMEMultipart()
    msg["From"] = config.SMTP_USER
    msg["To"] = to
    msg["Subject"] = subject
    msg.attach(MIMEText(body, "plain", "utf-8"))

    for path in attachments:
        _attach_file(msg, path)

    try:
        with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=30) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()  # re-identify after TLS upgrade
            server.login(config.SMTP_USER, config.SMTP_PASS)
            server.sendmail(config.SMTP_USER, to, msg.as_bytes())
        print(f"[SMTP] Sent → {to}: {subject}")
    except Exception as exc:
        print(f"[SMTP] Send failed: {exc}")
        raise


def _attach_file(msg: MIMEMultipart, path: Path) -> None:
    with open(path, "rb") as f:
        part = MIMEBase("application", "octet-stream")
        part.set_payload(f.read())
    encoders.encode_base64(part)
    part.add_header("Content-Disposition", f'attachment; filename="{path.name}"')
    msg.attach(part)


# ── Gmail API ──────────────────────────────────────────────────────────────────

def _send_via_gmail_api(to: str, subject: str, body: str, attachments: list[Path]) -> None:
    import base64
    from googleapiclient.discovery import build
    from google.oauth2.credentials import Credentials

    creds = Credentials.from_authorized_user_file(
        str(config.GMAIL_TOKEN_FILE),
        ["https://www.googleapis.com/auth/gmail.send"],
    )
    service = build("gmail", "v1", credentials=creds)

    msg = MIMEMultipart()
    msg["From"] = config.GMAIL_ADDRESS
    msg["To"] = to
    msg["Subject"] = subject
    msg.attach(MIMEText(body, "plain", "utf-8"))

    for path in attachments:
        _attach_file(msg, path)

    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    try:
        service.users().messages().send(
            userId="me", body={"raw": raw}
        ).execute()
        print(f"[Gmail] Sent → {to}: {subject}")
    except Exception as exc:
        print(f"[Gmail] Send failed: {exc}")
        raise
