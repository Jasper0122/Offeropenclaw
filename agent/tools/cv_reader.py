"""
Tool: read_cv

Loads the CV text that was extracted from the email attachment and saved
to storage/requests/<job_id>/cv.txt during job intake.
"""
from pathlib import Path
import config


SCHEMA = {
    "name": "read_cv",
    "description": (
        "Read the student's CV text that was submitted with the email request. "
        "Always call this first before generating a student profile."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "job_id": {
                "type": "string",
                "description": "The current job ID.",
            }
        },
        "required": ["job_id"],
    },
}


def run(job_id: str) -> str:
    cv_path = config.REQUESTS_DIR / job_id / "cv.txt"
    if not cv_path.exists():
        return "(No CV found for this job. The user may not have attached a CV.)"
    return cv_path.read_text(encoding="utf-8")
