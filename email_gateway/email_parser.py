"""
Email → TaskRequest   (LLM reasoning layer)

Reads the email body + attachment CV and produces a structured TaskRequest
the agent can act on directly.

Supported task types:
  full_pipeline   — full outreach: profile → discover → analyze → score → email
  analyze_faculty — research analysis for a specific professor or URL
  generate_email  — draft a cold email for a named professor
  unknown         — cannot understand the request; agent will ask for clarification
"""
import json
import re
import uuid
from dataclasses import dataclass, field

import anthropic

import config
from email_gateway.attachment_handler import extract_cv_text
from email_gateway.inbox_reader import RawEmail

_CLIENT = None


def _client() -> anthropic.Anthropic:
    global _CLIENT
    if _CLIENT is None:
        _CLIENT = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
    return _CLIENT


@dataclass
class TaskRequest:
    job_id: str
    task_type: str          # full_pipeline | analyze_faculty | generate_email | unknown
    from_addr: str
    subject: str
    cv_text: str            # extracted from attachment or email body
    universities: list[str] = field(default_factory=list)
    target_faculty_name: str = ""
    target_faculty_url: str = ""
    extra_instructions: str = ""
    raw_body: str = ""


def parse_task(raw_email: RawEmail) -> TaskRequest:
    """
    Parse a RawEmail into a structured TaskRequest using Claude.
    CV is extracted from the first suitable attachment found.
    """
    job_id = str(uuid.uuid4())[:8]

    # 1. Extract CV text from attachments (prefer PDF)
    cv_text = ""
    for att in raw_email.attachments:
        fname = att.get("filename", "").lower()
        if any(fname.endswith(ext) for ext in [".pdf", ".docx", ".txt"]):
            cv_text = extract_cv_text(att)
            if cv_text.strip():
                break

    # 2. LLM classification
    classification = _classify_email(raw_email.body_text, cv_text)

    return TaskRequest(
        job_id=job_id,
        task_type=classification.get("task_type", "unknown"),
        from_addr=raw_email.from_addr,
        subject=raw_email.subject,
        cv_text=cv_text,
        universities=classification.get("universities", []),
        target_faculty_name=classification.get("target_faculty_name", ""),
        target_faculty_url=classification.get("target_faculty_url", ""),
        extra_instructions=classification.get("extra_instructions", ""),
        raw_body=raw_email.body_text,
    )


_PARSE_SYSTEM = """You are a task classification assistant for an academic outreach automation system.
Analyze the email and extract structured information. Be conservative: only set fields you are confident about."""

_PARSE_PROMPT = """Classify this email and extract task parameters.

=== EMAIL BODY ===
{body}

=== CV ATTACHMENT PREVIEW (first 500 chars) ===
{cv_preview}

Return a JSON object with exactly these fields:
{{
  "task_type": "full_pipeline" | "analyze_faculty" | "generate_email" | "unknown",
  "universities": ["MIT", "Stanford", ...],  // empty list if not specified
  "target_faculty_name": "",                 // only for analyze_faculty / generate_email
  "target_faculty_url": "",                  // homepage or profile URL if provided
  "extra_instructions": ""                   // any special preferences mentioned
}}

task_type rules:
- "full_pipeline": user wants the complete outreach pipeline (find profs + draft emails)
- "analyze_faculty": user wants research analysis for a specific professor
- "generate_email": user wants a cold email for a specific professor
- "unknown": request is unclear

Return ONLY the JSON object."""


def _classify_email(body: str, cv_text: str) -> dict:
    prompt = _PARSE_PROMPT.format(
        body=body[:2000],
        cv_preview=cv_text[:500] if cv_text else "(no CV attachment found)",
    )
    try:
        resp = _client().messages.create(
            model=config.MODEL,
            max_tokens=512,
            system=_PARSE_SYSTEM,
            messages=[{"role": "user", "content": prompt}],
        )
        raw = resp.content[0].text.strip()
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
        return json.loads(raw)
    except Exception as exc:
        print(f"[parser] Classification failed: {exc}")
        return {"task_type": "unknown"}
