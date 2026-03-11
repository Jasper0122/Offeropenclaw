"""
Background worker — pulls jobs from the queue and runs the agent.

Each job lifecycle:
  pending → running → done | failed

On completion, sends a reply email with the results.
On failure, sends an error notification.
"""
import json
import threading
import time
import traceback
from pathlib import Path

import config
from email_gateway.email_parser import TaskRequest
from email_gateway import reply_sender
from jobs import queue as jq
from agent import orchestrator


class Worker(threading.Thread):
    """Single-threaded job processor. Run multiple instances for concurrency."""

    def __init__(self, worker_id: int = 0):
        super().__init__(daemon=True, name=f"worker-{worker_id}")
        self._stop_event = threading.Event()

    def stop(self):
        self._stop_event.set()

    def run(self):
        print(f"[{self.name}] Started")
        while not self._stop_event.is_set():
            job = jq.dequeue_one()
            if not job:
                self._stop_event.wait(timeout=5)
                continue

            job_id = job["id"]
            log_path = config.LOGS_DIR / f"{job_id}.log"
            log_lines: list[str] = []

            def log(msg: str):
                ts = time.strftime("%H:%M:%S")
                line = f"[{ts}] {msg}"
                log_lines.append(line)
                print(f"[{self.name}] {line}")
                log_path.write_text("\n".join(log_lines), encoding="utf-8")

            log(f"Processing job {job_id}")

            try:
                task = _deserialise_task(job["task_json"])
                result = orchestrator.run_agent(task, log_fn=log)

                jq.mark_done(job_id, {
                    "summary": result.summary,
                    "output_files": result.output_files,
                    "turns_used": result.turns_used,
                })

                # Build reply email
                body = _format_success_email(result)
                attachments = _collect_output_files(job_id, result.output_files)
                reply_sender.send_reply(
                    to=task.from_addr,
                    subject=f"[Done] {task.subject}",
                    body=body,
                    attachments=attachments,
                )
                log(f"Job {job_id} done. Reply sent to {task.from_addr}")

            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}\n\n{traceback.format_exc()}"
                log(f"Job {job_id} FAILED: {error}")
                jq.mark_failed(job_id, error)

                try:
                    task = _deserialise_task(job["task_json"])
                    reply_sender.send_error(
                        to=task.from_addr,
                        job_id=job_id,
                        original_subject=task.subject,
                        error=str(exc),
                    )
                except Exception:
                    pass


def start_workers(n: int = 1) -> list[Worker]:
    workers = [Worker(i) for i in range(n)]
    for w in workers:
        w.start()
    return workers


# ── Helpers ────────────────────────────────────────────────────────────────────

def _deserialise_task(task_json: str) -> TaskRequest:
    data = json.loads(task_json)
    return TaskRequest(**data)


def _format_success_email(result) -> str:
    files_summary = ""
    if result.output_files:
        files_summary = "\n\nAttached files:\n" + "\n".join(f"  • {f}" for f in result.output_files)

    return (
        f"Your PhD outreach pipeline has completed (Job {result.job_id}).\n\n"
        f"{result.summary}\n"
        f"{files_summary}\n\n"
        f"Agent used {result.turns_used} reasoning turns.\n\n"
        "— OfferOpenClaw Mail Agent"
    )


def _collect_output_files(job_id: str, relative_paths: list[str]) -> list[Path]:
    """Return absolute paths for output files to attach to the reply."""
    out_dir = config.OUTPUTS_DIR / job_id
    paths = []
    for rel in relative_paths:
        p = out_dir / rel
        if p.exists() and p.stat().st_size < 5 * 1024 * 1024:  # skip files > 5MB
            paths.append(p)
    return paths
