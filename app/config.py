"""ClinicBot configuration. Secrets come ONLY from the environment."""
import os
from dotenv import load_dotenv

load_dotenv()  # reads .env if present; real deployments use real env vars

DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///./clinicbot.db")

GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
GROQ_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-20b")

WHATSAPP_VERIFY_TOKEN = os.environ.get("WHATSAPP_VERIFY_TOKEN", "clinicbot-verify-token")
WHATSAPP_ACCESS_TOKEN = os.environ.get("WHATSAPP_ACCESS_TOKEN", "")
WHATSAPP_PHONE_NUMBER_ID = os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "")

SMTP_HOST = os.environ.get("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER = os.environ.get("SMTP_USER", "")
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")

# Owner dashboard token. If empty, /dashboard is disabled (403).
# Set a long random value in .env, e.g. ADMIN_TOKEN=...
ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN", "")

TIMEZONE = os.environ.get("TIMEZONE", "Africa/Cairo")
