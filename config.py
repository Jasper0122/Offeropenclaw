"""
OfferOpenClaw Mail Agent — central configuration.

Copy .env.example to .env and fill in your credentials.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# ── Paths ──────────────────────────────────────────────────────────────────────
ROOT = Path(__file__).parent
STORAGE_DIR = ROOT / "storage"
REQUESTS_DIR = STORAGE_DIR / "requests"
OUTPUTS_DIR = STORAGE_DIR / "outputs"
LOGS_DIR = STORAGE_DIR / "logs"
DB_PATH = STORAGE_DIR / "jobs.db"

for d in (REQUESTS_DIR, OUTPUTS_DIR, LOGS_DIR):
    d.mkdir(parents=True, exist_ok=True)

# ── LLM (Anthropic) ────────────────────────────────────────────────────────────
ANTHROPIC_API_KEY: str = os.environ.get("ANTHROPIC_API_KEY", "")
MODEL: str = "claude-opus-4-6"

# ── Email — mode ───────────────────────────────────────────────────────────────
# "gmail"  → use Gmail API (OAuth2); requires gmail_credentials.json
# "imap"   → use IMAP/SMTP (any provider, app-password recommended)
EMAIL_MODE: str = os.environ.get("EMAIL_MODE", "imap")

# ── Gmail API ──────────────────────────────────────────────────────────────────
GMAIL_CREDENTIALS_FILE = ROOT / "gmail_credentials.json"
GMAIL_TOKEN_FILE = ROOT / "gmail_token.json"
# The address you want to monitor (must match the authenticated account)
GMAIL_ADDRESS: str = os.environ.get("GMAIL_ADDRESS", "")

# ── IMAP / SMTP ────────────────────────────────────────────────────────────────
IMAP_HOST: str = os.environ.get("IMAP_HOST", "imap.gmail.com")
IMAP_PORT: int = int(os.environ.get("IMAP_PORT", "993"))
IMAP_USER: str = os.environ.get("IMAP_USER", "")
IMAP_PASS: str = os.environ.get("IMAP_PASS", "")        # use App Password for Gmail
IMAP_FOLDER: str = os.environ.get("IMAP_FOLDER", "INBOX")

SMTP_HOST: str = os.environ.get("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT: int = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER: str = os.environ.get("SMTP_USER", IMAP_USER)
SMTP_PASS: str = os.environ.get("SMTP_PASS", IMAP_PASS)

# ── Listener ───────────────────────────────────────────────────────────────────
POLL_INTERVAL_SECONDS: int = int(os.environ.get("POLL_INTERVAL_SECONDS", "60"))

# ── Worker ─────────────────────────────────────────────────────────────────────
WORKER_CONCURRENCY: int = int(os.environ.get("WORKER_CONCURRENCY", "1"))
AGENT_MAX_TURNS: int = int(os.environ.get("AGENT_MAX_TURNS", "30"))

# ── Semantic Scholar ───────────────────────────────────────────────────────────
SEMANTIC_SCHOLAR_BASE = "https://api.semanticscholar.org/graph/v1"
SEMANTIC_SCHOLAR_API_KEY: str = os.environ.get("SEMANTIC_SCHOLAR_API_KEY", "")
