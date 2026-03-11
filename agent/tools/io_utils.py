"""
Tools: save_faculty_data, save_email_draft, load_output, list_outputs

Persist and retrieve per-job data in storage/outputs/<job_id>/.
The agent calls these to store intermediate results and final deliverables.
"""
import json
import re
from pathlib import Path

import config


# ── save_faculty_data ──────────────────────────────────────────────────────────

SAVE_FACULTY_SCHEMA = {
    "name": "save_faculty_data",
    "description": (
        "Save structured faculty match data (name, research summary, match score, "
        "key overlaps) to the job output folder. Call this after scoring each professor."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "job_id": {"type": "string"},
            "faculty_list": {
                "type": "array",
                "description": "List of faculty dicts with match info",
                "items": {"type": "object"},
            },
        },
        "required": ["job_id", "faculty_list"],
    },
}


def save_faculty_data(job_id: str, faculty_list: list[dict]) -> str:
    out_dir = _job_dir(job_id)
    path = out_dir / "faculty_matches.json"
    path.write_text(json.dumps(faculty_list, indent=2, ensure_ascii=False), encoding="utf-8")
    return f"Saved {len(faculty_list)} faculty records to {path.name}"


# ── save_email_draft ───────────────────────────────────────────────────────────

SAVE_EMAIL_SCHEMA = {
    "name": "save_email_draft",
    "description": (
        "Save a cold email draft for a specific professor. "
        "Call this after generating each email."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "job_id": {"type": "string"},
            "professor_name": {"type": "string"},
            "university": {"type": "string"},
            "email_address": {"type": "string"},
            "subject": {"type": "string"},
            "body": {"type": "string"},
            "match_score": {"type": "number"},
        },
        "required": ["job_id", "professor_name", "university", "subject", "body"],
    },
}


def save_email_draft(
    job_id: str,
    professor_name: str,
    university: str,
    email_address: str = "",
    subject: str = "",
    body: str = "",
    match_score: float = 0.0,
) -> str:
    out_dir = _job_dir(job_id) / "emails"
    out_dir.mkdir(exist_ok=True)

    safe_name = re.sub(r"[^\w\-]", "_", professor_name)[:50]
    safe_uni = re.sub(r"[^\w\-]", "_", university)[:25]
    path = out_dir / f"{safe_uni}_{safe_name}.txt"

    content = "\n".join([
        f"TO: {email_address}",
        f"SUBJECT: {subject}",
        f"MATCH SCORE: {match_score:.1f}/10",
        "",
        body,
    ])
    path.write_text(content, encoding="utf-8")
    return f"Email draft saved → {path.name}"


# ── load_output ────────────────────────────────────────────────────────────────

LOAD_OUTPUT_SCHEMA = {
    "name": "load_output",
    "description": "Load a previously saved output file for this job.",
    "input_schema": {
        "type": "object",
        "properties": {
            "job_id": {"type": "string"},
            "filename": {"type": "string", "description": "e.g. 'faculty_matches.json'"},
        },
        "required": ["job_id", "filename"],
    },
}


def load_output(job_id: str, filename: str) -> str:
    path = _job_dir(job_id) / filename
    if not path.exists():
        return f"(File not found: {filename})"
    return path.read_text(encoding="utf-8")


# ── list_outputs ───────────────────────────────────────────────────────────────

LIST_OUTPUTS_SCHEMA = {
    "name": "list_outputs",
    "description": "List all output files saved so far for this job.",
    "input_schema": {
        "type": "object",
        "properties": {"job_id": {"type": "string"}},
        "required": ["job_id"],
    },
}


def list_outputs(job_id: str) -> str:
    out_dir = _job_dir(job_id)
    files = sorted(out_dir.rglob("*"))
    names = [str(f.relative_to(out_dir)) for f in files if f.is_file()]
    return json.dumps(names)


# ── helpers ────────────────────────────────────────────────────────────────────

def _job_dir(job_id: str) -> Path:
    d = config.OUTPUTS_DIR / job_id
    d.mkdir(parents=True, exist_ok=True)
    return d
