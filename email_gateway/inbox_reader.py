"""
Inbox reader — polls for new emails via Gmail API or IMAP.

Returns a list of RawEmail dicts for each new unread message:
  {message_id, from_addr, subject, body_text, attachments, raw_bytes}
"""
import email
import imaplib
import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Protocol

import config
from email_gateway.attachment_handler import extract_attachments_from_raw


@dataclass
class RawEmail:
    message_id: str
    from_addr: str
    subject: str
    body_text: str
    attachments: list[dict] = field(default_factory=list)


# ── Public factory ──────────────────────────────────────────────────────────────

def make_reader():
    """Return an inbox reader appropriate for config.EMAIL_MODE."""
    if config.EMAIL_MODE == "gmail":
        return GmailAPIReader()
    return IMAPReader()


# ── IMAP reader ────────────────────────────────────────────────────────────────

class IMAPReader:
    """Polls an IMAP mailbox for unread messages."""

    def __init__(self):
        self._seen_ids: set[str] = set()

    def poll(self) -> list[RawEmail]:
        results: list[RawEmail] = []
        try:
            conn = imaplib.IMAP4_SSL(config.IMAP_HOST, config.IMAP_PORT)
            conn.login(config.IMAP_USER, config.IMAP_PASS)
            conn.select(config.IMAP_FOLDER)

            # Only inbox, last 7 days, unread — excludes spam/junk/promotions
            since_imap = (datetime.now() - timedelta(days=7)).strftime("%d-%b-%Y")
            since_gmail = (datetime.now() - timedelta(days=7)).strftime("%Y/%m/%d")
            _, data = conn.search(None, f'X-GM-RAW "in:inbox is:unread after:{since_gmail}"')
            if not data[0]:
                # fallback for non-Gmail IMAP servers
                _, data = conn.search(None, f'(UNSEEN SINCE "{since_imap}")')
            ids = data[0].split()
            # Process most recent first, limit to 20 per poll
            ids = ids[-20:]

            for uid in ids:
                uid_str = uid.decode()
                if uid_str in self._seen_ids:
                    continue

                _, msg_data = conn.fetch(uid, "(RFC822)")
                raw: bytes = msg_data[0][1]

                parsed = email.message_from_bytes(raw)
                raw_email = _parse_message(uid_str, parsed, raw)
                if raw_email and _is_allowed_sender(raw_email.from_addr) and _is_relevant_subject(raw_email.subject):
                    results.append(raw_email)
                    self._seen_ids.add(uid_str)

            conn.logout()
        except Exception as exc:
            print(f"[IMAP] Poll error: {exc}")

        return results


def _is_allowed_sender(from_addr: str) -> bool:
    """Return True if the sender is in the ALLOWED_SENDERS whitelist (or no whitelist set)."""
    allowed_raw = os.environ.get("ALLOWED_SENDERS", "")
    if not allowed_raw.strip():
        return True  # no whitelist = allow all
    allowed = [s.strip().lower() for s in allowed_raw.split(",")]
    return from_addr.lower() in allowed


_SUBJECT_KEYWORDS = [
    "phd outreach", "outreach pipeline", "faculty", "professor",
    "cold email", "research match", "offeropenclaw", "pipeline",
]

def _is_relevant_subject(subject: str) -> bool:
    """Return True if the subject contains at least one trigger keyword."""
    subject_lower = subject.lower()
    return any(kw in subject_lower for kw in _SUBJECT_KEYWORDS)


def _parse_message(uid: str, msg: email.message.Message, raw: bytes) -> RawEmail | None:
    from_addr = email.utils.parseaddr(msg.get("From", ""))[1]
    subject = msg.get("Subject", "(no subject)")
    body_text = _extract_body(msg)
    attachments = extract_attachments_from_raw(raw)

    return RawEmail(
        message_id=uid,
        from_addr=from_addr,
        subject=subject,
        body_text=body_text,
        attachments=attachments,
    )


def _extract_body(msg: email.message.Message) -> str:
    """Walk MIME parts and return the plain-text body."""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain":
                payload = part.get_payload(decode=True)
                if payload:
                    return payload.decode("utf-8", errors="replace")
        # Fall back to HTML body, strip tags
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                payload = part.get_payload(decode=True)
                if payload:
                    return _strip_html(payload.decode("utf-8", errors="replace"))
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            return payload.decode("utf-8", errors="replace")
    return ""


def _strip_html(html: str) -> str:
    import re
    return re.sub(r"<[^>]+>", " ", html)


# ── Gmail API reader ────────────────────────────────────────────────────────────

class GmailAPIReader:
    """Polls Gmail via the Google Gmail API."""

    _SCOPES = [
        "https://www.googleapis.com/auth/gmail.readonly",
        "https://www.googleapis.com/auth/gmail.modify",   # to mark as read
    ]

    def __init__(self):
        self._service = None
        self._seen_ids: set[str] = set()

    def _get_service(self):
        if self._service:
            return self._service
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from google.auth.transport.requests import Request
        from googleapiclient.discovery import build

        creds = None
        token_path = config.GMAIL_TOKEN_FILE
        creds_path = config.GMAIL_CREDENTIALS_FILE

        if token_path.exists():
            creds = Credentials.from_authorized_user_file(str(token_path), self._SCOPES)
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                flow = InstalledAppFlow.from_client_secrets_file(str(creds_path), self._SCOPES)
                creds = flow.run_local_server(port=0)
            token_path.write_text(creds.to_json())

        self._service = build("gmail", "v1", credentials=creds)
        return self._service

    def poll(self) -> list[RawEmail]:
        results: list[RawEmail] = []
        try:
            svc = self._get_service()
            resp = svc.users().messages().list(
                userId="me", q="is:unread", maxResults=20
            ).execute()
            messages = resp.get("messages", [])

            for m in messages:
                mid = m["id"]
                if mid in self._seen_ids:
                    continue

                # Fetch full raw message
                raw_resp = svc.users().messages().get(
                    userId="me", id=mid, format="raw"
                ).execute()
                import base64
                raw_bytes = base64.urlsafe_b64decode(raw_resp["raw"])
                parsed = email.message_from_bytes(raw_bytes)
                raw_email = _parse_message(mid, parsed, raw_bytes)

                if raw_email:
                    results.append(raw_email)
                    self._seen_ids.add(mid)

                # Mark as read
                svc.users().messages().modify(
                    userId="me", id=mid,
                    body={"removeLabelIds": ["UNREAD"]}
                ).execute()

        except Exception as exc:
            print(f"[Gmail] Poll error: {exc}")

        return results
