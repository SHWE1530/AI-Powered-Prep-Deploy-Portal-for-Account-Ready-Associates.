import os
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


class Config:
    """Base configuration for PrepDeployPortal."""

    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-prep-deploy-secret-key-change-me")
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL",
        f"sqlite:///{os.path.join(BASE_DIR, 'data', 'prep_deploy.db')}",
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # AI Provider Configuration (for learning/assessment/interview content only)
    GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
    GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip()

    OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "").strip()
    OPENAI_BASE_URL = os.environ.get(
        "OPENAI_BASE_URL", "https://api.openai.com/v1"
    ).strip()
    OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o-mini").strip()

    AI_TIMEOUT_SECONDS = int(os.environ.get("AI_TIMEOUT_SECONDS", 25))
    AI_MAX_RETRIES = int(os.environ.get("AI_MAX_RETRIES", 2))

    # SMTP Email Configuration
    SMTP_HOST = os.environ.get("SMTP_HOST", "").strip()
    SMTP_PORT = int(os.environ.get("SMTP_PORT", 587))
    SMTP_USERNAME = os.environ.get("SMTP_USERNAME", "").strip()
    SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "").strip()
    MAIL_FROM = os.environ.get(
        "MAIL_FROM", os.environ.get("SMTP_FROM_EMAIL", "noreply@prepdeploy.local")
    ).strip()
    SMTP_FROM_EMAIL = MAIL_FROM
    SMTP_USE_TLS = os.environ.get("SMTP_USE_TLS", "true").lower() in ("1", "true", "yes")
    ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "admin@prepdeploy.local").strip()
    APP_BASE_URL = os.environ.get("APP_BASE_URL", "http://127.0.0.1:5001").rstrip("/")

    # Email Queue & Background Worker
    EMAIL_MAX_RETRIES = int(os.environ.get("EMAIL_MAX_RETRIES", 3))
    EMAIL_RETRY_BACKOFF_SECONDS = [60, 300, 900]  # 1m, 5m, 15m
    START_BACKGROUND_WORKER = os.environ.get("START_BACKGROUND_WORKER", "true").lower() in (
        "1",
        "true",
        "yes",
    )
