"""
OfferOpenClaw Mail Agent — entry point

Starts two threads:
  1. Inbox listener: polls email every POLL_INTERVAL_SECONDS
  2. Worker(s): pull jobs from SQLite queue and run the agent

Usage:
  python app.py serve          # production daemon
  python app.py serve --once   # process inbox once then exit (for cron)
  python app.py jobs list      # show recent jobs
  python app.py jobs show <id> # show one job's details
"""
import json
import sys
import threading
import time

import click
from rich.console import Console
from rich.table import Table

import config
from email_gateway import inbox_reader as ir_module, email_parser, reply_sender
from jobs import queue as jq, worker as worker_module

console = Console()


@click.group()
def cli():
    """OfferOpenClaw Mail Agent"""
    if not config.ANTHROPIC_API_KEY:
        console.print("[red]ANTHROPIC_API_KEY is not set.[/red]")
        sys.exit(1)


# ── serve ──────────────────────────────────────────────────────────────────────

@cli.command()
@click.option("--once", is_flag=True, help="Poll inbox once, process all pending jobs, then exit.")
@click.option("--workers", default=config.WORKER_CONCURRENCY, show_default=True)
def serve(once: bool, workers: int):
    """Start the mail agent daemon."""
    jq.init_db()
    reader = ir_module.make_reader()

    # Start background workers
    worker_threads = worker_module.start_workers(workers)
    console.print(f"[green]OfferOpenClaw started — {workers} worker(s), mode={config.EMAIL_MODE}[/green]")

    def poll_once():
        console.print("[cyan]Polling inbox …[/cyan]")
        emails = reader.poll()
        for raw in emails:
            console.print(f"  [bold]New email[/bold] from {raw.from_addr}: {raw.subject}")
            task = email_parser.parse_task(raw)

            # Save CV to request dir
            if task.cv_text:
                req_dir = config.REQUESTS_DIR / task.job_id
                req_dir.mkdir(parents=True, exist_ok=True)
                (req_dir / "cv.txt").write_text(task.cv_text, encoding="utf-8")

            job_id = jq.enqueue(task)
            console.print(f"  → Queued job {job_id} (type={task.task_type})")

            # Send acknowledgement immediately
            try:
                reply_sender.send_ack(task.from_addr, job_id, raw.subject)
            except Exception as exc:
                console.print(f"  [yellow]ACK send failed: {exc}[/yellow]")

    if once:
        poll_once()
        # Wait for all pending jobs to finish
        while True:
            jobs = jq.list_jobs(limit=100)
            pending = [j for j in jobs if j["status"] in ("pending", "running")]
            if not pending:
                break
            console.print(f"  Waiting for {len(pending)} job(s) …")
            time.sleep(5)
        console.print("[green]Done.[/green]")
        return

    # Continuous loop
    try:
        while True:
            poll_once()
            time.sleep(config.POLL_INTERVAL_SECONDS)
    except KeyboardInterrupt:
        console.print("\n[yellow]Shutting down …[/yellow]")
        for w in worker_threads:
            w.stop()


# ── jobs ───────────────────────────────────────────────────────────────────────

@cli.group()
def jobs():
    """Manage agent jobs."""


@jobs.command("list")
@click.option("--limit", default=20, show_default=True)
def jobs_list(limit: int):
    """Show recent jobs."""
    jq.init_db()
    rows = jq.list_jobs(limit=limit)
    if not rows:
        console.print("[yellow]No jobs found.[/yellow]")
        return

    table = Table(title="Recent Jobs", show_lines=False)
    table.add_column("ID", width=10)
    table.add_column("Status", width=10)
    table.add_column("From", width=30)
    table.add_column("Type", width=16)
    table.add_column("Subject", width=35)

    status_color = {
        "pending": "yellow", "running": "cyan",
        "done": "green", "failed": "red",
    }

    for r in rows:
        task_data = json.loads(r.get("task_json", "{}"))
        color = status_color.get(r["status"], "white")
        table.add_row(
            r["id"],
            f"[{color}]{r['status']}[/{color}]",
            r["from_addr"],
            task_data.get("task_type", "?"),
            r["subject"][:35],
        )
    console.print(table)


@jobs.command("show")
@click.argument("job_id")
def jobs_show(job_id: str):
    """Show detailed info for a job."""
    jq.init_db()
    job = jq.get_job(job_id)
    if not job:
        console.print(f"[red]Job '{job_id}' not found.[/red]")
        return

    console.print(f"[bold]Job {job['id']}[/bold]  status={job['status']}")
    console.print(f"From: {job['from_addr']}")
    console.print(f"Subject: {job['subject']}")

    if job.get("result_json"):
        result = json.loads(job["result_json"])
        console.print("\n[bold green]Result summary:[/bold green]")
        console.print(result.get("summary", ""))
        files = result.get("output_files", [])
        if files:
            console.print("\nOutput files:")
            for f in files:
                console.print(f"  {config.OUTPUTS_DIR / job_id / f}")

    if job.get("error"):
        console.print(f"\n[bold red]Error:[/bold red]\n{job['error']}")

    log_path = config.LOGS_DIR / f"{job_id}.log"
    if log_path.exists():
        console.print(f"\n[dim]Log: {log_path}[/dim]")


if __name__ == "__main__":
    cli()
