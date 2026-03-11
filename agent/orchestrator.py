"""
OfferOpenClaw Agent Orchestrator

Runs a Claude tool-use agentic loop for a given TaskRequest.
The agent has access to all tools defined in agent/tools/ and is guided
by the master skill prompt below. Sub-skill .md files are injected as
reference context in the system prompt.

Loop terminates when:
  - Claude returns stop_reason == "end_turn"  (task complete)
  - Turn limit reached  (config.AGENT_MAX_TURNS)
"""
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import anthropic

import config
from email_gateway.email_parser import TaskRequest
from agent.tools import (
    cv_reader,
    faculty_scraper as faculty_scraper_tool,
    semantic_scholar as s2_tool,
    io_utils,
)

# ── Tool registry ──────────────────────────────────────────────────────────────
# Maps tool name → (schema, callable)

_TOOL_REGISTRY: dict[str, tuple[dict, Any]] = {
    "read_cv": (cv_reader.SCHEMA, lambda args: cv_reader.run(**args)),
    "scrape_faculty_page": (
        faculty_scraper_tool.SCHEMA,
        lambda args: faculty_scraper_tool.run(**args),
    ),
    "get_faculty_papers": (s2_tool.SCHEMA, lambda args: s2_tool.run(**args)),
    "save_faculty_data": (
        io_utils.SAVE_FACULTY_SCHEMA,
        lambda args: io_utils.save_faculty_data(**args),
    ),
    "save_email_draft": (
        io_utils.SAVE_EMAIL_SCHEMA,
        lambda args: io_utils.save_email_draft(**args),
    ),
    "load_output": (io_utils.LOAD_OUTPUT_SCHEMA, lambda args: io_utils.load_output(**args)),
    "list_outputs": (io_utils.LIST_OUTPUTS_SCHEMA, lambda args: io_utils.list_outputs(**args)),
}

_SKILLS_DIR = Path(__file__).parent / "skills"


@dataclass
class AgentResult:
    job_id: str
    success: bool
    summary: str            # human-readable summary to email back
    output_files: list[str] # relative paths under storage/outputs/<job_id>/
    error: str = ""
    turns_used: int = 0


# ── Public entry point ─────────────────────────────────────────────────────────

def run_agent(task: TaskRequest, log_fn=None) -> AgentResult:
    """
    Run the OfferOpenClaw agent for a task request.

    Args:
        task: parsed TaskRequest from the email
        log_fn: optional callable(str) for progress logging
    """
    if log_fn is None:
        log_fn = print

    client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)

    system_prompt = _build_system_prompt(task)
    user_message = _build_user_message(task)
    tools = [schema for schema, _ in _TOOL_REGISTRY.values()]

    messages: list[dict] = [{"role": "user", "content": user_message}]
    turns = 0

    log_fn(f"[agent] Starting job {task.job_id} (task_type={task.task_type})")

    while turns < config.AGENT_MAX_TURNS:
        turns += 1
        log_fn(f"[agent] Turn {turns}/{config.AGENT_MAX_TURNS}")

        with client.messages.stream(
            model=config.MODEL,
            max_tokens=8192,
            thinking={"type": "adaptive"},
            system=system_prompt,
            tools=tools,
            messages=messages,
        ) as stream:
            response = stream.get_final_message()

        # Append assistant response to history
        messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason == "end_turn":
            log_fn("[agent] Agent finished (end_turn)")
            break

        if response.stop_reason != "tool_use":
            log_fn(f"[agent] Unexpected stop_reason: {response.stop_reason}")
            break

        # Execute tool calls
        tool_results = []
        for block in response.content:
            if block.type != "tool_use":
                continue

            tool_name = block.name
            tool_input = block.input
            log_fn(f"[agent] Tool call: {tool_name}({list(tool_input.keys())})")

            result_text = _execute_tool(tool_name, tool_input, log_fn)
            tool_results.append({
                "type": "tool_result",
                "tool_use_id": block.id,
                "content": result_text,
            })

        messages.append({"role": "user", "content": tool_results})

    # Extract final text from last assistant message
    final_text = _extract_text(messages)
    output_files = _list_output_files(task.job_id)

    return AgentResult(
        job_id=task.job_id,
        success=True,
        summary=final_text,
        output_files=output_files,
        turns_used=turns,
    )


# ── Tool execution ─────────────────────────────────────────────────────────────

