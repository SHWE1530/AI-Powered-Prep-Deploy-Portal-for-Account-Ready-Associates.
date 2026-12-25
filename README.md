# PrepDeployPortal

**AI-Powered Prep & Deploy Portal for Account-Ready Associates**

An enterprise-grade, role-based Flask web application featuring **Deployment Readiness DNA**, **Algorithmic Client & Trainer Assignment**, **Automated SMTP Email Notifications with Exponential Backoff**, **Client Digital Twin Virtual Missions**, **Mock Interview Studio**, and an **Automation Control Center**.

---

## Technology Stack
- **Backend:** Python 3.12, Flask 3.1.3 (Blueprints), Flask-SQLAlchemy 3.1.1, Gunicorn 23.0.0
- **Database:** SQLite (`data/prep_deploy.db`, persisted in Docker named volume `prep_deploy_data`)
- **Frontend:** Jinja2 templates, HTML5, Bright White CSS3 Design System (`#FFFFFF` / `#F8FAFC` / `#2563EB`), Vanilla JS
- **AI Content Generation:** Google Gemini (`google-genai`) or OpenAI-compatible / Ollama (`OPENAI_BASE_URL`), with offline demo fallback
- **Automation & Worker:** Deterministic weighted matching, Priority Event Bus, persistent email queue with exponential backoff (`1m`, `5m`, `15m`), ReportLab PDF assessment reports
- **DevOps:** Docker (multi-stage non-root), Docker Compose (`web` + `worker`), GitHub Actions CI/CD

---

## Architecture & Directory Structure
```text
├── app.py                     # Flask app factory, Blueprints, DB init & seeding
├── worker_runner.py           # Dedicated background worker for Docker Compose
├── config.py                  # Environment-driven configuration
├── models.py                  # SQLAlchemy ORM models
├── migrate_db.py              # Safe, idempotent SQLite migration script
├── auth_utils.py              # Session-based auth & RBAC decorators
├── blueprints/                # main, auth, admin, associate, trainer
├── services/                  # ai_service, assignment_service, readiness_service,
│                              # notification_service, report_service, digital_twin_service,
│                              # event_bus, event_handlers, automation_service, worker
├── templates/                 # Role dashboards, Digital Twin, email HTML templates
├── static/                    # Bright White CSS & Vanilla JS
├── tests/test_app.py          # Automated pytest suite (22 tests)
├── Dockerfile                 # Multi-stage Python 3.12 non-root image
├── compose.yaml               # Web + Worker services + persistent SQLite volume
└── .github/workflows/docker-build.yml
```

---

## Local Development Setup (Windows PowerShell)
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python migrate_db.py
python -m pytest -v
python app.py
```
- **App URL:** `http://127.0.0.1:5001/`
- **Health Check:** `http://127.0.0.1:5001/health`

### Demo Accounts
| Role | Email | Password |
| :--- | :--- | :--- |
| **ADMIN** | `admin@prepdeploy.local` | `admin123` |
| **ASSOCIATE** | `associate@prepdeploy.local` | `associate123` |
| **TRAINER** | `trainer@prepdeploy.local` | `trainer123` |

---

## Environment Variables (`.env`)
Copy `.env.example` to `.env` and fill in only what you need (never commit `.env`):
- **Core:** `SECRET_KEY`, `PORT` (`5001`), `DATABASE_URL`, `APP_BASE_URL`
- **AI (optional):** `GEMINI_API_KEY`, `GEMINI_MODEL` (or `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_MODEL` for OpenAI/Ollama)
- **Email (optional):** `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_USE_TLS`, `MAIL_FROM`, `ADMIN_EMAIL`

---

## Docker & Docker Compose
Start both `web` (Gunicorn on port `5001`) and `worker` (background email retry & pending assignment processor) sharing the `prep_deploy_data` SQLite volume:
```powershell
docker compose config
docker compose up --build -d
docker compose ps
docker compose logs -f
```
Verify health:
```powershell
curl.exe -s http://127.0.0.1:5001/health
```

### Optional: Copy Existing Local SQLite DB into Docker Volume
```powershell
docker cp data\prep_deploy.db prep-deploy-web:/app/data/prep_deploy.db
docker compose restart web worker
```

---

## GitHub Actions CI/CD & Docker Hub
Workflow: `.github/workflows/docker-build.yml`
1. **CI (`push` & `pull_request` to `main`):** Installs dependencies, runs `compileall`, runs `pytest -v` (mocked SMTP/AI), validates `compose.yaml`, builds the Docker image, starts a test container, and verifies `GET /health`.
2. **CD (`push` to `main` only):** Logs in to Docker Hub and pushes `<DOCKERHUB_USERNAME>/prep-deploy-portal:<sha>` and `:latest` when these **Repository Secrets** are set (`Settings -> Secrets and variables -> Actions`):
   - `DOCKERHUB_USERNAME`
   - `DOCKERHUB_TOKEN`

---

## Troubleshooting & Security Precautions
- **Docker daemon not running:** Start Docker Desktop before running `docker compose` commands.
- **Email not sending:** Ensure `SMTP_HOST`, `SMTP_USERNAME`, and `SMTP_PASSWORD` (Gmail App Password) are set in `.env`. Without them, emails are logged as `FAILED` in **Automation Center** without rolling back assignments or assessments.
- **Security:** Never commit `.env` or `data/*.db`. Rotate any credentials immediately if ever exposed.