def _execute_tool(name: str, input_dict: dict, log_fn) -> str:
    if name not in _TOOL_REGISTRY:
        return f"(Unknown tool: {name})"
    _, fn = _TOOL_REGISTRY[name]
    try:
        result = fn(input_dict)
        return str(result) if not isinstance(result, str) else result
    except Exception as exc:
        log_fn(f"[agent] Tool error ({name}): {exc}")
        return f"(Tool error: {exc})"


# ── Prompt construction ────────────────────────────────────────────────────────

_MASTER_SKILL = """
You are OfferOpenClaw, an expert PhD application assistant running as an email-triggered agent.

## Your Mission
Process the user's outreach request end-to-end and produce:
1. A list of faculty matches with research summaries and match scores
2. Personalized cold email drafts for the top matches (score ≥ 6.5)

## Workflow for full_pipeline tasks
1. Call `read_cv` → get the student's CV text
2. Internally synthesize the student profile (research interests, skills, goals)
3. For each target university + department:
   a. Call `scrape_faculty_page` with the department URL
   b. For each discovered faculty member:
      - Call `get_faculty_papers` to get their recent papers
      - Analyze their research (use research_analysis skill guidance)
      - Score the match against the student profile (use match_scoring skill guidance)
4. Call `save_faculty_data` with all faculty + scores
5. For faculty with match_score ≥ 6.5:
   - Write a personalized cold email (use cold_email skill guidance)
   - Call `save_email_draft` for each
6. Write a brief final summary for the user

## Skill References
{skill_context}

## Important Rules
- Always save results incrementally (call save_faculty_data after every 5 professors)
- If a tool fails, note the error and continue with remaining professors
- Keep internal reasoning concise; the user only sees your final summary
- The final summary should list: # professors evaluated, top 5 matches with scores
"""

_TASK_CONTEXTS = {
    "analyze_faculty": (
        "The user wants research analysis for a specific professor. "
        "Call `get_faculty_papers`, analyze the research, and return a detailed summary. "
        "No email drafting needed."
    ),
    "generate_email": (
        "The user wants a single cold email for a specific professor. "
        "Call `get_faculty_papers` first, then write the email following the cold_email skill. "
        "Call `save_email_draft` to persist it."
    ),
    "unknown": (
        "The user's request was unclear. Ask for clarification: "
        "do they want the full pipeline? A specific professor analyzed? A single email drafted? "
        "Request they re-send with their CV attached."
    ),
}


def _build_system_prompt(task: TaskRequest) -> str:
    skill_context = _load_all_skills()
    master = _MASTER_SKILL.format(skill_context=skill_context)

    task_note = _TASK_CONTEXTS.get(task.task_type, "")
    if task_note:
        master += f"\n\n## Task-Specific Context\n{task_note}"

    return master.strip()


def _build_user_message(task: TaskRequest) -> str:
    lines = [
        f"Job ID: {task.job_id}",
        f"Task type: {task.task_type}",
        f"From: {task.from_addr}",
        f"Subject: {task.subject}",
    ]
    if task.universities:
        lines.append(f"Target universities: {', '.join(task.universities)}")
    if task.target_faculty_name:
        lines.append(f"Target professor: {task.target_faculty_name}")
    if task.target_faculty_url:
        lines.append(f"Professor URL: {task.target_faculty_url}")
    if task.extra_instructions:
        lines.append(f"Extra instructions: {task.extra_instructions}")
    if task.cv_text:
        lines.append("\n(CV has been saved — call read_cv to access it)")
    else:
        lines.append("\n(No CV attachment found)")

    lines.append("\nPlease begin the task.")
    return "\n".join(lines)


def _load_all_skills() -> str:
    """Load all skill.md files and concatenate as reference context."""
    sections = []
    for skill_dir in sorted(_SKILLS_DIR.iterdir()):
        md_path = skill_dir / "skill.md"
        if md_path.exists():
            content = md_path.read_text(encoding="utf-8")
            sections.append(f"### Skill: {skill_dir.name}\n{content}")
    return "\n\n".join(sections)


def _extract_text(messages: list[dict]) -> str:
    """Extract the last assistant text message."""
    for msg in reversed(messages):
        if msg.get("role") != "assistant":
            continue
        content = msg.get("content", [])
        if isinstance(content, str):
            return content
        for block in content:
            if hasattr(block, "type") and block.type == "text":
                return block.text
            if isinstance(block, dict) and block.get("type") == "text":
                return block.get("text", "")
    return "(Agent completed without a final text response.)"


def _list_output_files(job_id: str) -> list[str]:
    out_dir = config.OUTPUTS_DIR / job_id
    if not out_dir.exists():
        return []
    return [str(f.relative_to(out_dir)) for f in sorted(out_dir.rglob("*")) if f.is_file()]
